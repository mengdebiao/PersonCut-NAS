#!/usr/bin/env python3
"""Require identical runtime/output fingerprints and bounded measured variance."""
import argparse
import json
import subprocess
from pathlib import Path


def compare(before, after, maximum):
    failures = []
    for name in ['cpu.max', 'memory.max', 'memory.swap.max']:
        if before['cgroup'][name] != after['cgroup'][name]:
            failures.append(f'Container limit changed: {name}')
    rows = []
    for name, old in before['cases'].items():
        new = after['cases'][name]
        if old['fingerprint'] != new['fingerprint']:
            changed = [key for key in old['fingerprint'] if old['fingerprint'][key] != new['fingerprint'][key]]
            failures.append(f'Runtime fingerprint changed: {name}: {changed}')
        for i, (original, candidate) in enumerate(zip(old['runs'], new['runs'], strict=True)):
            for key in ['segments', 'target_times', 'audio_events', 'outputs']:
                if original[key] != candidate[key]:
                    failures.append(f'Processing result changed: {name}, run {i}, {key}')
        old_seconds, new_seconds = old['warm_median_seconds'], new['warm_median_seconds']
        change = new_seconds / old_seconds - 1
        if change > maximum:
            failures.append(f'Warm task slowdown: {name}: {change:.1%}')
        if new['peak_rss_mib'] > max(old['peak_rss_mib'] * (1 + maximum), old['peak_rss_mib'] + 8):
            failures.append(f'Process memory increased: {name}')
        rows.append(dict(case=name, before_seconds=old_seconds, after_seconds=new_seconds,
                         change_percent=change * 100, before_rss_mib=old['peak_rss_mib'],
                         after_rss_mib=new['peak_rss_mib'], output_and_runtime_identical=old['fingerprint'] == new['fingerprint']))
    old_start, new_start = before['startup']['median_seconds'], after['startup']['median_seconds']
    if new_start > max(old_start * (1 + maximum), old_start + .05):
        failures.append('Cold application startup slowed down')
    return dict(startup=dict(before_seconds=old_start, after_seconds=new_start),
                maximum_measured_slowdown=maximum, cases=rows, failures=failures, passed=not failures)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    parser.add_argument('--max-slowdown', type=float, default=.10)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--before-image')
    parser.add_argument('--after-image')
    args = parser.parse_args()
    if bool(args.before_image) != bool(args.after_image):
        parser.error('Provide both image names to compare sizes')
    result = compare(json.loads(args.before.read_text()), json.loads(args.after.read_text()), args.max_slowdown)
    if args.before_image:
        sizes = [int(subprocess.check_output(['docker', 'image', 'inspect', image, '--format', '{{.Size}}'], text=True))
                 for image in [args.before_image, args.after_image]]
        result['image_size'] = dict(before_bytes=sizes[0], after_bytes=sizes[1],
                                    saved_bytes=sizes[0] - sizes[1], saved_percent=(1 - sizes[1] / sizes[0]) * 100)
        if sizes[1] >= sizes[0]:
            result['failures'].append('The candidate image did not get smaller')
            result['passed'] = False
    body = json.dumps(result, indent=2)
    if args.output:
        args.output.write_text(body + '\n')
    print(body)
    if not result['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
