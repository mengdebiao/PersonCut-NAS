#!/usr/bin/env python3
"""Stage product runtime dependencies while preserving CPU code and bytecode."""
import argparse
import json
import shutil
import sysconfig
from pathlib import Path


def size(path):
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob('*') if p.is_file() and not p.is_symlink())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    source = Path(sysconfig.get_paths()['purelib'])
    removed = []
    base_skipped = 0

    def ignore(directory, names):
        nonlocal base_skipped
        parts = Path(directory).relative_to(source).parts
        skipped = []
        for name in names:
            path = Path(directory) / name
            # The final Python base already contains pip. Avoid duplicating it.
            if not parts and (name == 'pip' or name.startswith('pip-') and name.endswith('.dist-info')):
                base_skipped += size(path)
                skipped.append(name)
                continue
            unused = False
            if parts and parts[0] == 'numpy':
                unused = name == 'tests' or path.suffix in {'.pyi', '.h', '.a', '.pxd', '.pyx'}
            elif parts == ('onnxruntime',):
                unused = name in {'tools', 'quantization', 'transformers'}
            elif parts == ('ai_edge_litert',):
                unused = name in {'tools', 'aot', 'libLiteRtWebGpuAccelerator.so'}
            if unused:
                skipped.append(name)
                removed.append(dict(path=str(path.relative_to(source)), bytes=size(path)))
        return skipped

    shutil.copytree(source, args.output, ignore=ignore, symlinks=True)
    print(json.dumps(dict(removed_bytes=sum(x['bytes'] for x in removed),
                          base_pip_bytes_not_duplicated=base_skipped,
                          staged_bytes=size(args.output), removed=removed)))


if __name__ == '__main__':
    main()
