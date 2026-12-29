"""Bounded, optional YAMNet audio inference and temporal event merging."""

import hashlib
import math
import os
import selectors
import subprocess
import tempfile
import time

import numpy as np

SAMPLE_RATE = 16000
HOP_SAMPLES = 3840
CRY_CLASS = 20
MODEL_SHA256 = '4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf'


class CryEvents:
    """Keep anchored cry bouts; count positive-window coverage without overlap."""
    def __init__(self, duration, confidence, minimum, window_seconds):
        self.duration, self.confidence = duration, confidence
        self.minimum, self.window = minimum, window_seconds
        self.continuation = confidence / 2
        self.pause = .5
        self.events = []
        self.start = None
        self.last = None
        self.end = self.support = self.peak = 0

    def finish(self):
        if (self.start is not None and self.peak >= self.confidence
                and self.support + 1e-8 >= self.minimum):
            self.events.append(dict(start=self.start, end=self.end, score=self.peak))
        self.start = None
        self.support = self.peak = 0
        return self.events

    def push(self, t, score, valid_seconds=None):
        if not math.isfinite(t) or not math.isfinite(score) or not 0 <= score <= 1:
            raise RuntimeError('哭声模型返回无效结果')
        hop = HOP_SAMPLES / SAMPLE_RATE
        if self.start is not None and (t > self.end + self.pause + 1e-6
                                      or self.last is not None and t - self.last > hop + 1e-6):
            self.finish()
        self.last = t
        if score < self.continuation:
            return
        available = min(self.window if valid_seconds is None else valid_seconds, max(0, self.duration - t))
        if available <= 0:
            return
        if self.start is None:
            self.start = t
            self.end = t
        end = t + available
        self.support += max(0, end - max(t, self.end))
        self.end = max(self.end, end)
        self.peak = max(self.peak, score)


def cry_events(scores, duration, confidence, minimum, window_seconds):
    events = CryEvents(duration, confidence, minimum, window_seconds)
    for t, score in scores:
        events.push(t, score)
    return events.finish()


def merge_audio_result(visual, audio, duration, rules):
    intervals = list(visual['segments'])
    events = audio['events']
    for event in events:
        intervals.append((max(0, event['start'] - rules['before_seconds']),
                          min(duration, event['end'] + rules['after_seconds'])))
    merged = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if merged and start <= merged[-1][1] + rules['merge_seconds']:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return visual | dict(segments=merged, audio=audio)


class Yamnet:
    def __init__(self, path):
        # No LiteRT import or model allocation while the camera's audio option is off.
        from ai_edge_litert.interpreter import Interpreter

        if hashlib.sha256(path.read_bytes()).hexdigest() != MODEL_SHA256:
            raise RuntimeError('YAMNet 模型校验失败，请检查内置模型')
        self.interpreter = Interpreter(model_path=str(path), num_threads=1)
        self.interpreter.allocate_tensors()
        inputs, outputs = self.interpreter.get_input_details(), self.interpreter.get_output_details()
        if (len(inputs) != 1 or len(outputs) != 1 or inputs[0]['dtype'] != np.float32
                or tuple(inputs[0]['shape']) != (15600,) or tuple(outputs[0]['shape']) != (1, 521)):
            raise RuntimeError('YAMNet 模型输入输出不符，请检查内置模型')
        self.input, self.output = inputs[0]['index'], outputs[0]['index']
        self.samples = int(inputs[0]['shape'][0])

    def score(self, waveform):
        self.interpreter.set_tensor(self.input, waveform)
        self.interpreter.invoke()
        value = float(self.interpreter.get_tensor(self.output)[0, CRY_CLASS])
        if not math.isfinite(value) or not 0 <= value <= 1:
            raise RuntimeError('哭声模型返回无效结果')
        return value


class AudioAnalyzer:
    def __init__(self, model_dir):
        self.model_dir, self.model = model_dir, None

    def analyze(self, path, duration, rules, check, progress):
        started = time.monotonic()
        check()
        if self.model is None:
            self.model = Yamnet(self.model_dir / 'yamnet.tflite')
        window, hop = self.model.samples, HOP_SAMPLES
        command = ['ffmpeg', '-v', 'error', '-nostdin', '-threads', '1', '-i', str(path),
                   '-map', '0:a:0', '-vn', '-af', 'aresample=16000:async=1:first_pts=0',
                   '-ac', '1', '-ar', str(SAMPLE_RATE), '-threads', '1', '-filter_threads', '1',
                   '-c:a', 'pcm_f32le', '-f', 'f32le', 'pipe:1']
        pending = bytearray()
        events = CryEvents(duration, rules['cry_confidence'], rules['cry_min_seconds'], window / SAMPLE_RATE)
        windows, peak_score = 0, 0
        offset, total, last_end = 0, 0, 0

        def predict(samples):
            nonlocal last_end, windows, peak_score
            check()
            waveform = np.zeros(window, dtype=np.float32)
            waveform[:len(samples)] = samples
            if not np.isfinite(waveform).all():
                raise RuntimeError('音轨包含无效采样数据')
            score = self.model.score(waveform)
            if not math.isfinite(score) or not 0 <= score <= 1:
                raise RuntimeError('哭声模型返回无效结果')
            events.push(offset / SAMPLE_RATE, score, len(samples) / SAMPLE_RATE)
            windows += 1
            peak_score = max(peak_score, score)
            last_end = offset + len(samples)
            progress(min(duration, last_end / SAMPLE_RATE), windows)

        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors)
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    deadline = time.monotonic() + 60
                    while True:
                        check()
                        if time.monotonic() > deadline:
                            raise RuntimeError('音轨解码超时')
                        if not selector.select(.2):
                            continue
                        chunk = os.read(process.stdout.fileno(), 65536)
                        if not chunk:
                            break
                        deadline = time.monotonic() + 60
                        total += len(chunk)
                        if total > (duration + 2) * SAMPLE_RATE * 4:
                            raise RuntimeError('音轨长度超过录像时长，无法安全对齐')
                        pending.extend(chunk)
                        while len(pending) >= window * 4:
                            predict(np.frombuffer(pending[:window * 4], dtype='<f4'))
                            del pending[:hop * 4]
                            offset += hop
                process.wait(timeout=3)
                if process.returncode or total == 0 or total % 4:
                    errors.seek(0)
                    detail = errors.read().decode(errors='replace')[-1000:]
                    raise RuntimeError('音轨解码失败，原片将保留：' + detail)
                if total // 4 > last_end:
                    predict(np.frombuffer(pending, dtype='<f4'))
                check()
                # FFmpeg may finish successfully with decode errors and partial audio.
                errors.seek(0)
                if errors.read(1):
                    raise RuntimeError('音轨解码不完整，原片将保留')
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                process.stdout.close()
        return dict(status='completed', model='yamnet', events=events.finish(), windows=windows,
                    seconds=round(time.monotonic() - started, 4),
                    peak_score=peak_score, decoded_seconds=total / 4 / SAMPLE_RATE)
