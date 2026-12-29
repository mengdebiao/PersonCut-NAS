#!/usr/bin/env python3
"""Measure the real scheduler and complete pipeline; a small parent survives worker OOM."""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def cgroup():
    root = Path('/sys/fs/cgroup')
    names = ['cpu.max', 'cpu.stat', 'memory.max', 'memory.swap.max', 'memory.peak',
             'memory.events', 'pids.max', 'pids.peak', 'pids.events']
    return {name: (root / name).read_text().strip() for name in names if (root / name).exists()}


def digest(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


async def batch(args):
    from personcut.app import create_app
    from personcut.config import Config

    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        recordings = root / 'camera'
        recordings.mkdir()
        app = create_app(Config(data=root / 'data', storage_root=root))
        store = app.state.store
        store.set_settings(store.settings() | {'task_concurrency': args.concurrency,
                                               'auto_scan': False, 'mode': args.mode})
        source = store.save_source(dict(name='public-benchmark', camera='test', path=str(recordings),
                                        output_path=str(root / 'out'), enabled=True, recursive=False,
                                        targets=['person', 'vehicle', 'animal', 'baby_cry']))
        original_digest = digest(args.fixture)
        for index in range(args.count):
            path = recordings / f'public-{index:02d}.mp4'
            shutil.copyfile(args.fixture, path)
            # Same clock across runs; metadata reader has nothing left to pre-probe.
            os.utime(path, ns=(1700000000000000000, 1700000000000000000))
            stat = path.stat()
            file = store.observe_file(source['id'], path.name, str(path), stat.st_size, stat.st_mtime_ns, 0)
            store.update_media(file['id'], 12, 'estimated', original_digest, file_signature=file['signature'])
            store.enqueue(file['id'])
        maximum_running = 0
        started = time.perf_counter()
        async with app.router.lifespan_context(app):
            while True:
                tasks = store.list_tasks(limit=args.count)['items']
                maximum_running = max(maximum_running, sum(task['status'] == 'running' for task in tasks))
                if all(task['status'] in ('completed', 'failed', 'cancelled') for task in tasks):
                    break
                if time.perf_counter() - started > args.timeout:
                    raise TimeoutError('Batch did not finish within the measurement deadline')
                await asyncio.sleep(.05)
            elapsed = time.perf_counter() - started
            results = []
            for task in sorted(tasks, key=lambda t: t['relative_path']):
                analysis = task['analysis'] or {}
                results.append(dict(input=task['relative_path'], status=task['status'], attempts=task['attempts'],
                                    error=task['error'], processing_seconds=task['processing_seconds'],
                                    queue_seconds=task['started_at'] - task['created_at'] if task['started_at'] else None,
                                    segments=analysis.get('segments'), target_times=analysis.get('target_times'),
                                    audio_events=analysis.get('audio', {}).get('events'),
                                    visual_seconds=analysis.get('visual_seconds'),
                                    export_seconds=analysis.get('export_seconds')))
            outputs = [dict(sha256=digest(path), bytes=path.stat().st_size)
                       for path in sorted((root / 'out').rglob('*.mp4'))]
            originals_unchanged = all(digest(path) == original_digest for path in recordings.iterdir())
        completed = sum(task['status'] == 'completed' for task in tasks)
        code = Path('/opt/personcut/personcut')
        source_sha256 = {str(path.relative_to(code.parent)): digest(path) for path in sorted(code.rglob('*.py'))}
        return dict(concurrency=args.concurrency, mode=args.mode, count=args.count,
                    source_sha256=source_sha256,
                    fixture_sha256=original_digest, video_seconds=12, elapsed_seconds=elapsed,
                    videos_per_minute=completed / elapsed * 60, maximum_running=maximum_running,
                    completed=completed, originals_unchanged=originals_unchanged, outputs=outputs, tasks=results,
                    threads_stopped=all(not thread.is_alive() for thread in app.state.runtime.threads))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--concurrency', type=int, choices=range(1, 5), required=True)
    parser.add_argument('--count', type=int, default=12)
    parser.add_argument('--mode', choices=['smart', 'fine'], default='smart')
    parser.add_argument('--timeout', type=int, default=900)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.count < 4 or args.count % 12:
        parser.error('Use a positive multiple of 12 for balanced concurrency 1–4 batches')
    if args.worker:
        logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
        print(json.dumps(asyncio.run(batch(args))))
        return
    before = cgroup()
    child = subprocess.run([sys.executable, __file__, *sys.argv[1:], '--worker'],
                           capture_output=True, text=True, timeout=args.timeout + 60)
    after = cgroup()
    try:
        result = json.loads(child.stdout) if child.returncode == 0 else {}
    except json.JSONDecodeError:
        result = {}
    result.update(worker_exit_code=child.returncode, cgroup_before=before, cgroup=after)
    if child.returncode or not result.get('tasks'):
        result['error'] = child.stderr[-4000:] or 'Worker exited without a result (check OOM counters)'
    print(json.dumps(result))


if __name__ == '__main__':
    main()
