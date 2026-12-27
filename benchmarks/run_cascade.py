#!/usr/bin/env python3
"""Run real Tiny-first / S-or-M review inference and preserve evidence."""
import argparse
import datetime
import json
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

from run import ROOT, command, fingerprint, request, summarize, wait_ready

IMAGE = 'personcut-nas-real:tiny-s-cascade'
SOURCES = ('service.py', 'cascade_service.py', 'cascade_logic.py',
           'test_cascade_pipeline.py', 'test_cascade_logic.py', 'test_cascade_model_choice.py')


def build_image(high_model='yolox-s'):
    assert high_model in ('yolox-s', 'yolox-m')
    models = ('yolox-tiny', high_model)
    short = high_model.rsplit('-', 1)[1]
    tag = 'personcut-nas-real:tiny-' + short + '-cascade'
    with tempfile.TemporaryDirectory(prefix='personcut-cascade-build-') as temporary:
        context = Path(temporary)
        for name in SOURCES:
            shutil.copyfile(ROOT / name, context / name)
        for model in models:
            shutil.copyfile(ROOT / 'models' / (model + '.onnx'), context / (model + '.onnx'))
        (context / 'Dockerfile').write_text(
            'FROM personcut-nas-bench:real-runtime\n'
            'COPY *.py /app/\n'
            'COPY yolox-tiny.onnx /app/tiny.onnx\n'
            f'COPY {high_model}.onnx /app/{short}.onnx\n'
            f'ENV REVIEW_MODEL={high_model}\n'
            'CMD ["uvicorn", "cascade_service:app", "--host", "0.0.0.0", '
            '"--port", "8000", "--workers", "1", "--no-access-log"]\n')
        subprocess.run(['docker', 'build', '-q', '-t', tag, str(context)],
                       check=True, timeout=240)
    return json.loads(command(['docker', 'image', 'inspect', tag]))[0]


