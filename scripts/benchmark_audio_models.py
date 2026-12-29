#!/usr/bin/env python3
"""Compare externally prepared EfficientAT ONNX exports with the pinned YAMNet.

Research only: artifacts must contain the upstream mel basis, Hann window,
ONNX models and PyTorch reference outputs. Fixtures contain a public manifest,
32 kHz float32 PCM, 16 kHz PCM MOVs, and optional anonymized camera PCM.
"""
import argparse
import json
import resource
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort

from personcut.audio import HOP_SAMPLES, SAMPLE_RATE, AudioAnalyzer, Yamnet, cry_events
from personcut.config import DEFAULTS


class EfficientAudio:
    def __init__(self, artifacts, name):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        self.session = ort.InferenceSession(str(artifacts / (name + '.onnx')), options,
                                            providers=['CPUExecutionProvider'])
        self.basis = np.load(artifacts / 'mel-basis.npy')
        self.window = np.pad(np.load(artifacts / 'hann.npy'), (112, 112))
        cry = json.loads((artifacts / 'cry-class.json').read_text())
        if cry['display_name'] != 'Baby cry, infant cry' or cry['mid'] != '/t/dd00002':
            raise RuntimeError('Incorrect upstream infant cry class')
        self.cry_class = int(cry['index'])

    def spectrogram(self, waveform):
        emphasized = waveform[1:] - np.float32(.97) * waveform[:-1]
        padded = np.pad(emphasized, (512, 512), mode='reflect')
        frames = np.lib.stride_tricks.sliding_window_view(padded, 1024)[::320]
        spectrum = np.fft.rfft(frames * self.window, axis=1)
        power = (spectrum.real ** 2 + spectrum.imag ** 2).astype(np.float32)
        mel = self.basis @ power.T
        return ((np.log(mel + np.float32(.00001)) + np.float32(4.5)) / np.float32(5))[None, None]

    def score(self, waveform):
        return self.session.run(None, {'spec': self.spectrogram(waveform)})[0]

    def verify(self, artifacts, name):
        result = []
        frames = self.session.get_inputs()[0].shape[-1]
        lengths = (frames // 100,) if isinstance(frames, int) else (1, 2, 5)
        for seconds in lengths:
            wave = np.load(artifacts / f'wave-{seconds}.npy')
            expected_spec = np.load(artifacts / f'spec-{seconds}.npy')
            expected_scores = np.load(artifacts / f'{name}-score-{seconds}.npy')
            spec_error = float(np.max(np.abs(self.spectrogram(wave) - expected_spec)))
            scores_error = float(np.max(np.abs(self.score(wave) - expected_scores)))
            if spec_error > .0001 or scores_error > .0001:
                raise RuntimeError(f'Upstream parity failed: {name} {seconds}s {spec_error} {scores_error}')
            result.append(dict(seconds=seconds, spectrogram_max_error=spec_error,
                               scores_max_error=scores_error))
        for key in ('cry', 'rain', 'speech', 'silence'):
            wave = np.load(artifacts / f'real-wave-{key}.npy')
            expected_spec = np.load(artifacts / f'real-spec-{key}.npy')
            expected_scores = np.load(artifacts / f'{name}-real-score-{key}.npy')
            spec_error = float(np.max(np.abs(self.spectrogram(wave) - expected_spec)))
            scores_error = float(np.max(np.abs(self.score(wave) - expected_scores)))
            if spec_error > .0001 or scores_error > .0001:
                raise RuntimeError(f'Real audio parity failed: {name} {key} {spec_error} {scores_error}')
            result.append(dict(fixture=key, spectrogram_max_error=spec_error,
                               scores_max_error=scores_error))
        return result

    def analyze(self, waveform, window_seconds=5, hop_seconds=.24):
        window, hop = round(window_seconds * 32000), round(hop_seconds * 32000)
        scores = []
        for offset in range(0, max(1, len(waveform) - window + 1), hop):
            chunk = waveform[offset:offset + window]
            if len(chunk) < window:
                chunk = np.pad(chunk, (0, window - len(chunk)))
            scores.append((offset / 32000, float(self.score(chunk)[0, self.cry_class])))
        if len(waveform) > window and (len(waveform) - window) % hop:
            offset = ((len(waveform) - window) // hop + 1) * hop
            chunk = np.pad(waveform[offset:], (0, window - len(waveform[offset:])))
            scores.append((offset / 32000, float(self.score(chunk)[0, self.cry_class])))
        return scores


def summarize(rows, threshold):
    positive = [r for r in rows if r['category'] == 'crying_baby']
    negative = [r for r in rows if r['category'] != 'crying_baby' and r['evaluation'] != 'disputed']
    return dict(threshold=threshold, positive_count=len(positive), negative_count=len(negative),
                positive_detected=sum(r['peak_score'] >= threshold for r in positive),
                positive_missed=[r['file'] for r in positive if r['peak_score'] < threshold],
                other_triggered=[r['file'] for r in negative if r['peak_score'] >= threshold])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--fixtures', type=Path, required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--camera-only', action='store_true')
    parser.add_argument('--window-seconds', type=int, default=5)
    args = parser.parse_args()
    rows = json.loads((args.fixtures / 'manifest.json').read_text())
    camera = args.fixtures / 'camera.f32'
    result = dict(model=args.model, window_seconds=args.window_seconds, hop_seconds=.24, samples=[])
    if args.model == 'yamnet':
        analyzer = AudioAnalyzer(Path('models'))
        for row in ([] if args.camera_only else rows):
            duration = (args.fixtures / (row['file'] + '.f32')).stat().st_size / 4 / 32000
            audio = analyzer.analyze(args.fixtures / (row['file'] + '.mov'), duration,
                                     DEFAULTS, lambda: None, lambda *a: None)
            result['samples'].append({k: row[k] for k in ('file', 'category', 'evaluation')} | audio)
        result['window_seconds'], result['hop_seconds'] = .975, .24
        if args.camera_only:
            model = Yamnet(Path('models/yamnet.tflite'))
            waveform = np.fromfile(args.fixtures / 'camera-16k.f32', dtype='<f4')
            duration = len(waveform) / SAMPLE_RATE
            runs = []
            for repeat in range(args.repeats):
                started = time.perf_counter()
                offsets = list(range(0, max(1, len(waveform) - model.samples + 1), HOP_SAMPLES))
                if offsets[-1] + model.samples < len(waveform):
                    offsets.append(offsets[-1] + HOP_SAMPLES)
                scores = []
                for offset in offsets:
                    chunk = waveform[offset:offset + model.samples]
                    chunk = np.pad(chunk, (0, model.samples - len(chunk)))
                    scores.append((offset / SAMPLE_RATE, model.score(chunk)))
                runs.append(dict(seconds=round(time.perf_counter() - started, 4), windows=len(scores)))
            result['camera'] = dict(duration_seconds=duration, runs=runs,
                                    events=cry_events(scores, duration, .3, .5, .975),
                                    peak_score=max(s for _, s in scores))
    else:
        analyzer = EfficientAudio(args.artifacts, args.model)
        result['parity'] = analyzer.verify(args.artifacts, args.model)
        if not args.camera_only:
            for row in rows:
                waveform = np.fromfile(args.fixtures / (row['file'] + '.f32'), dtype='<f4')
                started = time.perf_counter()
                scores = analyzer.analyze(waveform, args.window_seconds)
                result['samples'].append({k: row[k] for k in ('file', 'category', 'evaluation')} |
                                         dict(peak_score=max(s for _, s in scores),
                                              seconds=round(time.perf_counter() - started, 4)))
            print(f'{args.model}: {len(result["samples"])} public samples completed', flush=True)
        if camera.exists():
            waveform = np.fromfile(camera, dtype='<f4')
            duration = len(waveform) / 32000
            runs = []
            for repeat in range(args.repeats):
                started = time.perf_counter()
                scores = analyzer.analyze(waveform, args.window_seconds)
                runs.append(dict(seconds=round(time.perf_counter() - started, 4), windows=len(scores)))
                print(f'{args.model}: camera run {repeat + 1} completed in {runs[-1]["seconds"]}s', flush=True)
            result['camera'] = dict(duration_seconds=duration, runs=runs,
                                    events=cry_events(scores, duration, .3, .5, args.window_seconds),
                                    threshold_events={str(t): cry_events(scores, duration, t, .5, args.window_seconds)
                                                      for t in (.1, .2, .3, .4, .5)},
                                    peak_score=max(s for _, s in scores))
    if result['samples']:
        result['thresholds'] = [summarize(result['samples'], t)
                                for t in (.01, .02, .03, .05, .075, .1, .15, .2, .3, .4, .5)]
    cgroup = Path('/sys/fs/cgroup')
    result['cgroup'] = {name: (cgroup / name).read_text().strip()
                        for name in ('cpu.max', 'memory.max', 'memory.swap.max', 'memory.peak')}
    result['peak_rss_mib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    args.output.write_text(json.dumps(result, indent=2))
    print(json.dumps({k: v for k, v in result.items() if k not in ('samples', 'camera')}, indent=2), flush=True)
    if 'camera' in result:
        print(json.dumps({k: v for k, v in result['camera'].items() if k != 'threshold_events'}, indent=2), flush=True)


if __name__ == '__main__':
    main()
