"""Real Tiny + S/M inference, sharing one decoder and bounded frame lookahead."""
from contextlib import asynccontextmanager
import os
import resource
import subprocess
import tempfile
import time

from fastapi import FastAPI
import numpy as np

from cascade_logic import ReviewQueue, segments_from_hits
import service


def decode_pairs(path, duration, stats):
    # Scale both inputs directly from the same original frame. Scaling the
    # 416 input up to 640 would change the S baseline and invalidate comparison.
    def branch(label, size, extra=''):
        return (f'[{label}]scale={size}:{size}:force_original_aspect_ratio=decrease:flags=bilinear,'
                f'pad={size}:{size}:0:0:color=0x727272,format=bgr24{extra}[{label}out]')
    filters = ('[0:v]fps=1,split=2[lo][hi];' +
               branch('lo', 416, ',pad=416:640:0:0:color=0x727272') + ';' +
               branch('hi', 640) + ';[loout][hiout]hstack=inputs=2[out]')
    command = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-threads', '1',
               '-i', str(path), '-t', str(duration), '-an', '-filter_complex', filters,
               '-filter_complex_threads', '1', '-map', '[out]', '-threads', '1',
               '-f', 'rawvideo', '-pix_fmt', 'bgr24', 'pipe:1']
    stats['decoder_command'] = command
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    errors = tempfile.TemporaryFile()
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
    try:
        frame_bytes = 640 * (416 + 640) * 3
        while True:
            packed = process.stdout.read(frame_bytes)
            if not packed:
                break
            if len(packed) != frame_bytes:
                raise RuntimeError('Partial paired frame from decoder')
            pixels = np.frombuffer(packed, np.uint8).reshape(640, 1056, 3)
            yield pixels[:416, :416].tobytes(), pixels[:, 416:].tobytes()
        code = process.wait(timeout=30)
        errors.seek(0)
        stats['decoder_messages'] = errors.read().decode(errors='replace')[-8000:]
        if code:
            raise RuntimeError(stats['decoder_messages'])
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()
        errors.close()
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        stats['decoder_cpu_seconds'] = (after.ru_utime + after.ru_stime
                                        - before.ru_utime - before.ru_stime)
        stats['decode_passes'] = 1


class CascadeDetector:
    def __init__(self):
        start = time.perf_counter()
        self.tiny = service.Detector('/app/tiny.onnx', 'yolox-tiny', 'yolox')
        tiny_ready = time.perf_counter()
        self.high_model = os.environ.get('REVIEW_MODEL', 'yolox-s')
        if self.high_model not in ('yolox-s', 'yolox-m'):
            raise ValueError('Review model must be yolox-s or yolox-m')
        self.high_short = self.high_model.rsplit('-', 1)[1]
        self.review_key = self.high_short + '_review'
        self.high = service.Detector('/app/' + self.high_short + '.onnx', self.high_model, 'yolox')
        self.model_startup_seconds = {'tiny': tiny_ready - start,
                                      self.high_short: time.perf_counter() - tiny_ready}
        self.radius = int(os.environ.get('REVIEW_RADIUS_SECONDS', '5'))
        self.model = 'yolox-tiny+' + self.high_model
        self.family = 'yolox-cascade'
        self.height, self.width = self.high.height, self.high.width
        self.session = self.high.session
        assert (self.tiny.height, self.tiny.width) == (416, 416)
        assert (self.height, self.width) == (640, 640)

    def analyze(self, path, duration):
        queue = ReviewQueue(self.radius)
        low_counts, low_scores, low_hits = [], [], []
        high_counts, high_scores, reviewed = [], [], []
        final_counts, final_scores = [], []
        inference = {'tiny': 0.0, self.high_short: 0.0}
        decoder = {}

        def review(item):
            if not item['selected']:
                return
            index = item['index']
            count, score, elapsed = self.high.detect(item['payload'])
            reviewed.append(index)
            high_counts[index], high_scores[index] = count, score
            # Supplement Tiny detections; do not remove an initial hit solely
            # because S disagrees. Counts are a presence proxy, not a headcount.
            final_counts[index] = max(low_counts[index], count)
            final_scores[index] = max(low_scores[index], score)
            inference[self.high_short] += elapsed

        for index, (tiny_frame, high_frame) in enumerate(decode_pairs(path, duration, decoder)):
            count, score, elapsed = self.tiny.detect(tiny_frame)
            low_counts.append(count)
            low_scores.append(score)
            final_counts.append(count)
            final_scores.append(score)
            high_counts.append(0)
            high_scores.append(None)
            inference['tiny'] += elapsed
            if count:
                low_hits.append(float(index))
            for item in queue.push(index, bool(count), high_frame):
                review(item)
            if (index + 1) % 30 == 0:
                service.PROGRESS.update(stage='tiny-initial-and-' + self.high_short + '-review', frames=index + 1,
                                        reviewed_frames=len(reviewed),
                                        elapsed_seconds=time.perf_counter() - service.PROGRESS['started'])
        for item in queue.finish():
            review(item)
        frames = len(low_counts)
        if abs(frames - duration) > 1:
            raise RuntimeError(f'Frame count mismatch: {frames} vs {duration}')
        hits = [float(i) for i, count in enumerate(final_counts) if count]
        return {'frames': frames, 'person_frames': len(hits), 'person_times': hits,
                'inference_run_wall_seconds': sum(inference.values()),
                'max_person_score': max(final_scores, default=0),
                'frame_scores': final_scores, 'frame_counts': final_counts,
                'segments': segments_from_hits(hits, duration), **decoder,
                'tiny': {'frame_counts': low_counts, 'frame_scores': low_scores,
                         'person_times': low_hits, 'person_frames': len(low_hits),
                         'inference_run_wall_seconds': inference['tiny']},
                self.review_key: {'frame_counts': high_counts, 'frame_scores': high_scores,
                             'reviewed_indices': reviewed, 'reviewed_frames': len(reviewed),
                             'inference_run_wall_seconds': inference[self.high_short]},
                'cascade': {'radius_seconds': self.radius, 'fusion': 'presence union',
                            'review_model': self.high_model,
                            'max_buffered_frames': queue.peak_pending,
                            'buffer_frame_bytes': 640 * 640 * 3}}


@asynccontextmanager
async def lifespan(app):
    start = time.perf_counter()
    service.DETECTOR = CascadeDetector()
    service.STARTUP_SECONDS = time.perf_counter() - start
    yield


app = FastAPI(lifespan=lifespan)


@app.get('/health')
def health():
    result = service.health()
    result['cascade'] = {'low_model': 'yolox-tiny', 'high_model': service.DETECTOR.high_model,
                         'inputs': {'tiny': [416, 416], service.DETECTOR.high_short: [640, 640]},
                         'radius_seconds': service.DETECTOR.radius,
                         'model_startup_seconds': service.DETECTOR.model_startup_seconds,
                         'fusion': 'presence union', 'decoder_passes_per_video': 1}
    return result


app.get('/progress')(service.progress)
app.post('/run')(service.run)