def save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2))
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--build-only', action='store_true')
    parser.add_argument('--input-dir', type=Path)
    parser.add_argument('--manifest', type=Path, default=ROOT / 'real-manifest.json')
    parser.add_argument('--result-dir', type=Path)
    parser.add_argument('--cpuset-cpus', default='2,3')
    parser.add_argument('--high-model', choices=['yolox-s', 'yolox-m'], default='yolox-s')
    args = parser.parse_args()
    models = ('yolox-tiny', args.high_model)
    short = args.high_model.rsplit('-', 1)[1]
    review_key = short + '_review'
    image = build_image(args.high_model)
    if args.build_only:
        print(json.dumps({k: image[k] for k in ('Id', 'Architecture', 'Size')}), flush=True)
        return
    if not args.input_dir or not args.result_dir:
        parser.error('A full run requires --input-dir and --result-dir')
    source, result = args.input_dir.resolve(), args.result_dir.resolve()
    manifest = json.loads(args.manifest.read_text())
    assert len(manifest) == 5 and all(not s['synthetic'] for s in manifest)
    before_hashes = {s['name']: fingerprint(source / s['name']) for s in manifest}
    assert before_hashes == {s['name']: s['sha256'] for s in manifest}
    provenance = {name: json.loads((ROOT / 'models' / (name + '.json')).read_text()) for name in models}
    model_hashes = {name: fingerprint(ROOT / 'models' / (name + '.onnx')) for name in models}
    assert model_hashes == {name: p['sha256'] for name, p in provenance.items()}
    source_hashes = {name: fingerprint(ROOT / name) for name in SOURCES}
    result.mkdir(parents=True, exist_ok=False)
    assert shutil.disk_usage(result).free > 3 * 1024**3, 'Low disk space'
    runtime_manifest = result / 'input-manifest.json'
    save(runtime_manifest, manifest)
    prefix = 'tiny-' + short + '-cascade-2cpu-1g'
    work = result / prefix
    output = work / 'exports'
    output.mkdir(parents=True)
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    container = 'personcut-nas-cascade-' + short + '-' + stamp
    engine = json.loads(command(['docker', 'info', '--format',
        '{"os":{{json .OperatingSystem}},"architecture":{{json .Architecture}},'
        '"cpus":{{json .NCPU}},"memory_bytes":{{json .MemTotal}},'
        '"version":{{json .ServerVersion}}}']))
    entry = {'model': 'yolox-tiny+' + args.high_model, 'family': 'yolox-cascade',
             'review_model': args.high_model,
             'profile': '2cpu-1g', 'image_id': image['Id'],
             'image_architecture': image['Architecture'], 'image_uncompressed_bytes': image['Size'],
             'model_provenance': provenance, 'model_hashes_before': model_hashes,
             'source_hashes': source_hashes, 'runs': [], 'status': 'pending',
             'evidence_directory': str(work)}
    report = {'created_at_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'host': {'platform': platform.platform(), 'machine': platform.machine()},
              'engine': engine, 'input_directory': str(source), 'samples': manifest,
              'repeats': 1, 'cpu_set': args.cpuset_cpus,
              'scope': 'Fresh inference on five real videos; Mac Docker, not NAS hardware performance',
              'policy': {'sample_fps': 1, 'confidence': .3, 'review_radius_seconds': 5,
                         'fusion': 'Tiny OR ' + short.upper(), 'decoder_passes_per_video': 1},
              'ffmpeg_provenance': json.loads((ROOT / 'vendor' / 'provenance.json').read_text()),
              'results': [entry]}
    report_path = result / 'report.json'
    save(report_path, report)
    try:
        cmd = ['docker', 'run', '-d', '--name', container, '--cpuset-cpus', args.cpuset_cpus,
               '--cpus', '2', '--memory', '1g', '--memory-swap', '1g', '--pids-limit', '128',
               '--read-only', '--tmpfs', '/tmp:rw,size=64m', '-e', 'ORT_THREADS=2',
               '-e', 'INPUT_MANIFEST=/input-manifest.json', '-e', 'REVIEW_RADIUS_SECONDS=5',
               '-p', '127.0.0.1::8000',
               '--mount', f'type=bind,src={source},dst=/input,readonly',
               '--mount', f'type=bind,src={runtime_manifest},dst=/input-manifest.json,readonly',
               '--mount', f'type=bind,src={output},dst=/output', image['Id']]
        entry['docker_command'] = cmd
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30)
        inspect = json.loads(command(['docker', 'inspect', container]))[0]
        assert inspect['Image'] == image['Id']
        entry['container_image_id'] = inspect['Image']
        entry['enforced_limits'] = {k: inspect['HostConfig'][k] for k in
            ('NanoCpus', 'Memory', 'MemorySwap', 'PidsLimit', 'ReadonlyRootfs', 'CpusetCpus')}
        entry['mounts'] = inspect['Mounts']
        port = int(inspect['NetworkSettings']['Ports']['8000/tcp'][0]['HostPort'])
        entry['port'] = port
        entry['health'] = wait_ready(port, container)
        entry['idle_metrics'] = request(port, '/health')['metrics']
        entry['status'] = 'running'
        save(report_path, report)
        print(f'START {prefix} container={container} port={port}', flush=True)
        run = request(port, '/run', {'run_id': 'r1'}, timeout=21600)
        entry['runs'].append(run)
        save(work / 'run1.json', run)
        entry['summary'] = summarize(entry['runs'])
        entry['final_metrics'] = request(port, '/health')['metrics']
        events = entry['final_metrics']['memory.events']
        assert not events.get('oom') and not events.get('oom_kill'), 'OOM observed'
        assert entry['final_metrics']['memory.swap.current'] == 0
        entry['status'] = 'passed'
        print(f'RUN {run["wall_seconds"]:.2f}s '
              f'peak={run["after"]["memory.peak"] / 1048576:.1f}MiB '
              f'frames={sum(s["frames"] for s in run["samples"])} '
              f'reviewed={sum(s[review_key]["reviewed_frames"] for s in run["samples"])}', flush=True)
    except Exception as error:
        entry.update(status='failed', error=repr(error))
        print('FAIL ' + repr(error), flush=True)
    finally:
        state = subprocess.run(['docker', 'inspect', container], capture_output=True, text=True)
        if state.returncode == 0:
            entry['container_final_state'] = json.loads(state.stdout)[0]['State']
            log = subprocess.run(['docker', 'logs', container], capture_output=True, text=True)
            (work / 'container.log').write_text(log.stdout + log.stderr)
            subprocess.run(['docker', 'rm', '-f', container], check=True, capture_output=True, timeout=30)
        report['input_hashes_after'] = {s['name']: fingerprint(source / s['name']) for s in manifest}
        report['input_hashes_unchanged'] = report['input_hashes_after'] == before_hashes
        entry['model_hashes_after'] = {name: fingerprint(ROOT / 'models' / (name + '.onnx')) for name in models}
        report['model_hashes_unchanged'] = entry['model_hashes_after'] == model_hashes
        report['all_profiles_passed'] = entry['status'] == 'passed'
        save(report_path, report)
    print('REPORT ' + str(report_path), flush=True)
    if not (report['all_profiles_passed'] and report['input_hashes_unchanged'] and report['model_hashes_unchanged']):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
