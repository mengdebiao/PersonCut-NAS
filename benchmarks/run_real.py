#!/usr/bin/env python3
"""Benchmark every supplied real video with isolated, read-only Docker inputs."""
import argparse
import datetime
import json
from pathlib import Path
import platform
import shutil
import subprocess
import time

from run import ROOT, PROFILES, command, fingerprint, request, summarize, wait_ready

MODELS = [('yolox-nano', 'yolox'), ('yolox-tiny', 'yolox'),
          ('yolox-s', 'yolox'), ('yolox-m', 'yolox'), ('yolov8n', 'yolov8')]


def build_model(name, family):
    dockerfile = ('FROM personcut-nas-bench:real-runtime\n'
                  f'COPY {name}.onnx /app/model.onnx\n'
                  f'ENV MODEL_NAME={name} MODEL_FAMILY={family}\n')
    subprocess.run(['docker', 'build', '-q', '-t', f'personcut-nas-real:{name}',
                    '-f', '-', str(ROOT / 'models')], input=dockerfile, text=True,
                   check=True, timeout=240)
    return json.loads(command(['docker', 'image', 'inspect', f'personcut-nas-real:{name}']))[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input-dir', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, default=ROOT / 'real-manifest.json')
    parser.add_argument('--result-dir', type=Path, required=True)
    parser.add_argument('--models', nargs='+', choices=[m[0] for m in MODELS], default=[m[0] for m in MODELS])
    parser.add_argument('--profiles', nargs='+', choices=[p[0] for p in PROFILES], default=[p[0] for p in PROFILES])
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--clip-seconds', type=float)
    parser.add_argument('--cpuset-cpus')
    args = parser.parse_args()
    assert args.repeats > 0
    source = args.input_dir.resolve()
    result = args.result_dir.resolve()
    result.mkdir(parents=True, exist_ok=False)
    manifest = json.loads(args.manifest.read_text())
    original_manifest = json.loads(args.manifest.read_text())
    for sample in manifest:
        assert not sample['synthetic']
        assert fingerprint(source / sample['name']) == sample['sha256']
        if args.clip_seconds:
            sample['full_duration_seconds'] = sample['duration_seconds']
            sample['duration_seconds'] = min(sample['duration_seconds'], args.clip_seconds)
    runtime_manifest = result / 'input-manifest.json'
    runtime_manifest.write_text(json.dumps(manifest, indent=2))
    engine = json.loads(command(['docker', 'info', '--format',
                                '{"os":{{json .OperatingSystem}},"architecture":{{json .Architecture}},'
                                '"cpus":{{json .NCPU}},"memory_bytes":{{json .MemTotal}},'
                                '"version":{{json .ServerVersion}}}']))
    report = {'host': {'platform': platform.platform(), 'machine': platform.machine()},
              'engine': engine, 'input_directory': str(source), 'samples': manifest,
              'original_samples': original_manifest, 'repeats': args.repeats,
              'scope': 'real footage resource, detection and export benchmark; Mac ARM64, not NAS x86 performance',
              'clip_seconds': args.clip_seconds, 'retained_export_repetitions': [1],
              'cpu_set': args.cpuset_cpus,
              'ffmpeg_provenance': json.loads((ROOT / 'vendor' / 'provenance.json').read_text()),
              'results': []}
    report_path = result / 'report.json'
    report_path.write_text(json.dumps(report, indent=2))
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    for name, family in MODELS:
        if name not in args.models:
            continue
        image = build_model(name, family)
        for label, cpus, memory in PROFILES:
            if label not in args.profiles:
                continue
            prefix = name + '-' + label
            work = result / prefix
            output = work / 'exports'
            output.mkdir(parents=True)
            container = 'personcut-nas-real-' + stamp + '-' + prefix
            entry = {'model': name, 'family': family, 'profile': label,
                     'image_id': image['Id'], 'image_architecture': image['Architecture'],
                     'image_uncompressed_bytes': image['Size'],
                     'model_provenance': json.loads((ROOT / 'models' / f'{name}.json').read_text()),
                     'runs': [], 'status': 'pending'}
            report['results'].append(entry)
            print('START ' + prefix, flush=True)
            try:
                cmd = ['docker', 'run', '-d', '--name', container, '--cpus', cpus,
                       '--memory', memory, '--memory-swap', memory, '--pids-limit', '128',
                       '--read-only', '--tmpfs', '/tmp:rw,size=64m',
                       '-e', 'ORT_THREADS=' + cpus, '-e', 'INPUT_MANIFEST=/input-manifest.json',
                       '-p', '127.0.0.1::8000',
                       '--mount', f'type=bind,src={source},dst=/input,readonly',
                       '--mount', f'type=bind,src={runtime_manifest},dst=/input-manifest.json,readonly',
                       '--mount', f'type=bind,src={output},dst=/output',
                       f'personcut-nas-real:{name}']
                if args.cpuset_cpus:
                    cmd[2:2] = ['--cpuset-cpus', args.cpuset_cpus]
                entry['docker_command'] = cmd
                subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30)
                inspect = json.loads(command(['docker', 'inspect', container]))[0]
                entry['enforced_limits'] = {k: inspect['HostConfig'][k] for k in
                    ('NanoCpus', 'Memory', 'MemorySwap', 'PidsLimit', 'ReadonlyRootfs', 'CpusetCpus')}
                entry['input_mounts'] = [m for m in inspect['Mounts'] if m['Destination'].startswith('/input')]
                port = int(inspect['NetworkSettings']['Ports']['8000/tcp'][0]['HostPort'])
                entry['health'] = wait_ready(port, container)
                entry['idle_metrics'] = request(port, '/health')['metrics']
                for repetition in range(args.repeats):
                    assert shutil.disk_usage(result).free > 3 * 1024**3, 'Low disk space'
                    run = request(port, '/run', {'run_id': 'r' + str(repetition + 1)}, timeout=21600)
                    entry['runs'].append(run)
                    (work / f'run{repetition + 1}.json').write_text(json.dumps(run, indent=2))
                    print(f'RUN {prefix} #{repetition + 1}: {run["wall_seconds"]:.2f}s, '
                          f'peak={run["after"]["memory.peak"] / 1048576:.1f}MiB, '
                          f'exports={sum(len(s["exports"]) for s in run["samples"])}', flush=True)
                    if repetition > 0:
                        shutil.rmtree(output / ('r' + str(repetition + 1)))
                    report_path.write_text(json.dumps(report, indent=2))
                entry['summary'] = summarize(entry['runs'])
                entry['final_metrics'] = request(port, '/health')['metrics']
                events = entry['final_metrics']['memory.events']
                assert not events.get('oom') and not events.get('oom_kill'), 'OOM observed'
                assert entry['summary']['analysis_identical_across_repeats'], 'Nondeterministic results'
                entry['status'] = 'passed'
            except Exception as exc:
                entry['status'] = 'failed'
                entry['error'] = repr(exc)
                print('FAIL ' + prefix + ': ' + repr(exc), flush=True)
            finally:
                state = subprocess.run(['docker', 'inspect', container], capture_output=True, text=True)
                if state.returncode == 0:
                    inspect = json.loads(state.stdout)[0]
                    entry['container_final_state'] = inspect['State']
                    if inspect['State']['Running']:
                        try:
                            entry['failure_metrics'] = request(port, '/health', timeout=3)['metrics']
                        except Exception:
                            pass
                    log = subprocess.run(['docker', 'logs', container], capture_output=True, text=True)
                    (work / 'container.log').write_text(log.stdout + log.stderr)
                    subprocess.run(['docker', 'rm', '-f', container], check=True, capture_output=True)
                report_path.write_text(json.dumps(report, indent=2))
    report['input_hashes_unchanged'] = all(fingerprint(source / s['name']) == s['sha256'] for s in original_manifest)
    report['all_profiles_passed'] = all(e['status'] == 'passed' for e in report['results'])
    report_path.write_text(json.dumps(report, indent=2))
    print('REPORT ' + str(report_path), flush=True)
    assert report['input_hashes_unchanged']


if __name__ == '__main__':
    main()
