#!/usr/bin/env python3
"""Run sequential, balanced before/after benchmarks without changing image limits."""
import argparse
import json
import statistics
import subprocess
from pathlib import Path

from benchmark_image import CASES


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--before-image', required=True)
    parser.add_argument('--after-image', required=True)
    parser.add_argument('--fixtures', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--startup-repeats', type=int, default=10)
    parser.add_argument('--only-startup', action='store_true')
    args = parser.parse_args()
    if args.repeats < 3:
        parser.error('At least three repeats are required')
    if args.startup_repeats < 3:
        parser.error('At least three startup repeats are required')
    scripts = Path(__file__).resolve().parent
    args.output.mkdir(parents=True, exist_ok=True)
    results = {role: dict(startup=dict(runs=[]), cases={}) for role in ['before', 'after']}
    images = dict(before=args.before_image, after=args.after_image)
    for case in ['startup', *([] if args.only_startup else CASES)]:
        for round_index, order in enumerate([['before', 'after'], ['after', 'before']]):
            for role in order:
                flags = ['--startup-only'] if case == 'startup' else ['--case', case]
                repeats = args.startup_repeats if case == 'startup' else args.repeats
                command = ['docker', 'run', '--rm', '--network', 'none', '--cpus', '2',
                           '--memory', '2g', '--memory-swap', '2g', '--user', '10001:10001',
                           '--read-only', '--tmpfs', '/tmp:size=128m,mode=1777',
                           '-e', 'PYTHONPATH=/opt/personcut',
                           '--mount', f'type=bind,source={scripts},target=/bench,readonly',
                           '--mount', f'type=bind,source={args.fixtures.resolve()},target=/fixtures',
                           images[role], 'python', '/bench/benchmark_image.py', '--fixtures', '/fixtures',
                           '--repeats', str(repeats), *flags]
                measured = subprocess.run(command, capture_output=True, text=True)
                if measured.returncode:
                    raise RuntimeError(f'{role} {case} failed:\n{measured.stderr[-5000:]}')
                value = json.loads(measured.stdout)
                (args.output / f'{role}-{case}-{round_index}.json').write_text(measured.stdout)
                result = results[role]
                if case == 'startup':
                    if 'cgroup' in result:
                        for name in ['cpu.max', 'memory.max', 'memory.swap.max']:
                            if result['cgroup'][name] != value['cgroup'][name]:
                                raise RuntimeError(f'Container limit changed between rounds: {name}')
                    result['cgroup'] = value['cgroup']
                    result['startup']['runs'].extend(value['startup']['runs'])
                    seconds = value['startup']['median_seconds']
                else:
                    merged = result['cases'].setdefault(case, dict(runs=[], warm_runs=[], peak_rss_mib=0,
                                                                   fingerprint=value['fingerprint']))
                    if merged['fingerprint'] != value['fingerprint']:
                        raise RuntimeError(f'Runtime changed between rounds: {role} {case}')
                    merged['runs'].extend(value['runs'])
                    merged['warm_runs'].extend(value['runs'][1:])
                    merged['peak_rss_mib'] = max(merged['peak_rss_mib'], value['peak_rss_mib'])
                    seconds = value['warm_median_seconds']
                print(f'{case} round={round_index + 1} {role}: {seconds:.3f}s', flush=True)
    for role, result in results.items():
        result['startup']['median_seconds'] = statistics.median(result['startup']['runs'])
        for case in result['cases'].values():
            case['warm_median_seconds'] = statistics.median(run['seconds'] for run in case['warm_runs'])
        result['method'] = dict(order='before, after, after, before for each case', rounds=2,
                                repeats_per_round=args.repeats, startup_repeats_per_round=args.startup_repeats,
                                exclude_first_task_per_round=True)
        (args.output / f'personcut-{role}.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
