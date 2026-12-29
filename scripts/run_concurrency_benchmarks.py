#!/usr/bin/env python3
"""Run a sequential, balanced 2 CPU × 2/4 GiB × 1–4 concurrency matrix."""

import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path


def command(args):
    return subprocess.check_output(args, text=True).strip()


def cpu_name():
    if platform.system() == 'Darwin':
        return command(['sysctl', '-n', 'machdep.cpu.brand_string'])
    try:
        for line in Path('/proc/cpuinfo').read_text().splitlines():
            key, separator, value = line.partition(':')
            if separator and key.strip() in {'model name', 'Hardware', 'Processor', 'Model'} and value.strip():
                return value.strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def counters(value):
    return {key: int(number) for key, number in (line.split() for line in value.splitlines())}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--image', default='personcut-nas:dev-concurrency')
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=2)
    parser.add_argument('--mode', choices=['smart', 'fine'], default='smart')
    args = parser.parse_args()
    if args.rounds < 2:
        parser.error('At least two balanced rounds are required')
    root = Path(__file__).resolve().parent.parent
    args.output.parent.mkdir(parents=True, exist_ok=True)
    image = json.loads(command(['docker', 'image', 'inspect', args.image]))[0]
    result = dict(measured_at=datetime.now(UTC).isoformat(), image=args.image, image_id=image['Id'],
                  architecture=image['Architecture'], host=platform.platform(),
                  cpu=cpu_name(),
                  method=dict(cpus=2, memory_gib=[2, 4], swap=0, rounds=args.rounds, batch_count=12,
                              mode=args.mode, targets=['person', 'vehicle', 'animal', 'baby_cry'],
                              video='public 12-second 1920x1080 H.264/AAC, static dog/car/bicycle and cry',
                              order='ascending in odd rounds, descending in even rounds; containers run sequentially',
                              cold_models=True, includes='scheduler, hash/probe, visual/audio detection, export/validation',
                              parent='small measurement supervisor included in cgroup memory'),
                  source_sha256={str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
                                 for path in sorted((root / 'personcut').rglob('*.py'))}, runs=[])
    token = uuid.uuid4().hex[:8]
    matrix = [(memory, cap) for memory in [2, 4] for cap in range(1, 5)]
    for round_index in range(args.rounds):
        for memory, cap in (matrix if round_index % 2 == 0 else list(reversed(matrix))):
            name = f'personcut-concurrency-{token}-{round_index}-{memory}g-{cap}'
            args_run = ['docker', 'run', '--name', name, '--network', 'none', '--cpus', '2',
                        '--memory', f'{memory}g', '--memory-swap', f'{memory}g', '--pids-limit', '128',
                        '--user', '10001:10001', '--read-only', '--tmpfs', '/tmp:size=64m,mode=1777',
                        '-e', 'PYTHONPATH=/opt/personcut', '--mount',
                        f'type=bind,source={root / "scripts"},target=/bench,readonly', '--mount',
                        f'type=bind,source={args.fixture.resolve()},target=/fixture.mp4,readonly',
                        args.image, 'python', '/bench/benchmark_concurrency.py', '--fixture', '/fixture.mp4',
                        '--concurrency', str(cap), '--mode', args.mode]
            try:
                measured = subprocess.run(args_run, capture_output=True, text=True, timeout=1020)
                inspection = json.loads(command(['docker', 'inspect', name]))[0]
                value = json.loads(measured.stdout) if measured.returncode == 0 else {}
                value.update(round=round_index + 1, memory_gib=memory, concurrency=cap,
                             docker_exit_code=measured.returncode, oom_killed=inspection['State']['OOMKilled'])
                if not value.get('tasks'):
                    value.setdefault('error', measured.stderr[-4000:] or 'Container exited without results')
                if 'cgroup' in value:
                    if value.get('source_sha256'):
                        assert value['source_sha256'] == result['source_sha256'], 'Image source differs from workspace'
                    limits = value['cgroup']
                    assert limits['cpu.max'] == '200000 100000', limits
                    assert int(limits['memory.max']) == memory * 1024**3, limits
                    assert limits['memory.swap.max'] == '0', limits
                    value['peak_memory_mib'] = int(limits['memory.peak']) / 1024**2
                    before = counters(value['cgroup_before']['memory.events'])
                    after = counters(limits['memory.events'])
                    value['oom_events'] = {key: after[key] - before.get(key, 0) for key in after}
                result['runs'].append(value)
                args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
                print(f'round {round_index + 1}: 2 CPU / {memory} GiB / concurrency {cap}: '
                      f'{value.get("completed", 0)}/12 completed, {value.get("elapsed_seconds", 0):.2f}s, '
                      f'{value.get("peak_memory_mib", 0):.1f} MiB peak', flush=True)
            finally:
                subprocess.run(['docker', 'rm', '-f', name], capture_output=True, text=True)
    result['summary'] = []
    completed_runs = [run for run in result['runs'] if run.get('completed') == 12]
    signatures = [json.dumps([{key: task[key] for key in ['input', 'segments', 'target_times', 'audio_events']}
                              for task in run['tasks']], sort_keys=True) for run in completed_runs]
    outputs = [sorted(item['sha256'] for item in run['outputs']) for run in completed_runs]
    result['analysis_consistent'] = bool(signatures) and len(set(signatures)) == 1
    result['outputs_consistent'] = bool(outputs) and all(value == outputs[0] for value in outputs)
    for memory, cap in matrix:
        runs = [run for run in result['runs'] if run['memory_gib'] == memory and run['concurrency'] == cap]
        passed = [run for run in runs if run.get('completed') == 12 and run.get('originals_unchanged')
                  and not run.get('oom_killed') and not run.get('oom_events', {}).get('oom_kill')]
        result['summary'].append(dict(memory_gib=memory, concurrency=cap, successful_rounds=len(passed),
                                      median_seconds=statistics.median(run['elapsed_seconds'] for run in passed)
                                      if passed else None,
                                      peak_memory_mib=max((run.get('peak_memory_mib', 0) for run in runs), default=0)))
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')


if __name__ == '__main__':
    main()
