#!/usr/bin/env python3
"""Independently validate real cascade evidence, media, and baseline comparisons."""
import argparse
import csv
import json
import math
from pathlib import Path
import subprocess

from run import ROOT, fingerprint
from verify import check_export


def validate_predictions(sample, duration):
    frames = sample['frames']
    assert abs(frames - duration) <= 1
    review_model = sample['cascade'].get('review_model', 'yolox-s')
    assert review_model in ('yolox-s', 'yolox-m')
    low, high = sample['tiny'], sample[review_model.rsplit('-', 1)[1] + '_review']
    radius = sample['cascade']['radius_seconds']
    assert radius == 5 and sample['decode_passes'] == 1
    assert sample['cascade']['fusion'] == 'presence union'
    assert sample['cascade']['max_buffered_frames'] <= radius + 1
    assert sample['cascade']['buffer_frame_bytes'] == 640 * 640 * 3
    for group in (sample, low, high):
        assert len(group['frame_counts']) == len(group['frame_scores']) == frames
        assert all(isinstance(n, int) and n >= 0 for n in group['frame_counts'])
    hits = {i for i, count in enumerate(low['frame_counts']) if count}
    # Distance oracle deliberately does not import or reuse ReviewQueue.
    candidates = {i for i in range(frames) if any(abs(i - hit) <= radius for hit in hits)}
    assert high['reviewed_indices'] == sorted(candidates), 'S candidate membership differs'
    assert high['reviewed_frames'] == len(candidates)
    assert low['person_times'] == sorted(hits) and low['person_frames'] == len(hits)
    for i in range(frames):
        low_score, high_score = low['frame_scores'][i], high['frame_scores'][i]
        assert math.isfinite(low_score)
        assert bool(low['frame_counts'][i]) == (low_score >= .3)
        if i in candidates:
            assert high_score is not None and math.isfinite(high_score)
            assert bool(high['frame_counts'][i]) == (high_score >= .3)
        else:
            assert high_score is None and high['frame_counts'][i] == 0
        assert sample['frame_counts'][i] == max(low['frame_counts'][i], high['frame_counts'][i])
        assert math.isclose(sample['frame_scores'][i], max(low_score, high_score or 0), abs_tol=1e-8)
    final_hits = {i for i, count in enumerate(sample['frame_counts']) if count}
    assert sample['person_times'] == sorted(final_hits) and sample['person_frames'] == len(final_hits)
    intervals = [(max(0, t - 1), min(duration, t + 2)) for t in sorted(final_hits)]
    # Reconstruct components of padded intervals independently of service code.
    expected_segments = []
    for begin, end in intervals:
        if not expected_segments or begin - expected_segments[-1][1] > 1:
            expected_segments.append([begin, end])
        else:
            expected_segments[-1][1] = max(expected_segments[-1][1], end)
    assert sample['segments'] == expected_segments, 'Export intervals differ from presence union'


