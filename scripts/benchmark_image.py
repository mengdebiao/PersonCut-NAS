#!/usr/bin/env python3
"""Compare cold startup and real complete tasks using identical image limits."""
import argparse
import hashlib
import importlib.util
import json
import os
import resource
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

CASES = {
    'smart-default': ('targets-12.mp4', 'smart', ['person']),
    'smart-targets': ('targets-12.mp4', 'smart', ['person', 'vehicle', 'animal']),
    'fine-targets': ('targets-12.mp4', 'fine', ['person', 'vehicle', 'animal']),
    'smart-cry': ('cry-12.mp4', 'smart', ['person', 'baby_cry']),
}


def digest(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def loaded_binary_digest(path):
    """Hash ELF loadable contents, excluding non-runtime debug sections."""
    with path.open('rb') as handle:
        header = handle.read(64)
        if header[:5] != b'\x7fELF\x02':
            return digest(path)
        endian = '<' if header[5] == 1 else '>'
        fields = struct.unpack(endian + '16sHHIQQQIHHHHHH', header)
        offset, size, count = fields[5], fields[9], fields[10]
        handle.seek(offset)
        raw = handle.read(size * count)
        result = hashlib.sha256()
        for i in range(count):
            item = struct.unpack(endian + 'IIQQQQQQ', raw[i * size:i * size + 56])
            if item[0] == 1:
                result.update(struct.pack('<IQQ', item[1], item[3], item[6]))
                handle.seek(item[2])
                data = bytearray(handle.read(item[5]))
                if item[2] == 0:
                    # strip changes section-table metadata in the ELF header.
                    data[40:48] = b'\0' * 8
                    data[58:64] = b'\0' * 6
                result.update(data)
        return result.hexdigest()


def runtime_fingerprint():
    from importlib.metadata import version

    modules = {}
    for name, module in list(sys.modules.items()):
        filename = getattr(module, '__file__', None)
        if filename and name != 'personcut' and name.startswith(('personcut.', 'numpy', 'onnxruntime', 'ai_edge_litert')):
            path = Path(filename)
            if path.is_file():
                modules[str(path)] = digest(path)
    libraries = {line.split()[-1] for line in Path('/proc/self/maps').read_text().splitlines()
                 if '/' in line and '.so' in line}
    return dict(modules=modules, bytecode=bytecode_fingerprint(modules),
                libraries={name: loaded_binary_digest(Path(name)) for name in sorted(libraries)},
                models={p.name: digest(p) for p in Path('/opt/personcut/models').glob('*') if p.is_file()},
                media={name: digest(Path('/usr/local/bin') / name) for name in ['ffmpeg', 'ffprobe']},
                versions={name: version(name) for name in ['numpy', 'onnxruntime', 'ai-edge-litert', 'fastapi']})


def bytecode_fingerprint(modules):
    result = {}
    for filename in modules:
        source = Path(filename)
        if source.suffix != '.py':
            continue
        cache = Path(importlib.util.cache_from_source(filename))
        if cache.is_file():
            raw = cache.read_bytes()
            flags = int.from_bytes(raw[4:8], 'little')
            expected = (importlib.util.source_hash(source.read_bytes()) if flags & 1 else
                        struct.pack('<II', int(source.stat().st_mtime), source.stat().st_size))
            result[str(cache)] = dict(body_sha256=hashlib.sha256(raw[16:]).hexdigest(),
                                      valid=raw[:4] == importlib.util.MAGIC_NUMBER and raw[8:16] == expected)
    return result


def task_case(path, mode, targets, repeats):
    from personcut.config import Config
    from personcut.store import Store
    from personcut.worker import Runtime

    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        root = Path(temp)
        store = Store(root / 'data/state.db')
        store.set_settings({'mode': mode})
        runtime = Runtime(Config(data=root / 'data', storage_root=path.parent), store)
        body = dict(name='benchmark', camera='test', path=str(path.parent), recursive=False,
                    enabled=True, targets=targets, output_path=str(root / 'out0'))
        source = store.save_source(body)
        stat = path.stat()
        file = store.observe_file(source['id'], path.name, path, stat.st_size, stat.st_mtime_ns, 0)
        runs = []
        for i in range(repeats):
            output = root / f'out{i}'
            store.save_source(body | {'output_path': str(output)}, source['id'])
            store.enqueue(file['id'], force=True)
            task = store.claim_task()
            started = time.perf_counter()
            runtime.process(task)
            elapsed = time.perf_counter() - started
            result = store.get_task(task['id'])
            if result['status'] != 'completed':
                raise RuntimeError(result['error'])
            analysis = result['analysis']
            runs.append(dict(seconds=elapsed, visual_seconds=analysis['visual_seconds'],
                             export_seconds=analysis['export_seconds'],
                             segments=analysis['segments'], target_times=analysis['target_times'],
                             audio_events=analysis.get('audio', {}).get('events', []),
                             outputs=[digest(p) for p in sorted(output.rglob('*.mp4'))]))
        return dict(runs=runs, warm_median_seconds=statistics.median(x['seconds'] for x in runs[1:]),
                    peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                    fingerprint=runtime_fingerprint())


def startup(fixtures, repeats):
    runs = []
    for _ in range(repeats):
        with tempfile.TemporaryDirectory(dir=fixtures) as temp:
            env = dict(os.environ, DATA_DIR=temp, STORAGE_ROOT=str(fixtures), PERSONCUT_PASSWORD='benchmark-only')
            with tempfile.TemporaryFile() as log:
                started = time.perf_counter()
                process = subprocess.Popen([sys.executable, '-m', 'personcut'], env=env, stdout=log, stderr=log)
                try:
                    while True:
                        if process.poll() is not None or time.perf_counter() - started > 30:
                            log.seek(0)
                            raise RuntimeError(log.read().decode(errors='replace')[-2000:])
                        try:
                            with urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=.2):
                                runs.append(time.perf_counter() - started)
                                break
                        except urllib.error.URLError:
                            time.sleep(.02)
                finally:
                    process.terminate()
                    process.wait(timeout=25)
    return dict(runs=runs, median_seconds=statistics.median(runs))


def cgroup_limits():
    cgroup = Path('/sys/fs/cgroup')
    return {name: (cgroup / name).read_text().strip()
            for name in ['cpu.max', 'memory.max', 'memory.swap.max', 'memory.peak']}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixtures', type=Path, required=True)
    parser.add_argument('--repeats', type=int, default=4)
    parser.add_argument('--case', choices=list(CASES))
    parser.add_argument('--startup-only', action='store_true')
    args = parser.parse_args()
    if args.repeats < 2:
        parser.error('At least two repeats are required')
    if args.startup_only:
        print(json.dumps(dict(startup=startup(args.fixtures, args.repeats), cgroup=cgroup_limits())))
        return
    if args.case:
        name, mode, targets = CASES[args.case]
        print(json.dumps(task_case(args.fixtures / name, mode, targets, args.repeats)))
        return
    result = dict(startup=startup(args.fixtures, args.repeats), cases={})
    for name in CASES:
        child = subprocess.run([sys.executable, __file__, '--fixtures', str(args.fixtures), '--repeats',
                                str(args.repeats), '--case', name], capture_output=True, text=True)
        if child.returncode:
            raise RuntimeError(child.stderr)
        result['cases'][name] = json.loads(child.stdout)
    result['cgroup'] = cgroup_limits()
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
