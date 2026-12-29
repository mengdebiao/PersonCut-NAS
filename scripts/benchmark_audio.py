#!/usr/bin/env python3
"""Measure real complete tasks in an isolated 2 CPU / 2 GiB container."""
import argparse
import json
import resource
import subprocess
import tempfile
import time
from pathlib import Path


def child(path, enabled, repeats):
    from personcut.config import Config
    from personcut.store import Store
    from personcut.worker import Runtime

    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        root = Path(tmp)
        store = Store(root / 'data/state.db')
        runtime = Runtime(Config(data=root / 'data', storage_root=path.parent), store)
        targets = ['person', 'baby_cry'] if enabled else ['person']
        body = dict(name='benchmark', camera='test', path=str(path.parent), enabled=True, recursive=False,
                    output_path=str(root / 'out0'), targets=targets)
        source = store.save_source(body)
        stat = path.stat()
        file = store.observe_file(source['id'], path.name, path, stat.st_size, stat.st_mtime_ns, 0)
        runs = []
        for i in range(repeats):
            store.save_source(body | {'output_path': str(root / ('out' + str(i)))}, source['id'])
            store.enqueue(file['id'], force=True)
            started = time.perf_counter()
            task = store.claim_task()
            runtime.process(task)
            total = time.perf_counter() - started
            result = store.get_task(task['id'])
            if result['status'] != 'completed':
                raise RuntimeError(result['error'])
            analysis = result['analysis']
            runs.append(dict(total_seconds=round(total, 4), visual_seconds=analysis['visual_seconds'],
                             audio_seconds=analysis.get('audio', {}).get('seconds', 0),
                             export_seconds=analysis['export_seconds'], clips=len(analysis['segments']),
                             audio_status=analysis.get('audio', {}).get('status', 'disabled'),
                             audio_events=analysis.get('audio', {}).get('events', [])))
        # Linux ru_maxrss is KiB; separate process per fixture/mode makes peaks comparable.
        return dict(enabled=enabled, runs=runs, peak_rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixtures', type=Path)
    parser.add_argument('--repeats', type=int, default=2)
    parser.add_argument('--child', type=Path)
    parser.add_argument('--enabled', action='store_true')
    args = parser.parse_args()
    if args.child:
        print(json.dumps(child(args.child, args.enabled, args.repeats)))
        return
    rows = []
    for name in ('silent-60.mp4', 'cry-60.mp4'):
        path = args.fixtures / name
        row = dict(fixture=name, duration_seconds=60, resolution='1920x1080', modes=[])
        for enabled in (False, True):
            command = ['python', __file__, '--child', str(path), '--repeats', str(args.repeats)]
            if enabled:
                command.append('--enabled')
            output = subprocess.run(command, capture_output=True, text=True)
            if output.returncode:
                raise RuntimeError(output.stderr)
            row['modes'].append(json.loads(output.stdout))
        rows.append(row)
    cgroup = Path('/sys/fs/cgroup')
    measured = {name: (cgroup / name).read_text().strip() for name in ('cpu.max', 'memory.max', 'memory.swap.max', 'memory.peak')}
    print(json.dumps(dict(cgroup=measured, hardware='Docker Desktop on Apple Silicon; not a NAS hardware guarantee',
                          cpu_limit=2, memory_limit_mib=2048, swap_enabled=False, fixtures=rows), indent=2))


if __name__ == '__main__':
    main()