def validate_report(path):
    report = json.loads(path.read_text())
    assert report['all_profiles_passed'] and report['input_hashes_unchanged'] and report['model_hashes_unchanged']
    assert report['repeats'] == 1 and len(report['results']) == 1
    manifest = json.loads((ROOT / 'real-manifest.json').read_text())
    assert report['samples'] == manifest and len(manifest) == 5
    assert json.loads((path.parent / 'input-manifest.json').read_text()) == manifest
    sources = {s['name']: s for s in manifest}
    source = Path(report['input_directory'])
    for s in manifest:
        assert not s['synthetic'] and (source / s['name']).stat().st_size == s['bytes']
        assert fingerprint(source / s['name']) == s['sha256'] == report['input_hashes_after'][s['name']]
    entry = report['results'][0]
    review_model = entry.get('review_model', entry['model'].split('+')[-1])
    assert review_model in ('yolox-s', 'yolox-m')
    short = review_model.rsplit('-', 1)[1]
    assert entry['model'] == 'yolox-tiny+' + review_model
    assert set(entry['model_provenance']) == {'yolox-tiny', review_model}
    assert entry['status'] == 'passed' and entry['profile'] == '2cpu-1g'
    expected_limits = {'NanoCpus': 2 * 10**9, 'Memory': 1024**3, 'MemorySwap': 1024**3,
                       'PidsLimit': 128, 'ReadonlyRootfs': True, 'CpusetCpus': '2,3'}
    assert entry['enforced_limits'] == expected_limits
    mounts = {m['Destination']: m for m in entry['mounts']}
    assert mounts['/input']['Source'] == str(source) and not mounts['/input']['RW']
    assert not mounts['/input-manifest.json']['RW'] and mounts['/output']['RW']
    assert entry['image_id'] == entry['container_image_id']
    image = json.loads(subprocess.check_output(['docker', 'image', 'inspect', entry['image_id']], text=True))[0]
    assert image['Id'] == entry['image_id'] and image['Size'] == entry['image_uncompressed_bytes']
    architecture = {'aarch64': 'arm64', 'arm64': 'arm64', 'x86_64': 'amd64', 'amd64': 'amd64'}[report['engine']['architecture']]
    assert image['Architecture'] == entry['image_architecture'] == architecture
    image_files = {'tiny.onnx': entry['model_hashes_before']['yolox-tiny'],
                   short + '.onnx': entry['model_hashes_before'][review_model], **entry['source_hashes']}
    code = ('import hashlib,json; from pathlib import Path; '
            'names=' + repr(list(image_files)) + '; '
            'print(json.dumps({n:hashlib.sha256((Path("/app")/n).read_bytes()).hexdigest() for n in names}))')
    actual_image_files = json.loads(subprocess.check_output(
        ['docker', 'run', '--rm', '--read-only', '--entrypoint', 'python', entry['image_id'], '-c', code], text=True, timeout=30))
    assert actual_image_files == image_files
    for name, provenance in entry['model_provenance'].items():
        assert fingerprint(ROOT / 'models' / (name + '.onnx')) == provenance['sha256']
        assert provenance['sha256'] == entry['model_hashes_before'][name] == entry['model_hashes_after'][name]
    assert len(entry['runs']) == 1
    run = entry['runs'][0]
    folder = Path(entry['evidence_directory'])
    assert run == json.loads((folder / 'run1.json').read_text())
    assert run == json.loads((folder / 'exports' / 'r1' / 'report.json').read_text())
    assert run['run_id'] == 'r1' and run['model'] == entry['model']
    assert entry['health']['cascade']['high_model'] == review_model
    assert run['sample_fps'] == 1 and run['confidence'] == .3
    assert run['wall_seconds'] > 0
    assert math.isclose(run['video_seconds'], sum(s['duration_seconds'] for s in manifest), abs_tol=1e-6)
    assert sum(s['frames'] for s in run['samples']) == 4296
    assert [s['sample'] for s in run['samples']] == [s['name'] for s in manifest]
    for metrics in (run['before'], run['after'], entry['final_metrics']):
        assert metrics['memory.max'] == 1024**3 and metrics['memory.swap.current'] == 0
        quota, period = map(int, metrics['cpu.max'].split())
        assert quota / period == 2
        assert not metrics['memory.events']['oom'] and not metrics['memory.events']['oom_kill']
    expected = set()
    exports = []
    for sample in run['samples']:
        duration = sources[sample['sample']]['duration_seconds']
        assert sample['cascade'].get('review_model', 'yolox-s') == review_model
        validate_predictions(sample, duration)
        assert not sample['decoder_messages']
        assert len(sample['segments']) == len(sample['exports'])
        decoder = sample['decoder_command']
        assert decoder.count('-i') == 1 and decoder[decoder.index('-i') + 1] == '/input/' + sample['sample']
        assert float(decoder[decoder.index('-t') + 1]) == duration and '-hwaccel' not in decoder
        for i, (segment, export) in enumerate(zip(sample['segments'], sample['exports'])):
            assert export['requested'] == segment and export['duration_seconds'] > 0
            video = folder / 'exports' / 'r1' / (Path(sample['sample']).stem + f'_benchmark{i:03d}.mp4')
            assert video.stat().st_size == export['bytes'] > 0
            probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries',
                'format=duration:stream=codec_type,codec_name,width,height', '-of', 'json', str(video)], text=True, timeout=15))
            assert math.isclose(float(probe['format']['duration']), export['duration_seconds'], abs_tol=.001)
            assert len(probe['streams']) == 1
            stream = probe['streams'][0]
            assert stream['codec_type'] == 'video' and stream['codec_name'] == 'hevc'
            assert (stream['width'], stream['height']) == (3840, 2160)
            check_export(video)
            expected.add(video)
            exports.append({'file': str(video), 'sha256': fingerprint(video), 'bytes': video.stat().st_size,
                            'requested_seconds': segment, 'actual_duration_seconds': float(probe['format']['duration'])})
    assert set((folder / 'exports').rglob('*.mp4')) == expected
    assert not entry['container_final_state']['OOMKilled'] and not entry['container_final_state']['Error']
    container = entry['docker_command'][entry['docker_command'].index('--name') + 1]
    assert subprocess.run(['docker', 'inspect', container], capture_output=True).returncode != 0
    logs = (folder / 'container.log').read_text()
    assert 'Traceback (most recent call last)' not in logs and 'ERROR:' not in logs
    result = {'all_five_full_videos_verified': True, 'frames': 4296,
              'resource_limits_verified': expected_limits, 'input_model_and_image_hashes_verified': True,
              'review_candidates_recomputed_from_fresh_tiny': True, 'presence_union_and_segments_verified': True,
              'oom_events': 0, 'test_container_removed': True,
              'exports_metadata_and_first_frame_verified': len(exports), 'exports': exports,
              'scope': 'Full input inference coverage; media metadata and first-frame decode; no full-stream decode or full-video ground truth.'}
    (path.parent / 'verification.json').write_text(json.dumps(result, indent=2))
    return report, result


