#!/usr/bin/env python3
"""Verify Tiny+M and compare fresh inference with Tiny+S and full-model evidence."""
import argparse
import csv
import json
import math
from pathlib import Path

from run import ROOT, fingerprint
from verify_cascade import audit, validate_report


def compare_runs(m_run, s_run):
    assert [s['sample'] for s in m_run['samples']] == [s['sample'] for s in s_run['samples']]
    samples = []
    for m, s in zip(m_run['samples'], s_run['samples']):
        assert m['frames'] == s['frames']
        assert m['tiny']['frame_counts'] == s['tiny']['frame_counts'], 'Initial Tiny predictions changed'
        assert len(m['tiny']['frame_scores']) == len(s['tiny']['frame_scores']) == m['frames']
        assert all(math.isclose(a, b, abs_tol=1e-6) for a, b in
                   zip(m['tiny']['frame_scores'], s['tiny']['frame_scores']))
        assert m['m_review']['reviewed_indices'] == s['s_review']['reviewed_indices'], 'Review windows changed'
        mh, sh = set(m['person_times']), set(s['person_times'])
        samples.append({'sample': m['sample'], 'frames': m['frames'],
                        'reviewed_frames': len(m['m_review']['reviewed_indices']),
                        'tiny_s_positive_frames': len(sh), 'tiny_m_positive_frames': len(mh),
                        'added_vs_tiny_s': sorted(mh - sh), 'missing_vs_tiny_s': sorted(sh - mh),
                        'tiny_s_segments': s['segments'], 'tiny_m_segments': m['segments']})
    return {'samples': samples, 'frames': sum(s['frames'] for s in samples),
            'reviewed_frames': sum(s['reviewed_frames'] for s in samples),
            'added_frames': sum(len(s['added_vs_tiny_s']) for s in samples),
            'missing_frames': sum(len(s['missing_vs_tiny_s']) for s in samples),
            'tiny_inputs_and_review_windows_match': True}


