#!/usr/bin/env python3
"""Verify saved real-footage evidence without repeating inference."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import subprocess

from run import fingerprint
from verify import check_export


def verify_report(path):
    report = json.loads(path.read_text())
    assert report['results'] and report['all_profiles_passed'], path
    assert report['input_hashes_unchanged'], path
    assert report['clip_seconds'] is None, 'A pilot is not a full-footage result'
    source = Path(report['input_directory'])
    samples = {s['name']: s for s in report['samples']}
    assert samples and all(not s['synthetic'] for s in samples.values())
    for sample in samples.values():
        assert fingerprint(source / sample['name']) == sample['sha256'], sample['name']
    architecture = {'aarch64': 'arm64', 'arm64': 'arm64',
                    'x86_64': 'amd64', 'amd64': 'amd64'}[report['engine']['architecture']]
    videos, checks = [], []
    for entry in report['results']:
        model, profile = entry['model'], entry['profile']
        cores, cap = {'1cpu-512m': (1, 512 * 1024**2),
                      '2cpu-1g': (2, 1024**3)}[profile]
        assert entry['status'] == 'passed', (model, profile)
        limits = entry['enforced_limits']
        assert limits['NanoCpus'] == cores * 10**9
        assert limits['Memory'] == limits['MemorySwap'] == cap
        assert limits['ReadonlyRootfs'] and limits['PidsLimit'] == 128
        assert all(not m['RW'] for m in entry['input_mounts'])
        assert entry['image_architecture'] == architecture
        image = json.loads(subprocess.check_output(
            ['docker', 'image', 'inspect', entry['image_id']], text=True))[0]
        assert image['Id'] == entry['image_id'] and image['Size'] == entry['image_uncompressed_bytes']
        weight = Path(__file__).resolve().parent / 'models' / (model + '.onnx')
        assert fingerprint(weight) == entry['model_provenance']['sha256']
        assert len(entry['runs']) == report['repeats']
        folder = Path(entry.get('evidence_directory', path.parent / (model + '-' + profile)))
        expected = set()
        for index, run in enumerate(entry['runs'], 1):
            assert run == json.loads((folder / f'run{index}.json').read_text())
            assert math.isclose(run['video_seconds'], sum(s['duration_seconds'] for s in samples.values()))
            assert run['model'] == model and run['sample_fps'] == 1 and run['confidence'] == 0.3
            assert run['wall_seconds'] > 0 and run['after']['memory.max'] == cap
            quota, period = map(int, run['after']['cpu.max'].split())
            assert quota / period == cores
            assert run['after']['memory.swap.current'] == 0
            assert not run['after']['memory.events']['oom'] and not run['after']['memory.events']['oom_kill']
            assert {s['sample'] for s in run['samples']} == set(samples)
            for sample in run['samples']:
                duration = samples[sample['sample']]['duration_seconds']
                assert abs(sample['frames'] - duration) <= 1
                assert len(sample['frame_scores']) == len(sample['frame_counts']) == sample['frames']
                assert sample['person_frames'] == len(sample['person_times'])
                assert sample['person_times'] == [i for i, count in enumerate(sample['frame_counts']) if count]
                assert len(sample['segments']) == len(sample['exports'])
                for segment, export in zip(sample['segments'], sample['exports']):
                    assert 0 <= segment[0] < segment[1] <= duration
                    assert export['requested'] == segment and export['duration_seconds'] > 0
                if index in report['retained_export_repetitions']:
                    for export_index, export in enumerate(sample['exports']):
                        video = folder / 'exports' / run['run_id'] / (
                            Path(sample['sample']).stem + f'_benchmark{export_index:03d}.mp4')
                        assert video.stat().st_size == export['bytes'] > 0
                        probe = json.loads(subprocess.check_output(
                            ['ffprobe', '-v', 'error', '-show_entries',
                             'format=duration:stream=codec_type,codec_name,width,height',
                             '-of', 'json', str(video)], text=True, timeout=15))
                        assert math.isclose(float(probe['format']['duration']), export['duration_seconds'], abs_tol=0.001)
                        assert len(probe['streams']) == 1
                        stream = probe['streams'][0]
                        assert stream['codec_type'] == 'video' and stream['codec_name'] == 'hevc'
                        assert (stream['width'], stream['height']) == (3840, 2160)
                        expected.add(video)
        actual = set((folder / 'exports').rglob('*.mp4'))
        assert actual == expected, (model, profile, 'export inventory mismatch')
        assert not entry['container_final_state']['OOMKilled']
        container = entry['docker_command'][entry['docker_command'].index('--name') + 1]
        assert subprocess.run(['docker', 'inspect', container], capture_output=True).returncode != 0
        videos.extend(actual)
        checks.append({'model': model, 'profile': profile, 'exports': len(actual),
                       'memory_limit_events': entry['runs'][-1]['after']['memory.events']['max']})
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(check_export, videos))
    result = {'source_report': str(path.resolve()), 'resource_limits_verified': True,
              'inputs_and_models_unchanged': True, 'image_identities_verified': True,
              'all_five_videos_processed_per_run': len(samples) == 5,
              'oom_events': 0, 'test_containers_removed': True,
              'export_metadata_verified': len(videos), 'export_first_frames_decoded': len(videos),
              'profiles': checks,
              'scope': 'Full input coverage and export metadata/first-frame validation; not full export decoding or detection accuracy.'}
    (path.parent / 'verification.json').write_text(json.dumps(result, indent=2))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('reports', nargs='+', type=Path)
    args = parser.parse_args()
    for path in args.reports:
        print(json.dumps(verify_report(path), indent=2), flush=True)


if __name__ == '__main__':
    main()