def compare(report, baseline):
    assert report['results'][0]['model'] == 'yolox-tiny+yolox-s', 'Use verify_cascade_m.py for Tiny+M comparison'
    base = {e['model']: e for e in baseline['results']
            if e['profile'] == '2cpu-1g' and e['model'] in ('yolox-tiny', 'yolox-s')}
    assert set(base) == {'yolox-tiny', 'yolox-s'}
    assert baseline['samples'] == report['samples']
    result = report['results'][0]
    run = result['runs'][0]
    prior = {name: {s['sample']: s for s in e['runs'][0]['samples']} for name, e in base.items()}
    rows = []
    samples = []
    for s in run['samples']:
        low, high = s['tiny'], s['s_review']
        old_low, old_high = prior['yolox-tiny'][s['sample']], prior['yolox-s'][s['sample']]
        assert old_low['frames'] == old_high['frames'] == s['frames']
        tiny = set(low['person_times'])
        final = set(s['person_times'])
        old_s = set(old_high['person_times'])
        selected = set(high['reviewed_indices'])
        diffs = {'tiny_count_mismatches': [], 'tiny_score_mismatches': [],
                 'selected_s_count_mismatches': [], 'selected_s_score_mismatches': []}
        for i in range(s['frames']):
            if low['frame_counts'][i] != old_low['frame_counts'][i]:
                diffs['tiny_count_mismatches'].append(i)
            if not math.isclose(low['frame_scores'][i], old_low['frame_scores'][i], abs_tol=1e-6):
                diffs['tiny_score_mismatches'].append(i)
            if i in selected:
                if high['frame_counts'][i] != old_high['frame_counts'][i]:
                    diffs['selected_s_count_mismatches'].append(i)
                if not math.isclose(high['frame_scores'][i], old_high['frame_scores'][i], abs_tol=1e-6):
                    diffs['selected_s_score_mismatches'].append(i)
            rows.append({'sample': s['sample'], 'frame_index': i,
                         'previous_tiny': old_low['frame_counts'][i], 'fresh_tiny': low['frame_counts'][i],
                         'previous_s': old_high['frame_counts'][i], 's_reviewed': i in selected,
                         'fresh_s': high['frame_counts'][i] if i in selected else None,
                         'final_presence': bool(s['frame_counts'][i]),
                         'fresh_tiny_score': low['frame_scores'][i], 'fresh_s_score': high['frame_scores'][i]})
        export_comparison = []
        for i, segment in enumerate(s['segments']):
            if segment not in old_high['segments']:
                export_comparison.append({'segment': segment, 'matching_previous_s_segment': False})
                continue
            old_index = old_high['segments'].index(segment)
            filename = Path(s['sample']).stem
            actual_file = Path(result['evidence_directory']) / 'exports' / 'r1' / (filename + f'_benchmark{i:03d}.mp4')
            previous_file = Path(base['yolox-s']['evidence_directory']) / 'exports' / 'r1' / (filename + f'_benchmark{old_index:03d}.mp4')
            export_comparison.append({'segment': segment, 'matching_previous_s_segment': True,
                                      'byte_identical_to_previous_s': fingerprint(actual_file) == fingerprint(previous_file)})
        samples.append({'sample': s['sample'], 'frames': s['frames'], 'reviewed_frames': len(selected),
                        'previous_tiny_positive_frames': old_low['person_frames'],
                        'fresh_tiny_positive_frames': len(tiny), 'previous_s_positive_frames': len(old_s),
                        'final_positive_frames': len(final), 'added_vs_fresh_tiny': sorted(final - tiny),
                        'missing_vs_previous_s': sorted(old_s - final), 'extra_vs_previous_s': sorted(final - old_s),
                        'previous_s_hits_outside_candidates': sorted(old_s - selected),
                        'previous_tiny_segments': old_low['segments'], 'previous_s_segments': old_high['segments'],
                        'final_segments': s['segments'], 'final_exports': len(s['exports']),
                        'export_comparison_to_previous_s': export_comparison, **diffs})
    total = sum(s['frames'] for s in samples)
    reviewed = sum(s['reviewed_frames'] for s in samples)
    performance = {'fresh_cascade': result['summary'], 'previous_tiny': base['yolox-tiny']['summary'],
                   'previous_s': base['yolox-s']['summary'],
                   'wall_seconds_saved_vs_previous_s': base['yolox-s']['runs'][0]['wall_seconds'] - run['wall_seconds'],
                   'wall_ratio_vs_previous_s': run['wall_seconds'] / base['yolox-s']['runs'][0]['wall_seconds'],
                   'wall_ratio_vs_previous_tiny': run['wall_seconds'] / base['yolox-tiny']['runs'][0]['wall_seconds'],
                   'tiny_inference_wall_seconds': sum(s['tiny']['inference_run_wall_seconds'] for s in run['samples']),
                   's_review_inference_wall_seconds': sum(s['s_review']['inference_run_wall_seconds'] for s in run['samples'])}
    comparison = {'samples': samples, 'frames': total, 'reviewed_frames': reviewed,
                  'reviewed_fraction': reviewed / total,
                  'fresh_tiny_positive_frames': sum(s['fresh_tiny_positive_frames'] for s in samples),
                  'final_positive_frames': sum(s['final_positive_frames'] for s in samples),
                  'added_vs_fresh_tiny': sum(len(s['added_vs_fresh_tiny']) for s in samples),
                  'missing_vs_previous_s': sum(len(s['missing_vs_previous_s']) for s in samples),
                  'extra_vs_previous_s': sum(len(s['extra_vs_previous_s']) for s in samples),
                  'final_exports': sum(s['final_exports'] for s in samples),
                  'exports_byte_identical_to_previous_s': sum(
                      bool(e.get('byte_identical_to_previous_s')) for s in samples for e in s['export_comparison_to_previous_s']),
                  'prediction_mismatches': {k: sum(len(s[k]) for s in samples) for k in
                      ('tiny_count_mismatches', 'tiny_score_mismatches', 'selected_s_count_mismatches', 'selected_s_score_mismatches')},
                  'performance': performance,
                  'scope': 'Fresh cascade versus saved single-model runs; reference-output coverage is not ground-truth recall. Single runs, different host contention/cache.'}
    return comparison, rows


