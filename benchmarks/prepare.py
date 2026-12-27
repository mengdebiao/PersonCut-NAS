#!/usr/bin/env python3
"""Download official model assets and generate isolated synthetic test media."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
MODEL_ROOT = ROOT / 'models'
SAMPLE_ROOT = ROOT / 'samples'
RESEARCH_ROOT = ROOT / 'research'
VENDOR_ROOT = ROOT / 'vendor'
FIXTURES = ROOT.parent.parent / 'personcut' / 'fixtures' / 'generated'
MODELS = {
    'yolox-nano': ('yolox_nano.onnx', 3659407),
    'yolox-tiny': ('yolox_tiny.onnx', 20219662),
}


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def download_model(item):
    name, (filename, expected_size) = item
    target = MODEL_ROOT / f'{name}.onnx'
    url = 'https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/' + filename
    if not target.exists():
        temporary = target.with_suffix('.download')
        with urllib.request.urlopen(url, timeout=120) as response, temporary.open('wb') as f:
            while chunk := response.read(1024 * 1024):
                f.write(chunk)
        if temporary.stat().st_size != expected_size:
            raise ValueError(f'Unexpected size for {name}')
        temporary.replace(target)
    if target.stat().st_size != expected_size:
        raise ValueError(f'Unexpected size for {name}')
    result = {'name': name, 'source': url, 'bytes': target.stat().st_size,
              'sha256': sha256(target), 'family': 'yolox', 'license': 'Apache-2.0'}
    (MODEL_ROOT / f'{name}.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)


def generate_samples():
    person = FIXTURES / 'person-appears.mp4'
    empty = FIXTURES / 'empty-room.mp4'
    if not person.is_file() or not empty.is_file():
        raise FileNotFoundError('Generate the existing public/synthetic fixtures first')
    source_hashes = {str(p): sha256(p) for p in (person, empty)}
    jobs = [
        (person, '00_20261028114216_20261028114416.mp4', 120, 'h264'),
        (person, '01_20261028235930_20261029000030.mp4', 60, 'hevc'),
        (empty, '02_20261028120000_20261028120100.mp4', 60, 'h264'),
    ]
    manifest = []
    for source, filename, duration, codec in jobs:
        target = SAMPLE_ROOT / filename
        if not target.exists():
            cmd = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin',
                   '-stream_loop', '-1', '-i', str(source), '-t', str(duration),
                   '-map', '0:v:0', '-an', '-vf', 'scale=1920:1080,fps=25',
                   '-filter_threads', '1', '-threads', '2']
            if codec == 'h264':
                cmd += ['-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '28', '-g', '50']
            else:
                cmd += ['-c:v', 'libx265', '-preset', 'ultrafast', '-crf', '30',
                        '-x265-params', 'pools=2:frame-threads=1:log-level=error:keyint=50']
            cmd += ['-movflags', '+faststart', '-y', str(target)]
            subprocess.run(cmd, check=True, timeout=300)
        probe = json.loads(subprocess.check_output([
            'ffprobe', '-v', 'error', '-show_entries',
            'format=duration:stream=codec_name,width,height,avg_frame_rate', '-of', 'json', str(target)]))
        actual_duration = float(probe['format']['duration'])
        if abs(actual_duration - duration) > 0.1:
            raise ValueError(f'Unexpected duration for {filename}: {actual_duration}')
        manifest.append({'name': filename, 'sha256': sha256(target), 'bytes': target.stat().st_size,
                         'duration_seconds': actual_duration, 'streams': probe['streams'],
                         'synthetic': True, 'source_fixture': source.name})
        print('sample ready: ' + filename, flush=True)
    if source_hashes != {str(p): sha256(p) for p in (person, empty)}:
        raise AssertionError('Original synthetic fixtures changed')
    (SAMPLE_ROOT / 'manifest.json').write_text(json.dumps(manifest, indent=2))


def research():
    urls = {
        'docker-resource-constraints.md': 'https://raw.githubusercontent.com/docker/docs/main/content/manuals/engine/containers/resource_constraints.md',
        'docker-multi-platform.md': 'https://raw.githubusercontent.com/docker/docs/main/content/manuals/build/building/multi-platform.md',
        'yolox-readme.md': 'https://raw.githubusercontent.com/Megvii-BaseDetection/YOLOX/main/README.md',
        'yolox-license.txt': 'https://raw.githubusercontent.com/Megvii-BaseDetection/YOLOX/main/LICENSE',
        'yolox-onnx-inference.py': 'https://raw.githubusercontent.com/Megvii-BaseDetection/YOLOX/main/demo/ONNXRuntime/onnx_inference.py',
        'yolox-data-augment.py': 'https://raw.githubusercontent.com/Megvii-BaseDetection/YOLOX/main/yolox/data/data_augment.py',
        'yolox-demo-utils.py': 'https://raw.githubusercontent.com/Megvii-BaseDetection/YOLOX/main/yolox/utils/demo_utils.py',
    }
    for name, url in urls.items():
        target = RESEARCH_ROOT / name
        if not target.exists():
            for attempt in range(3):
                try:
                    req = urllib.request.Request(url, headers={'User-Agent': 'PersonCut-NAS-benchmark'})
                    with urllib.request.urlopen(req, timeout=20) as r:
                        target.write_bytes(r.read())
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(0.5)
    (RESEARCH_ROOT / 'sources.json').write_text(json.dumps(urls, indent=2))


def prepare_ffmpeg():
    engine_arch = subprocess.check_output(['docker', 'info', '--format', '{{.Architecture}}'],
                                          text=True, timeout=20).strip()
    arch = {'aarch64': 'arm64', 'arm64': 'arm64', 'x86_64': 'amd64', 'amd64': 'amd64'}.get(engine_arch)
    if not arch:
        raise ValueError(f'Unsupported Docker architecture: {engine_arch}')
    url = f'https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-{arch}-static.tar.xz'
    archive = VENDOR_ROOT / f'ffmpeg-release-{arch}-static.tar.xz'
    if not archive.exists():
        temporary = archive.with_suffix('.download')
        with urllib.request.urlopen(url, timeout=120) as r, temporary.open('wb') as out:
            shutil.copyfileobj(r, out)
        temporary.replace(archive)
    files = {}
    with tarfile.open(archive, 'r:xz') as tar:
        for name in ('ffmpeg', 'ffprobe', 'GPLv3.txt', 'readme.txt'):
            matches = [m for m in tar.getmembers() if m.isfile() and Path(m.name).name == name]
            if len(matches) != 1:
                raise ValueError(f'Expected one {name} in the distribution')
            target = VENDOR_ROOT / name
            with tar.extractfile(matches[0]) as source, target.open('wb') as out:
                shutil.copyfileobj(source, out)
            if name in ('ffmpeg', 'ffprobe'):
                target.chmod(0o755)
            files[name] = {'bytes': target.stat().st_size, 'sha256': sha256(target)}
    info = {'source': url, 'architecture': 'linux/' + arch,
            'archive_sha256': sha256(archive), 'files': files}
    (VENDOR_ROOT / 'provenance.json').write_text(json.dumps(info, indent=2))
    print(f'Linux {arch} static FFmpeg prepared', flush=True)


def main():
    global FIXTURES
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixtures', type=Path, default=FIXTURES)
    args = parser.parse_args()
    FIXTURES = args.fixtures.resolve()
    for path in (MODEL_ROOT, SAMPLE_ROOT, RESEARCH_ROOT, VENDOR_ROOT):
        path.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        tasks = [executor.submit(download_model, item) for item in MODELS.items()]
        tasks += [executor.submit(generate_samples), executor.submit(research),
                  executor.submit(prepare_ffmpeg)]
        for task in concurrent.futures.as_completed(tasks):
            task.result()


if __name__ == '__main__':
    main()
