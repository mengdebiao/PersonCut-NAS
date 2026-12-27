#!/usr/bin/env python3
"""Summarize verified full-footage results and saved visual audit labels."""
import argparse
import csv
import json
from pathlib import Path

from run import fingerprint

MODELS = ['yolox-nano', 'yolox-tiny', 'yolox-s', 'yolox-m', 'yolov8n']
PROFILES = ['1cpu-512m', '2cpu-1g']


def summarize(path, labels_path):
    report = json.loads(path.read_text())
    verification = json.loads((path.parent / 'verification.json').read_text())
    labels = json.loads(labels_path.read_text())
    assert report['clip_seconds'] is None and report['repeats'] == 1
    assert report['all_profiles_passed'] and len(report['samples']) == 5
    assert Path(verification['source_report']) == path.resolve()
    assert verification['resource_limits_verified'] and verification['inputs_and_models_unchanged']
    assert verification['export_metadata_verified'] == verification['export_first_frames_decoded']
    entries = {(e['model'], e['profile']): e for e in report['results']}
    assert len(entries) == len(report['results']) == 10
    assert set(entries) == {(m, p) for m in MODELS for p in PROFILES}
    sample_names = [s['name'] for s in report['samples']]
    samples = {}
    for key, entry in entries.items():
        assert entry['status'] == 'passed' and len(entry['runs']) == 1
        samples[key] = {s['sample']: s for s in entry['runs'][0]['samples']}
    for model in MODELS:
        for name in sample_names:
            first = samples[model, PROFILES[0]][name]
            second = samples[model, PROFILES[1]][name]
            assert [bool(c) for c in first['frame_counts']] == [bool(c) for c in second['frame_counts']]
            assert first['segments'] == second['segments']

    grid = labels['fixed_grid']
    assert len(grid) == 146 and {j['id'] for j in grid} == set(range(146))
    expected_grid = {(s['name'], t) for s in report['samples']
                     for t in range(0, int(s['duration_seconds']), 30)}
    assert {(j['sample'], j['time']) for j in grid} == expected_grid
    target = labels['targeted_disagreements']
    expected_target = set()
    for name in sample_names:
        counts = [samples[m, PROFILES[1]][name]['frame_counts'] for m in MODELS]
        assert len({len(c) for c in counts}) == 1
        expected_target.update((name, t) for t in range(len(counts[0]))
                               if len({bool(c[t]) for c in counts}) > 1)
    assert len(target) == len(expected_target)
    assert {(j['sample'], j['frame_index']) for j in target} == expected_target

    evaluation = {'scope': {'fixed_grid': labels['fixed_grid_scope'],
                            'targeted_disagreements': labels['targeted_scope']},
                  'profiles_agree_on_all_presence_decisions_and_segments': True,
                  'datasets': {}}
    audit_rows = []
    for dataset, jobs in [('fixed_grid', grid), ('targeted_disagreements', target)]:
        totals = {m: {'tp': 0, 'tn': 0, 'fp': 0, 'fn': 0} for m in MODELS}
        for job in jobs:
            assert type(job['person_present']) is bool
            assert fingerprint(Path(job['frame_path'])) == job['image_sha256']
            name = job['sample']
            assert name == sample_names[job['file_index'] - 1]
            t = job['time'] if dataset == 'fixed_grid' else job['frame_index']
            row = {'dataset': dataset, 'file_index': job['file_index'], 'sample': name,
                   'frame_index': t, 'person_present': job['person_present']}
            for model in MODELS:
                detected = bool(samples[model, PROFILES[1]][name]['frame_counts'][t])
                cell = ('tp' if detected else 'fn') if job['person_present'] else ('fp' if detected else 'tn')
                totals[model][cell] += 1
                row[model] = detected
            audit_rows.append(row)
        evaluation['datasets'][dataset] = {'frames': len(jobs),
                                           'person_present': sum(j['person_present'] for j in jobs),
                                           'models': totals}

    metrics = []
    for model in MODELS:
        for profile in PROFILES:
            e = entries[model, profile]
            r = e['runs'][0]
            metrics.append({'model': model, 'profile': profile,
                            'wall_seconds': r['wall_seconds'],
                            'analysis_seconds': r['analysis_seconds'],
                            'export_seconds': r['export_seconds'],
                            'video_seconds': r['video_seconds'],
                            'container_peak_mib_including_cache': r['after']['memory.peak'] / 1048576,
                            'service_peak_rss_mib': r['after']['VmHWM_bytes'] / 1048576,
                            'memory_limit_events': r['after']['memory.events']['max'],
                            'oom_events': r['after']['memory.events']['oom'],
                            'exports': sum(len(s['exports']) for s in r['samples']),
                            'person_frames': sum(s['person_frames'] for s in r['samples']),
                            'image_uncompressed_mib': e['image_uncompressed_bytes'] / 1048576,
                            'image_docker_save_gzip_mib': e['image_archive_size']['docker_save_gzip_bytes'] / 1048576})
    assert sum(r['exports'] for r in metrics) == verification['export_metadata_verified']
    for filename, rows in [('metrics.csv', metrics), ('audit.csv', audit_rows)]:
        with (path.parent / filename).open('w', newline='') as output:
            writer = csv.DictWriter(output, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    (path.parent / 'audit-results.json').write_text(json.dumps(evaluation, ensure_ascii=False, indent=2))
    print(json.dumps(evaluation, ensure_ascii=False, indent=2))
    print('Saved metrics.csv, audit.csv and audit-results.json in ' + str(path.parent))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('report', type=Path)
    parser.add_argument('--labels', type=Path, default=Path(__file__).resolve().parent / 'audit-real' / 'labels.json')
    args = parser.parse_args()
    summarize(args.report, args.labels)


if __name__ == '__main__':
    main()