def audit(report):
    labels = json.loads((ROOT / 'audit-real' / 'labels.json').read_text())
    review_model = report['results'][0]['model'].split('+')[-1]
    short = review_model.rsplit('-', 1)[1]
    samples = {s['sample']: s for s in report['results'][0]['runs'][0]['samples']}
    results = {}
    for dataset in ('fixed_grid', 'targeted_disagreements'):
        stats = {'tp': 0, 'tn': 0, 'fp': 0, 'fn': 0}
        decisions = []
        for label in labels[dataset]:
            assert fingerprint(Path(label['frame_path'])) == label['image_sha256']
            index = label['time'] if dataset == 'fixed_grid' else label['frame_index']
            s = samples[label['sample']]
            presence = bool(s['frame_counts'][index])
            actual = label['person_present']
            key = ('tp' if presence else 'fn') if actual else ('fp' if presence else 'tn')
            stats[key] += 1
            decisions.append({'sample': label['sample'], 'frame_index': index, 'label': actual,
                              'tiny': bool(s['tiny']['frame_counts'][index]),
                              short + '_reviewed': index in s[short + '_review']['reviewed_indices'],
                              'cascade': presence})
        results[dataset] = {'frames': len(labels[dataset]), **stats, 'decisions': decisions,
                            'scope': labels[dataset + '_scope'] if dataset == 'fixed_grid' else labels['targeted_scope']}
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('report', type=Path)
    parser.add_argument('--baseline', type=Path, default=ROOT / 'results' / 'real-comparison-20261226' / 'report.json')
    args = parser.parse_args()
    report, verification = validate_report(args.report)
    comparison, rows = compare(report, json.loads(args.baseline.read_text()))
    comparison['audit'] = audit(report)
    comparison['baseline_report'] = str(args.baseline.resolve())
    output = args.report.parent
    (output / 'comparison.json').write_text(json.dumps(comparison, indent=2))
    with (output / 'frames.csv').open('w', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({k: v for k, v in verification.items() if k != 'exports'}, indent=2))
    print(json.dumps({k: v for k, v in comparison.items() if k not in ('samples', 'audit', 'performance')}, indent=2))


if __name__ == '__main__':
    main()
