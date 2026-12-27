"""A single-worker inference service used only for reproducible benchmarks."""
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import resource
import subprocess
import threading
import tempfile
import time

from fastapi import FastAPI, HTTPException
import numpy as np
import onnxruntime as ort
from pydantic import BaseModel

LOCK = threading.Lock()
DETECTOR = None
STARTUP_SECONDS = None
SAMPLE_FPS = 1
CONFIDENCE = 0.3
PROGRESS = {'stage': 'starting'}


def metrics():
    root = Path('/sys/fs/cgroup')
    result = {}
    for name in ('memory.current', 'memory.peak', 'memory.max', 'memory.swap.current',
                 'memory.events', 'memory.stat', 'cpu.stat', 'cpu.max'):
        p = root / name
        if p.exists():
            value = p.read_text().strip()
            if name.endswith(('.events', '.stat')):
                value = {line.split()[0]: int(line.split()[1]) for line in value.splitlines()}
            else:
                try:
                    value = int(value)
                except ValueError:
                    pass
            result[name] = value
    result['threads'] = len(list(Path('/proc/self/task').iterdir()))
    for line in Path('/proc/self/status').read_text().splitlines():
        if line.startswith(('VmRSS:', 'VmHWM:')):
            k, v = line.split(':', 1)
            result[k + '_bytes'] = int(v.strip().split()[0]) * 1024
    return result


