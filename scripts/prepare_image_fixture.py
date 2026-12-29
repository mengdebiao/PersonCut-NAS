#!/usr/bin/env python3
"""Create small public, face-free fixtures for image performance comparison."""
import argparse
import hashlib
import subprocess
import urllib.request
from pathlib import Path

from prepare_audio_fixture import SHA256 as CRY_SHA256
from prepare_audio_fixture import SOURCE as CRY_SOURCE

DOG_SOURCE = 'https://raw.githubusercontent.com/pjreddie/darknet/master/data/dog.jpg'
DOG_SHA256 = '5a9522051c3cec2bbd2f6323fccba32e8fbf3ddcc2b3e2fd46b04c720bc6f866'


def download(url, path, expected):
    urllib.request.urlretrieve(url, path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise RuntimeError(f'Public fixture checksum mismatch: {path.name}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    dog, cry = args.output / 'dog.jpg', args.output / 'cry.wav'
    download(DOG_SOURCE, dog, DOG_SHA256)
    download(CRY_SOURCE, cry, CRY_SHA256)
    for name, audio in [('targets-12.mp4', ['-f', 'lavfi', '-i', 'anullsrc=r=16000:cl=mono']),
                        ('cry-12.mp4', ['-i', str(cry), '-af', 'apad'])]:
        subprocess.run(['ffmpeg', '-v', 'error', '-threads', '1', '-loop', '1', '-i', str(dog),
                        *audio, '-t', '12', '-vf',
                        'scale=1440:1080,pad=1920:1080:(ow-iw)/2:(oh-ih)/2',
                        '-r', '15', '-pix_fmt', 'yuv420p', '-c:v', 'libx264', '-threads', '2',
                        '-c:a', 'aac', '-y', str(args.output / name)], check=True)
    print('Prepared public 12-second 1080p fixtures:', args.output)


if __name__ == '__main__':
    main()
