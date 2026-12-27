#!/usr/bin/env python3
"""Measure complete images as gzip Docker-save streams without storing large archives."""
import argparse
import json
from pathlib import Path
import subprocess
import zlib


def measure(image):
    process = subprocess.Popen(['docker', 'image', 'save', image],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    compressor = zlib.compressobj(level=6, wbits=31)
    uncompressed = compressed = 0
    while chunk := process.stdout.read(1024 * 1024):
        uncompressed += len(chunk)
        compressed += len(compressor.compress(chunk))
    compressed += len(compressor.flush())
    errors = process.stderr.read().decode(errors='replace')
    if process.wait() != 0:
        raise RuntimeError(errors)
    return {'docker_save_tar_bytes': uncompressed, 'docker_save_gzip_bytes': compressed,
            'method': 'docker image save | gzip level 6; stream discarded; not registry layer transfer size'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    data = json.loads(args.report.read_text())
    measured = {}
    for entry in data['results']:
        image = entry['image_id']
        if image not in measured:
            measured[image] = measure(image)
            print(entry['model'], json.dumps(measured[image]), flush=True)
        entry['image_archive_size'] = measured[image]
    args.report.write_text(json.dumps(data, indent=2))


if __name__ == '__main__':
    main()
