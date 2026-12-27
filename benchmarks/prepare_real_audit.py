#!/usr/bin/env python3
"""Produce local contact sheets for a fixed, model-independent real-footage audit."""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'vendor' / 'host-python'))
from PIL import Image, ImageDraw


def main():
    root = ROOT / 'audit-real'
    root.mkdir(exist_ok=True)
    manifest = json.loads((ROOT / 'real-manifest.json').read_text())
    jobs = []
    for index, sample in enumerate(manifest):
        for t in range(0, int(sample['duration_seconds']), 30):
            jobs.append({'id': len(jobs), 'file_index': index + 1,
                         'sample': sample['name'], 'time': t,
                         'frame_path': str(root / f'{index}-{t:04d}.jpg')})

    def extract(job):
        source = Path(manifest[job['file_index'] - 1]['source_path'])
        cmd = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin',
               '-hwaccel', 'videotoolbox', '-ss', str(job['time']), '-i', str(source),
               '-frames:v', '1', '-vf', 'scale=960:540', '-q:v', '3', '-y', job['frame_path']]
        run = subprocess.run(cmd, capture_output=True, timeout=60)
        if run.returncode:
            raise RuntimeError(run.stderr.decode(errors='replace')[-2000:])
        return job

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        for count, job in enumerate(pool.map(extract, jobs), 1):
            if count % 20 == 0:
                print(f'AUDIT FRAMES {count}/{len(jobs)}', flush=True)
    (root / 'frames.json').write_text(json.dumps(jobs, indent=2))
    for page in range((len(jobs) + 11) // 12):
        sheet = Image.new('RGB', (2880, 2280), 'white')
        draw = ImageDraw.Draw(sheet)
        for index, job in enumerate(jobs[page * 12:(page + 1) * 12]):
            x, y = index % 3 * 960, index // 3 * 570
            sheet.paste(Image.open(job['frame_path']), (x, y + 30))
            draw.text((x + 8, y + 8), f"#{job['id']} | file {job['file_index']} | {job['time']} sec", fill='black')
        sheet.save(root / f'sheet-{page + 1:02d}.jpg', quality=90)
    print('AUDIT READY ' + str(len(jobs)), flush=True)


if __name__ == '__main__':
    main()