class Detector:
    def __init__(self, model_path='/app/model.onnx', model=None, family=None):
        options = ort.SessionOptions()
        options.intra_op_num_threads = int(os.environ.get('ORT_THREADS', '1'))
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.add_session_config_entry('session.intra_op.allow_spinning', '0')
        options.add_session_config_entry('session.inter_op.allow_spinning', '0')
        self.session = ort.InferenceSession(model_path, sess_options=options,
                                           providers=['CPUExecutionProvider'])
        model_input = self.session.get_inputs()[0]
        self.name = model_input.name
        self.height, self.width = map(int, model_input.shape[-2:])
        self.family = family if family is not None else os.environ['MODEL_FAMILY']
        self.model = model if model is not None else os.environ['MODEL_NAME']
        grids, strides = [], []
        for stride in (8, 16, 32):
            ys, xs = np.meshgrid(np.arange(self.height // stride),
                                 np.arange(self.width // stride), indexing='ij')
            grid = np.stack((xs, ys), axis=-1).reshape(-1, 2)
            grids.append(grid)
            strides.append(np.full((len(grid), 1), stride))
        self.grid = np.concatenate(grids)
        self.strides = np.concatenate(strides)
        self.session.run(None, {self.name: np.zeros((1, 3, self.height, self.width), np.float32)})

    def detect(self, frame):
        tensor = np.frombuffer(frame, dtype=np.uint8).reshape(self.height, self.width, 3)
        tensor = np.ascontiguousarray(tensor.transpose(2, 0, 1), dtype=np.float32)[None]
        if self.family == 'yolov8':
            tensor /= 255.0
        started = time.perf_counter()
        output = self.session.run(None, {self.name: tensor})[0][0]
        inference_seconds = time.perf_counter() - started
        if self.family == 'yolox':
            if output.shape != (len(self.grid), 85):
                raise ValueError(f'Unexpected YOLOX output shape: {output.shape}')
            scores = output[:, 4] * output[:, 5]
            selected = scores >= CONFIDENCE
            values = output[selected]
            centers = (values[:, :2] + self.grid[selected]) * self.strides[selected]
            sizes = np.exp(values[:, 2:4]) * self.strides[selected]
        else:
            if output.shape[0] != 84:
                raise ValueError(f'Unexpected YOLOv8 output shape: {output.shape}')
            values = output.T
            scores = values[:, 4]
            selected = scores >= CONFIDENCE
            centers = values[selected, :2]
            sizes = values[selected, 2:4]
        selected_scores = scores[selected]
        if not len(selected_scores):
            return 0, float(np.max(scores)), inference_seconds
        boxes = np.concatenate((centers - sizes / 2, centers + sizes / 2), axis=1)
        order = np.argsort(selected_scores)[::-1]
        count = 0
        while len(order):
            i = order[0]
            count += 1
            others = order[1:]
            if not len(others):
                break
            lo = np.maximum(boxes[i, :2], boxes[others, :2])
            hi = np.minimum(boxes[i, 2:], boxes[others, 2:])
            intersection = np.prod(np.maximum(hi - lo, 0), axis=1)
            area_i = np.prod(np.maximum(boxes[i, 2:] - boxes[i, :2], 0))
            areas = np.prod(np.maximum(boxes[others, 2:] - boxes[others, :2], 0), axis=1)
            iou = intersection / np.maximum(area_i + areas - intersection, 1e-9)
            order = others[iou <= 0.45]
        return count, float(selected_scores.max()), inference_seconds

    def analyze(self, path, duration):
        width, height = self.width, self.height
        padding = '0:0' if self.family == 'yolox' else '(ow-iw)/2:(oh-ih)/2'
        pixels = 'bgr24' if self.family == 'yolox' else 'rgb24'
        filters = (f'fps={SAMPLE_FPS},scale={width}:{height}:force_original_aspect_ratio=decrease:flags=bilinear,'
                   f'pad={width}:{height}:{padding}:color=0x727272,format={pixels}')
        cmd = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-threads', '1',
               '-i', str(path), '-t', str(duration), '-an', '-vf', filters, '-filter_threads', '1', '-threads', '1',
               '-f', 'rawvideo', '-pix_fmt', pixels, 'pipe:1']
        usage_before = resource.getrusage(resource.RUSAGE_CHILDREN)
        error_file = tempfile.TemporaryFile()
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=error_file)
        frame_bytes = width * height * 3
        frames, hits, scores, counts = 0, [], [], []
        inference_seconds = 0
        try:
            while True:
                frame = process.stdout.read(frame_bytes)
                if not frame:
                    break
                if len(frame) != frame_bytes:
                    raise RuntimeError('Partial decoded frame')
                count, score, elapsed = self.detect(frame)
                inference_seconds += elapsed
                if count:
                    hits.append(frames / SAMPLE_FPS)
                scores.append(score)
                counts.append(count)
                frames += 1
                if frames % 30 == 0:
                    PROGRESS.update(frames=frames, duration_seconds=duration,
                                    elapsed_seconds=time.perf_counter() - PROGRESS['started'])
            exit_code = process.wait(timeout=30)
            error_file.seek(0)
            error = error_file.read().decode(errors='replace')
            if exit_code != 0:
                raise RuntimeError(error)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
            error_file.close()
        if abs(frames - duration * SAMPLE_FPS) > 1:
            raise RuntimeError(f'Frame count mismatch: {frames} vs {duration}')
        segments = []
        for t in hits:
            start, end = max(0, t - 1), min(duration, t + 2)
            if segments and start <= segments[-1][1] + 1:
                segments[-1][1] = end
            else:
                segments.append([start, end])
        usage_after = resource.getrusage(resource.RUSAGE_CHILDREN)
        decoder_cpu_seconds = (usage_after.ru_utime + usage_after.ru_stime
                               - usage_before.ru_utime - usage_before.ru_stime)
        return {'frames': frames, 'person_frames': len(hits), 'person_times': hits,
                'inference_run_wall_seconds': inference_seconds,
                'decoder_cpu_seconds': decoder_cpu_seconds,
                'max_person_score': max(scores, default=0), 'frame_scores': scores,
                'frame_counts': counts, 'segments': segments, 'decoder_messages': error[-8000:]}


class Request(BaseModel):
    run_id: str


@asynccontextmanager
async def lifespan(app):
    global DETECTOR, STARTUP_SECONDS
    start = time.perf_counter()
    DETECTOR = Detector()
    STARTUP_SECONDS = time.perf_counter() - start
    yield


app = FastAPI(lifespan=lifespan)


@app.get('/health')
def health():
    return {'ready': DETECTOR is not None, 'model': DETECTOR.model, 'family': DETECTOR.family,
            'input': [DETECTOR.height, DETECTOR.width], 'startup_seconds': STARTUP_SECONDS,
            'onnxruntime': ort.__version__, 'numpy': np.__version__,
            'providers': DETECTOR.session.get_providers(), 'metrics': metrics()}


@app.get('/progress')
def progress():
    return dict(PROGRESS)


@app.post('/run')
def run(request: Request):
    if not request.run_id.isalnum():
        raise HTTPException(status_code=400, detail='Use an alphanumeric run ID')
    if not LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail='One active task is allowed')
    try:
        return perform_run(request.run_id)
    finally:
        LOCK.release()


