#!/usr/bin/env python3
"""Prepare one public ESC-10 crying fixture for model tests, outside production images."""
import argparse
import hashlib
import subprocess
import tempfile
import urllib.request
from pathlib import Path

SOURCE = 'https://raw.githubusercontent.com/karolpiczak/ESC-50/master/audio/2-80482-A-20.wav'
SHA256 = '1bc0b84be46c90e74f19f4704f488cb17a4e34686fd76bc4454007f13bf64f33'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        wav = Path(temp) / 'cry.wav'
        urllib.request.urlretrieve(SOURCE, wav)
        if hashlib.sha256(wav.read_bytes()).hexdigest() != SHA256:
            raise RuntimeError('Public audio fixture checksum mismatch')
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=size=320x180:rate=10',
                        '-i', str(wav), '-t', '5', '-c:v', 'libx264', '-c:a', 'aac', '-y', str(args.output)], check=True)
    print('Prepared public ESC-10 crying fixture:', args.output)


if __name__ == '__main__':
    main()
