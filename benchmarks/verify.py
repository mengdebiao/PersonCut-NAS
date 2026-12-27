#!/usr/bin/env python3
"""Independently verify saved reports, resource limits, inputs, and exported media."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def check_export(path):
    subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error',
                    '-threads', '1', '-i', str(path), '-map', '0:v:0',
                    '-frames:v', '1', '-threads', '1', '-f', 'null', '-'],
                   check=True, capture_output=True, timeout=30)
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    report = json.loads(args.report.read_text())
    expected_arch = {'aarch64': 'arm64', 'arm64': 'arm64', 'x86_64': 'amd64',
                     'amd64': 'amd64'}[report['engine']['architecture']]
    assert report['results'], 'No profiles ran'
    assert report['all_profiles_passed'], 'A profile did not finish'
    for sample in report['samples']:
        assert digest(ROOT / 'samples' / sample['name']) == sample['sha256'], 'Input changed'
    videos = []
    checks = []
    for entry in report['results']:
        model = entry['model']
        profile = entry['profile']
        cores, cap = (1, 512 * 1024**2) if profile == '1cpu-512m' else (2, 1024**3)
        assert entry['status'] == 'passed', (model, profile)
        limits = entry['enforced_limits']
        assert limits['NanoCpus'] == cores * 10**9
        assert limits['Memory'] == limits['MemorySwap'] == cap
        assert limits['ReadonlyRootfs']
        assert entry['image_architecture'] == expected_arch
        assert len(entry['runs']) == report['repeats']
        for run in entry['runs']:
            assert run['video_seconds'] == 240
            assert run['sample_fps'] == 1
            assert sum(s['frames'] for s in run['samples']) == 240
            assert run['after']['memory.max'] == cap
            quota, period = map(int, run['after']['cpu.max'].split())
            assert quota / period == cores
            assert run['after']['memory.swap.current'] == 0
            events = run['after']['memory.events']
            assert not events['oom'] and not events['oom_kill']
            assert run['wall_seconds'] > 0
            empty = [s for s in run['samples'] if s['sample'].startswith('02_')][0]
            assert empty['person_frames'] == 0 and not empty['exports'], 'Empty fixture false positive'
            assert sum(len(s['exports']) for s in run['samples']) > 0, 'Export path was not exercised'
        assert entry['summary']['analysis_identical_across_repeats']
        assert not entry['container_final_state']['OOMKilled']
        container = entry['docker_command'][entry['docker_command'].index('--name') + 1]
        inspected = subprocess.run(['docker', 'inspect', container], capture_output=True)
        assert inspected.returncode != 0, 'Benchmark container was not removed'
        folder = args.report.parent / (model + '-' + profile) / 'exports'
        actual_videos = list(folder.rglob('*.mp4'))
        expected_count = sum(sum(len(s['exports']) for s in r['samples']) for r in entry['runs'])
        assert len(actual_videos) == expected_count
        videos.extend(actual_videos)
        checks.append({'model': model, 'profile': profile, 'exports': len(actual_videos)})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        for future in concurrent.futures.as_completed([executor.submit(check_export, p) for p in videos]):
            future.result()
    validation = {'resource_limits_verified': True, 'inputs_unchanged': True,
                  'oom_events': 0, 'repeats_consistent': True,
                  'export_first_frames_decoded': len(videos), 'test_containers_removed': True,
                  'profiles': checks,
                  'scope': 'First-frame export validation; not a full-stream decode or real-world accuracy assessment'}
    path = args.report.parent / 'verification.json'
    path.write_text(json.dumps(validation, indent=2))
    print(json.dumps(validation, indent=2))


if __name__ == '__main__':
    main()
