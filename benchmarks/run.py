#!/usr/bin/env python3
"""Run native Docker profiles and preserve evidence, without touching live media."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import platform
import statistics
import subprocess
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
PROFILES = [('1cpu-512m', '1', '512m'), ('2cpu-1g', '2', '1g')]
MODELS = [('yolox-nano', 'yolox'), ('yolox-tiny', 'yolox'), ('yolov8n', 'yolov8')]


def command(args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def request(port, endpoint, payload=None, timeout=900):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(f'http://127.0.0.1:{port}{endpoint}', data=data,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def wait_ready(port, container):
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            return request(port, '/health', timeout=2)
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            state = json.loads(command(['docker', 'inspect', container]))[0]['State']
            if not state['Running']:
                raise RuntimeError(f'Container exited: {state}')
            time.sleep(0.5)
    raise TimeoutError('Container did not become ready')


def build_model(name, family):
    model = ROOT / 'models' / f'{name}.onnx'
    if not model.is_file():
        raise FileNotFoundError(f'Model is not prepared: {model}')
    dockerfile = (f'FROM personcut-nas-bench:runtime\n'
                  f'COPY {name}.onnx /app/model.onnx\n'
                  f'ENV MODEL_NAME={name} MODEL_FAMILY={family}\n')
    cmd = ['docker', 'build', '-q', '-t', f'personcut-nas-bench:{name}',
           '-f', '-', str(ROOT / 'models')]
    subprocess.run(cmd, input=dockerfile, text=True, check=True, timeout=180)
    return json.loads(command(['docker', 'image', 'inspect', f'personcut-nas-bench:{name}']))[0]


def summarize(runs):
    return {
        'median_wall_seconds': statistics.median(r['wall_seconds'] for r in runs),
        'median_analysis_seconds': statistics.median(r['analysis_seconds'] for r in runs),
        'median_export_seconds': statistics.median(r['export_seconds'] for r in runs),
        'median_inference_run_wall_seconds': statistics.median(r['inference_run_wall_seconds'] for r in runs),
        'median_decoder_cpu_seconds': statistics.median(r['decoder_cpu_seconds'] for r in runs),
        'median_video_seconds_per_wall_second': statistics.median(r['video_seconds_per_wall_second'] for r in runs),
        'container_peak_bytes_including_cache': max(r['after']['memory.peak'] for r in runs),
        'service_peak_rss_bytes': max(r['after']['VmHWM_bytes'] for r in runs),
        'median_cpu_seconds': statistics.median(r['cpu_seconds'] for r in runs),
        'export_count_each_run': [sum(len(s['exports']) for s in r['samples']) for r in runs],
        'person_frames_each_run': [sum(s['person_frames'] for s in r['samples']) for r in runs],
        'analysis_identical_across_repeats': all(
            [(s['person_times'], s['segments']) for s in r['samples']] ==
            [(s['person_times'], s['segments']) for s in runs[0]['samples']] for r in runs),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--models', nargs='+', choices=[m[0] for m in MODELS],
                        default=[m[0] for m in MODELS])
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--profiles', nargs='+', choices=[p[0] for p in PROFILES],
                        default=[p[0] for p in PROFILES])
    parser.add_argument('--result-dir', type=Path)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error('repeats must be positive')
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    result_root = args.result_dir or ROOT / 'results' / stamp
    result_root.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((ROOT / 'samples' / 'manifest.json').read_text())
    expected_hashes = {s['name']: s['sha256'] for s in manifest}
    before_hashes = {name: fingerprint(ROOT / 'samples' / name) for name in expected_hashes}
    if before_hashes != expected_hashes:
        raise AssertionError('Sample manifest hashes do not match')
    engine = json.loads(command(['docker', 'info', '--format',
                                '{"os":{{json .OperatingSystem}},"architecture":{{json .Architecture}},'
                                '"cpus":{{json .NCPU}},"memory_bytes":{{json .MemTotal}},'
                                '"version":{{json .ServerVersion}}}']))
    report = {'host': {'platform': platform.platform(), 'machine': platform.machine()}, 'engine': engine,
              'ffmpeg_provenance': json.loads((ROOT / 'vendor' / 'provenance.json').read_text()),
              'scope': 'synthetic resource and pipeline validation; not NAS performance or detection accuracy',
              'samples': manifest, 'repeats': args.repeats, 'results': []}
    report_path = result_root / 'report.json'
    for name, family in MODELS:
        if name not in args.models:
            continue
        image = build_model(name, family)
        for label, cpus, memory in PROFILES:
            if label not in args.profiles:
                continue
            prefix = name + '-' + label
            work = result_root / prefix
            work.mkdir()
            output = work / 'exports'
            output.mkdir()
            container = 'personcut-nas-bench-' + stamp + '-' + prefix
            entry = {'model': name, 'family': family, 'profile': label,
                     'image_id': image['Id'], 'image_architecture': image['Architecture'],
                     'image_uncompressed_bytes': image['Size'],
                     'model_provenance': json.loads((ROOT / 'models' / f'{name}.json').read_text()),
                     'runs': [], 'status': 'pending'}
            print(f'START {prefix}', flush=True)
            try:
                cmd = ['docker', 'run', '-d', '--name', container, '--cpus', cpus,
                       '--memory', memory, '--memory-swap', memory, '--pids-limit', '128',
                       '--read-only', '--tmpfs', '/tmp:rw,size=64m',
                       '-e', 'ORT_THREADS=' + cpus, '-p', '127.0.0.1::8000',
                       '--mount', f'type=bind,src={ROOT / "samples"},dst=/input,readonly',
                       '--mount', f'type=bind,src={output},dst=/output',
                       f'personcut-nas-bench:{name}']
                entry['docker_command'] = cmd
                subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30)
                inspect = json.loads(command(['docker', 'inspect', container]))[0]
                entry['enforced_limits'] = {k: inspect['HostConfig'][k] for k in
                                             ('NanoCpus', 'Memory', 'MemorySwap', 'PidsLimit', 'ReadonlyRootfs')}
                port = int(inspect['NetworkSettings']['Ports']['8000/tcp'][0]['HostPort'])
                entry['health'] = wait_ready(port, container)
                time.sleep(1)
                entry['idle_metrics'] = request(port, '/health')['metrics']
                for repetition in range(args.repeats):
                    run = request(port, '/run', {'run_id': 'r' + str(repetition + 1)})
                    entry['runs'].append(run)
                    (work / f'run{repetition + 1}.json').write_text(json.dumps(run, indent=2))
                    print(f'RUN {prefix} #{repetition + 1}: {run["wall_seconds"]:.2f}s, '
                          f'peak={run["after"]["memory.peak"] / 1048576:.1f}MiB, '
                          f'exports={sum(len(s["exports"]) for s in run["samples"])}', flush=True)
                entry['summary'] = summarize(entry['runs'])
                final_metrics = request(port, '/health')['metrics']
                entry['final_metrics'] = final_metrics
                events = final_metrics.get('memory.events', {})
                if events.get('oom', 0) or events.get('oom_kill', 0):
                    raise RuntimeError('OOM events were observed')
                if not entry['summary']['analysis_identical_across_repeats']:
                    raise RuntimeError('Analysis differs across repeats')
                entry['status'] = 'passed'
            except Exception as exc:
                entry['status'] = 'failed'
                entry['error'] = repr(exc)
                print(f'FAIL {prefix}: {exc}', flush=True)
            finally:
                state = subprocess.run(['docker', 'inspect', container], capture_output=True, text=True)
                if state.returncode == 0:
                    entry['container_final_state'] = json.loads(state.stdout)[0]['State']
                    log = subprocess.run(['docker', 'logs', container], capture_output=True, text=True)
                    (work / 'container.log').write_text(log.stdout + log.stderr)
                    subprocess.run(['docker', 'rm', '-f', container], check=True, capture_output=True, text=True)
            report['results'].append(entry)
            report_path.write_text(json.dumps(report, indent=2))
    after_hashes = {name: fingerprint(ROOT / 'samples' / name) for name in expected_hashes}
    report['input_hashes_unchanged'] = after_hashes == expected_hashes
    report['all_profiles_passed'] = all(e['status'] == 'passed' for e in report['results'])
    report_path.write_text(json.dumps(report, indent=2))
    print('REPORT ' + str(report_path), flush=True)
    if not report['input_hashes_unchanged'] or not report['all_profiles_passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