def perform_run(run_id):
    start = time.perf_counter()
    before = metrics()
    output_root = Path('/output') / run_id
    output_root.mkdir(exist_ok=False)
    samples = json.loads(Path(os.environ.get('INPUT_MANIFEST', '/input/manifest.json')).read_text())
    results = []
    analysis_seconds = export_seconds = 0
    for sample in samples:
        source = Path('/input') / sample['name']
        duration = sample['duration_seconds']
        PROGRESS.update(stage='analyzing', sample=sample['name'], run_id=run_id,
                        frames=0, duration_seconds=duration, started=time.perf_counter())
        t = time.perf_counter()
        detection = DETECTOR.analyze(source, duration)
        analyze_elapsed = time.perf_counter() - t
        analysis_seconds += analyze_elapsed
        t = time.perf_counter()
        exports = []
        PROGRESS.update(stage='exporting')
        for index, (begin, end) in enumerate(detection['segments']):
            target = output_root / f'{source.stem}_benchmark{index:03d}.mp4'
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin',
                            '-ss', str(begin), '-i', str(source), '-t', str(end - begin),
                            '-map', '0:v:0', '-c', 'copy', '-avoid_negative_ts', 'make_zero',
                            '-y', str(target)], check=True, capture_output=True, timeout=30)
            probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error',
                '-show_entries', 'format=duration:stream=codec_name,width,height',
                '-of', 'json', str(target)], timeout=15))
            exported_duration = float(probe['format']['duration'])
            if exported_duration <= 0 or not target.stat().st_size:
                raise RuntimeError('Invalid exported video')
            exports.append({'requested': [begin, end], 'duration_seconds': exported_duration,
                            'bytes': target.stat().st_size, 'streams': probe['streams']})
        export_elapsed = time.perf_counter() - t
        export_seconds += export_elapsed
        results.append({'sample': sample['name'], 'analysis_seconds': analyze_elapsed,
                        'export_seconds': export_elapsed, **detection, 'exports': exports})
    after = metrics()
    wall_seconds = time.perf_counter() - start
    cpu_seconds = (after.get('cpu.stat', {}).get('usage_usec', 0)
                   - before.get('cpu.stat', {}).get('usage_usec', 0)) / 1e6
    video_seconds = sum(s['duration_seconds'] for s in samples)
    report = {'run_id': run_id, 'model': DETECTOR.model, 'sample_fps': SAMPLE_FPS,
              'confidence': CONFIDENCE, 'analysis_seconds': analysis_seconds,
              'export_seconds': export_seconds, 'wall_seconds': wall_seconds,
              'cpu_seconds': cpu_seconds, 'video_seconds': video_seconds,
              'video_seconds_per_wall_second': video_seconds / wall_seconds,
              'average_cpu_cores': cpu_seconds / wall_seconds, 'before': before, 'after': after,
              'inference_run_wall_seconds': sum(s['inference_run_wall_seconds'] for s in results),
              'decoder_cpu_seconds': sum(s['decoder_cpu_seconds'] for s in results),
              'samples': results, 'export_mode': 'stream-copy; exact keyframe naming is outside this prototype'}
    (output_root / 'report.json').write_text(json.dumps(report, indent=2))
    PROGRESS.update(stage='finished')
    return report