def compare_reference(report, baseline):
    assert report['samples'] == baseline['samples']
    entry = report['results'][0]
    run = entry['runs'][0]
    models = {e['model']: e for e in baseline['results'] if e['profile'] == '2cpu-1g'}
    old_tiny = {s['sample']: s for s in models['yolox-tiny']['runs'][0]['samples']}
    old_m = {s['sample']: s for s in models['yolox-m']['runs'][0]['samples']}
    rows, samples = [], []
    for sample in run['samples']:
        low, high = sample['tiny'], sample['m_review']
        old_low, old_high = old_tiny[sample['sample']], old_m[sample['sample']]
        assert sample['frames'] == old_low['frames'] == old_high['frames']
        selected = set(high['reviewed_indices'])
        diffs = {'tiny_count_mismatches': [], 'tiny_score_mismatches': [],
                 'selected_m_count_mismatches': [], 'selected_m_score_mismatches': []}
        for i in range(sample['frames']):
            if low['frame_counts'][i] != old_low['frame_counts'][i]:
                diffs['tiny_count_mismatches'].append(i)
            if not math.isclose(low['frame_scores'][i], old_low['frame_scores'][i], abs_tol=1e-6):
                diffs['tiny_score_mismatches'].append(i)
            if i in selected:
                if high['frame_counts'][i] != old_high['frame_counts'][i]:
                    diffs['selected_m_count_mismatches'].append(i)
                if not math.isclose(high['frame_scores'][i], old_high['frame_scores'][i], abs_tol=1e-6):
                    diffs['selected_m_score_mismatches'].append(i)
            rows.append({'sample': sample['sample'], 'frame_index': i,
                         'old_tiny_count': old_low['frame_counts'][i], 'fresh_tiny_count': low['frame_counts'][i],
                         'old_m_count': old_high['frame_counts'][i], 'm_reviewed': i in selected,
                         'fresh_m_count': high['frame_counts'][i] if i in selected else None,
                         'final_presence': bool(sample['frame_counts'][i]),
                         'fresh_tiny_score': low['frame_scores'][i], 'fresh_m_score': high['frame_scores'][i]})
        final, reference = set(sample['person_times']), set(old_high['person_times'])
        export_checks = []
        for i, segment in enumerate(sample['segments']):
            if segment not in old_high['segments']:
                export_checks.append({'segment': segment, 'matching_old_m_segment': False})
                continue
            old_i = old_high['segments'].index(segment)
            stem = Path(sample['sample']).stem
            current = Path(entry['evidence_directory']) / 'exports' / 'r1' / (stem + f'_benchmark{i:03d}.mp4')
            previous = Path(models['yolox-m']['evidence_directory']) / 'exports' / 'r1' / (stem + f'_benchmark{old_i:03d}.mp4')
            export_checks.append({'segment': segment, 'matching_old_m_segment': True,
                                  'byte_identical_to_old_m': fingerprint(current) == fingerprint(previous)})
        samples.append({'sample': sample['sample'], 'fresh_tiny_positive_frames': low['person_frames'],
                        'final_positive_frames': len(final), 'old_m_positive_frames': len(reference),
                        'added_vs_fresh_tiny': sorted(final - set(low['person_times'])),
                        'missing_vs_old_m': sorted(reference - final), 'extra_vs_old_m': sorted(final - reference),
                        'old_m_hits_outside_candidates': sorted(reference - selected),
                        'final_segments': sample['segments'], 'old_m_segments': old_high['segments'],
                        'export_comparison_to_old_m': export_checks, **diffs})
    result = {'samples': samples,
              'fresh_tiny_positive_frames': sum(s['fresh_tiny_positive_frames'] for s in samples),
              'final_positive_frames': sum(s['final_positive_frames'] for s in samples),
              'added_vs_fresh_tiny': sum(len(s['added_vs_fresh_tiny']) for s in samples),
              'missing_vs_old_m': sum(len(s['missing_vs_old_m']) for s in samples),
              'extra_vs_old_m': sum(len(s['extra_vs_old_m']) for s in samples),
              'old_m_hits_outside_candidates': sum(len(s['old_m_hits_outside_candidates']) for s in samples),
              'exports_byte_identical_to_old_m': sum(bool(e.get('byte_identical_to_old_m'))
                  for s in samples for e in s['export_comparison_to_old_m']),
              'prediction_mismatches': {k: sum(len(s[k]) for s in samples) for k in
                  ('tiny_count_mismatches', 'tiny_score_mismatches', 'selected_m_count_mismatches', 'selected_m_score_mismatches')}}
    return result, rows, models


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('report', type=Path)
    parser.add_argument('--tiny-s-report', type=Path, default=ROOT / 'results' / 'real-cascade-20261227' / 'report.json')
    parser.add_argument('--baseline', type=Path, default=ROOT / 'results' / 'real-comparison-20261226' / 'report.json')
    args = parser.parse_args()
    report, verification = validate_report(args.report)
    assert report['results'][0]['model'] == 'yolox-tiny+yolox-m'
    s_report = json.loads(args.tiny_s_report.read_text())
    assert s_report['all_profiles_passed'] and s_report['input_hashes_unchanged']
    s_validation = json.loads((args.tiny_s_report.parent / 'verification.json').read_text())
    assert s_validation['presence_union_and_segments_verified']
    assert report['samples'] == s_report['samples']
    m_entry, s_entry = report['results'][0], s_report['results'][0]
    assert m_entry['enforced_limits'] == s_entry['enforced_limits']
    assert m_entry['image_architecture'] == s_entry['image_architecture']
    m_run, s_run = m_entry['runs'][0], s_entry['runs'][0]
    assert m_run['sample_fps'] == s_run['sample_fps'] == 1
    assert m_run['confidence'] == s_run['confidence'] == .3
    combinations = compare_runs(m_run, s_run)
    reference, rows, models = compare_reference(report, json.loads(args.baseline.read_text()))
    s_samples = {s['sample']: s for s in s_run['samples']}
    for row in rows:
        row['tiny_s_presence'] = bool(s_samples[row['sample']]['frame_counts'][row['frame_index']])
    comparison = {'combinations': combinations, 'full_m_reference': reference,
                  'reviewed_fraction': combinations['reviewed_frames'] / combinations['frames'],
                  'audit': {'tiny_m': audit(report), 'tiny_s': audit(s_report)},
                  'performance': {'tiny_s': s_entry['summary'], 'tiny_m': m_entry['summary'],
                                  'old_full_m': models['yolox-m']['summary'],
                                  'tiny_m_minus_tiny_s_wall_seconds': m_run['wall_seconds'] - s_run['wall_seconds'],
                                  'tiny_m_wall_ratio_vs_tiny_s': m_run['wall_seconds'] / s_run['wall_seconds'],
                                  'tiny_m_wall_ratio_vs_full_m': m_run['wall_seconds'] / models['yolox-m']['runs'][0]['wall_seconds'],
                                  'tiny_inference_wall_seconds': sum(s['tiny']['inference_run_wall_seconds'] for s in m_run['samples']),
                                  'm_review_inference_wall_seconds': sum(s['m_review']['inference_run_wall_seconds'] for s in m_run['samples'])},
                  'source_reports': {'tiny_m': str(args.report.resolve()), 'tiny_s': str(args.tiny_s_report.resolve()),
                                     'full_models': str(args.baseline.resolve())},
                  'scope': 'Full inference on five original videos; one run per combination, uncontrolled host/cache. Twelve targeted labels do not establish full-video recall.'}
    root = args.report.parent
    (root / 'comparison.json').write_text(json.dumps(comparison, indent=2))
    with (root / 'frames.csv').open('w', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({k: v for k, v in verification.items() if k != 'exports'}, indent=2))
    print(json.dumps({'combinations': {k: v for k, v in combinations.items() if k != 'samples'},
                      'full_m_reference': {k: v for k, v in reference.items() if k != 'samples'},
                      'audit': {name: {k: v for k, v in data['targeted_disagreements'].items()
                                       if k not in ('decisions', 'scope')} for name, data in comparison['audit'].items()}}, indent=2))


if __name__ == '__main__':
    main()
