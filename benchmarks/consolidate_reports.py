#!/usr/bin/env python3
"""Consolidate saved benchmark evidence without inference or Docker mutations."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / 'benchmarks/results'
OUT = ROOT / 'docs/benchmark-data'
MIB = 1024 ** 2
EXPERIMENTS = {
    '20261226-170509': ('S00', '合成素材预检', False),
    '20261226-170810': ('S01', '合成素材正式资源验证', False),
    'real-pilot': ('P01', '真实素材 Nano 短片预检', False),
    'real-m-pilot': ('P02', '真实素材 M 短片预检', False),
    'real-full-others-1cpu': ('R01A', '真实素材四模型 1 CPU 全量', False),
    'real-full-m-1cpu': ('R01B', '真实素材 M 1 CPU 全量', False),
    'real-full-2cpu': ('R01C', '真实素材五模型 2 CPU 全量', False),
    'real-comparison-20261226': ('R01', '真实素材单模型汇总；复用上述十组', True),
    'real-cascade-20261227': ('C01', 'Tiny＋S 重新推理双模型实测', False),
    'real-cascade-m-20261227': ('C02', 'Tiny＋M 重新推理双模型实测', False),
}
NAMES = {'yolox-nano': 'YOLOX Nano', 'yolox-tiny': 'YOLOX Tiny',
         'yolox-s': 'YOLOX S', 'yolox-m': 'YOLOX M', 'yolov8n': 'YOLOv8n',
         'yolox-tiny+yolox-s': 'Tiny＋S', 'yolox-tiny+yolox-m': 'Tiny＋M'}


def read(path):
    return json.loads(path.read_text())


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def write_csv(name, rows):
    assert rows, name
    with (OUT / name).open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def table(headers, rows):
    def cell(value):
        return str(value).replace('|', '\\|').replace('\n', '<br>')
    lines = ['| ' + ' | '.join(map(cell, headers)) + ' |',
             '| ' + ' | '.join(['---'] * len(headers)) + ' |']
    lines.extend('| ' + ' | '.join(map(cell, row)) + ' |' for row in rows)
    return '\n'.join(lines)


def flatten(exp_id, entry, run, source):
    after = run['after']
    events = after['memory.events']
    return {
        'experiment_id': exp_id, 'model': entry['model'], 'profile': entry['profile'],
        'run_id': run['run_id'], 'status': entry['status'],
        'video_seconds': run['video_seconds'], 'wall_seconds': run['wall_seconds'],
        'analysis_seconds': run['analysis_seconds'], 'export_seconds': run['export_seconds'],
        'inference_wall_seconds': run.get('inference_run_wall_seconds', ''),
        'decoder_cpu_seconds': run.get('decoder_cpu_seconds', ''),
        'process_cpu_seconds': run.get('cpu_seconds', ''),
        'video_seconds_per_wall_second': run['video_seconds_per_wall_second'],
        'container_peak_mib_including_cache': after['memory.peak'] / MIB,
        'service_peak_rss_mib': after['VmHWM_bytes'] / MIB,
        'memory_limit_events': events['max'], 'oom_events': events['oom'],
        'oom_kill_events': events['oom_kill'],
        'exports': sum(len(s['exports']) for s in run['samples']),
        'person_frames': sum(s['person_frames'] for s in run['samples']),
        'image_uncompressed_mib': entry['image_uncompressed_bytes'] / MIB,
        'image_id': entry['image_id'], 'source_report': source,
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    reports = {name: read(RESULTS / name / 'report.json') for name in EXPERIMENTS}
    actual = {p.parent.name for p in RESULTS.glob('*/report.json')}
    assert actual == set(EXPERIMENTS), f'Unindexed reports: {actual ^ set(EXPERIMENTS)}'
    real = reports['real-comparison-20261226']
    synthetic = reports['20261226-170810']
    c_s = reports['real-cascade-20261227']['results'][0]
    c_m = reports['real-cascade-m-20261227']['results'][0]
    cmp_s = read(RESULTS / 'real-cascade-20261227/comparison.json')
    cmp_m = read(RESULTS / 'real-cascade-m-20261227/comparison.json')
    audits = read(RESULTS / 'real-comparison-20261226/audit-results.json')['datasets']
    sample_ids = {s['name']: f'V{i:02}' for i, s in enumerate(real['samples'], 1)}
    all_runs, summaries, index = [], [], []
    for name, (exp_id, title, aggregate) in EXPERIMENTS.items():
        obj = reports[name]
        source = f'benchmarks/results/{name}/report.json'
        index.append({'id': exp_id, 'title': title, 'source_report': source,
                      'aggregate_not_new_measurements': aggregate,
                      'model_profile_groups': len(obj['results']),
                      'saved_runs': sum(len(e['runs']) for e in obj['results']),
                      'repeats_per_group': obj['repeats'], 'scope': obj['scope']})
        if aggregate:
            continue
        for e in obj['results']:
            all_runs.extend(flatten(exp_id, e, r, source) for r in e['runs'])
            s = e['summary']
            summaries.append({'experiment_id': exp_id, 'model': e['model'],
                'profile': e['profile'], 'runs': len(e['runs']),
                'video_seconds_each_run': e['runs'][0]['video_seconds'],
                'median_wall_seconds': s['median_wall_seconds'],
                'median_analysis_seconds': s['median_analysis_seconds'],
                'median_export_seconds': s['median_export_seconds'],
                'max_container_peak_mib_including_cache': s['container_peak_bytes_including_cache'] / MIB,
                'max_service_peak_rss_mib': s['service_peak_rss_bytes'] / MIB,
                'image_uncompressed_mib': e['image_uncompressed_bytes'] / MIB,
                'image_docker_save_gzip_mib': e.get('image_archive_size', {}).get('docker_save_gzip_bytes', 0) / MIB or '',
                'exports_each_run': json.dumps(s['export_count_each_run']),
                'person_frames_each_run': json.dumps(s['person_frames_each_run']),
                'source_report': source})
    write_csv('all-runs.csv', all_runs)
    write_csv('model-summary.csv', summaries)
    write_json(OUT / 'experiment-index.json', index)
    real_rows = [flatten('R01', e, e['runs'][0], 'benchmarks/results/real-comparison-20261226/report.json')
                 for e in real['results']]
    write_csv('real-models.csv', real_rows)
    cascade_rows = [flatten(exp, e, e['runs'][0], f'benchmarks/results/{name}/report.json')
        for exp, e, name in [('C01', c_s, 'real-cascade-20261227'), ('C02', c_m, 'real-cascade-m-20261227')]]
    for row, added in zip(cascade_rows, [7, 9]):
        row.update({'sampled_frames': 4296, 'reviewed_frames': 281,
                    'reviewed_fraction': 281 / 4296, 'added_vs_tiny': added})
    write_csv('cascade-comparison.csv', cascade_rows)
    per_video = []
    full_two = [e for e in real['results'] if e['profile'] == '2cpu-1g']
    for e in full_two + [c_s, c_m]:
        for s in e['runs'][0]['samples']:
            per_video.append({'video_id': sample_ids[s['sample']], 'model': e['model'],
                'person_frames': s['person_frames'], 'exports': len(s['exports']),
                'segments_seconds': json.dumps(s['segments']),
                'analysis_seconds': s['analysis_seconds'], 'export_seconds': s['export_seconds']})
    write_csv('per-video.csv', per_video)
    review_rows = []
    for a, b in zip(cmp_s['samples'], cmp_m['combinations']['samples']):
        assert a['sample'] == b['sample']
        added_s, added_m_extra = a['added_vs_fresh_tiny'], b['added_vs_tiny_s']
        review_rows.append({'video_id': sample_ids[a['sample']], 'sampled_frames': a['frames'],
            'reviewed_frames': a['reviewed_frames'], 'reviewed_fraction': a['reviewed_frames'] / a['frames'],
            's_added_vs_tiny_indices': json.dumps(added_s),
            'm_added_vs_tiny_indices': json.dumps(sorted(set(added_s) | set(added_m_extra)))})
    write_csv('review-windows.csv', review_rows)
    audit_rows = []
    for dataset, ds in audits.items():
        for model, counts in ds['models'].items():
            audit_rows.append({'dataset': dataset, 'model': model, 'frames': ds['frames'], **counts})
    for dataset, key in [('fixed_grid', 'fixed_grid'), ('targeted_disagreements', 'targeted_disagreements')]:
        for model, counts in [('yolox-tiny+yolox-s', cmp_s['audit'][key]),
                              ('yolox-tiny+yolox-m', cmp_m['audit']['tiny_m'][key])]:
            audit_rows.append({'dataset': dataset, 'model': model,
                               'frames': counts['frames'], **{k: counts[k] for k in ['tp', 'tn', 'fp', 'fn']}})
    write_csv('audit-summary.csv', audit_rows)
    with (RESULTS / 'real-comparison-20261226/audit.csv').open(newline='') as f:
        audit_frames = list(csv.DictReader(f))
    for row in audit_frames:
        row['sample'] = sample_ids[row['sample']]
    write_csv('audit-frames.csv', audit_frames)
    provenance = []
    for e in full_two:
        p = e['model_provenance']
        provenance.append({'model': e['model'], 'bytes': p['bytes'], 'sha256': p['sha256'],
                           'source': p['source'], 'license_recorded': p.get('license', '未记录')})
    write_csv('model-provenance.csv', provenance)
    write_csv('input-manifest.csv', [{'video_id': sample_ids[s['name']],
        'duration_seconds': s['duration_seconds'], 'bytes': s['bytes'], 'sha256': s['sha256'],
        'streams_json': json.dumps(s['streams'], ensure_ascii=False)} for s in real['samples']])
    write_json(OUT / 'summary.json', {'schema_version': 1, 'period': '2026-12-26/2026-12-27',
        'timezone': 'Asia/Shanghai', 'independent_runs': len(all_runs), 'model_profile_groups': len(summaries),
        'full_real_video_seconds': c_m['runs'][0]['video_seconds'],
        'sampled_frames': 4296, 'experiments': index,
        'real_model_runs': real_rows, 'cascade_runs': cascade_rows, 'audit': audit_rows,
        'tiny_m_minus_tiny_s_seconds': c_m['runs'][0]['wall_seconds'] - c_s['runs'][0]['wall_seconds'],
        'tiny_m_wall_ratio_vs_tiny_s': c_m['runs'][0]['wall_seconds'] / c_s['runs'][0]['wall_seconds'],
        'tiny_m_wall_ratio_vs_full_m': cmp_m['performance']['tiny_m_wall_ratio_vs_full_m'],
        'notes': ['Real runs are single runs, not repeated-run medians.',
                  'Targeted labels do not establish full-video recall.',
                  'No NAS measurement or independent periodic review in this dataset.']})
    # Keep original bytes/hashes locally. Publish path-redacted, numerically unchanged snapshots.
    inputs = [p for p in RESULTS.rglob('*') if p.is_file() and p.suffix in {'.json', '.csv', '.md', '.log'}]
    inputs += [ROOT / 'benchmarks/runtime-environment.json', ROOT / 'benchmarks/requirements-lock.txt',
               ROOT / 'benchmarks/real-manifest.json', ROOT / 'benchmarks/vendor/provenance.json',
               ROOT / 'benchmarks/audit-real/labels.json', ROOT / 'benchmarks/audit-real/frames.json']
    inputs += list((ROOT / 'benchmarks/models').glob('*.json'))
    inputs += list((ROOT / 'benchmarks/jobs').rglob('*.json'))
    inputs += list((ROOT / 'benchmarks/audit-real/disagreements').rglob('frames.json'))
    hashes = []
    with zipfile.ZipFile(OUT / 'evidence.zip', 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for p in sorted(set(inputs)):
            original = p.read_bytes()
            portable = original.decode().replace(str(ROOT), '${PROJECT_ROOT}')
            portable = re.sub(r'/Users/[^/\s"\\]+/Downloads/XiaomiCamera_[A-Za-z0-9_]+', '${INPUT_DIR}', portable)
            portable = re.sub(r'/Users/[^/\s"\\]+', '${HOME}', portable)
            data = portable.encode()
            relative = p.relative_to(ROOT).as_posix()
            info = zipfile.ZipInfo(relative, date_time=(2026, 12, 27, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data, compresslevel=6)
            hashes.append({'path': relative, 'original_bytes': len(original),
                           'original_sha256': hashlib.sha256(original).hexdigest(),
                           'archived_bytes': len(data), 'archived_sha256': hashlib.sha256(data).hexdigest()})
    write_json(OUT / 'evidence-index.json', hashes)

    real_by = {(e['model'], e['profile']): e for e in real['results']}
    full_order = ['yolox-nano', 'yolox-tiny', 'yolox-s', 'yolox-m', 'yolov8n']
    full_table, memory_table, detection_table = [], [], []
    for model in full_order:
        a, b = real_by[model, '1cpu-512m'], real_by[model, '2cpu-1g']
        full_table.append([NAMES[model], f"{a['summary']['median_wall_seconds']/60:.2f}",
            f"{b['summary']['median_wall_seconds']/60:.2f}", f"{b['image_uncompressed_bytes']/MIB:.1f}",
            f"{b['image_archive_size']['docker_save_gzip_bytes']/MIB:.1f}"])
        memory_table.append([NAMES[model],
            f"{a['summary']['container_peak_bytes_including_cache']/MIB:.1f}／{b['summary']['container_peak_bytes_including_cache']/MIB:.1f}",
            f"{a['summary']['service_peak_rss_bytes']/MIB:.1f}／{b['summary']['service_peak_rss_bytes']/MIB:.1f}",
            a['runs'][0]['after']['memory.events']['max']])
    for model in full_order + [c_s['model'], c_m['model']]:
        counts = next(r for r in audit_rows if r['dataset'] == 'targeted_disagreements' and r['model'] == model)
        row = next(r for r in real_rows + cascade_rows if r['model'] == model and r['profile'] == '2cpu-1g')
        detection_table.append([NAMES[model], counts['tp'], counts['fn'], row['person_frames'], row['exports']])
    cascade_table = []
    for model in ['yolox-tiny', 'yolox-s', 'yolox-m', c_s['model'], c_m['model']]:
        row = next(r for r in real_rows + cascade_rows if r['model'] == model and r['profile'] == '2cpu-1g')
        cascade_table.append([NAMES[model], f"{row['wall_seconds']:.2f}", f"{row['wall_seconds']/60:.2f}",
            row['person_frames'], row['exports'], f"{row['service_peak_rss_mib']:.1f}",
            f"{row['container_peak_mib_including_cache']:.1f}", f"{row['image_uncompressed_mib']:.1f}"])
    sample_table = [[sample_ids[s['name']], f"{s['duration_seconds']:.3f}",
                    len(c_m['runs'][0]['samples'][i]['frame_counts']) if 'frame_counts' in c_m['runs'][0]['samples'][i]
                    else len(c_m['runs'][0]['samples'][i]['tiny_counts'])]
                   for i, s in enumerate(real['samples'])]
    synthetic_table = []
    for e in synthetic['results']:
        s = e['summary']
        synthetic_table.append([NAMES[e['model']], '640×640' if e['model'] == 'yolov8n' else '416×416', e['profile'],
            f"{e['image_uncompressed_bytes']/MIB:.1f}", f"{e['image_archive_size']['docker_save_gzip_bytes']/MIB:.1f}",
            f"{e['idle_metrics']['VmRSS_bytes']/MIB:.1f}", f"{s['container_peak_bytes_including_cache']/MIB:.1f}",
            f"{s['median_wall_seconds']:.2f}", f"{s['median_video_seconds_per_wall_second']:.2f}"])
    pilots = [[r['experiment_id'], NAMES[r['model']], r['profile'], f"{r['video_seconds']:.0f}",
               f"{r['wall_seconds']:.2f}", r['exports'], r['memory_limit_events'], r['oom_events']]
              for r in all_runs if r['experiment_id'] in {'S00', 'P01', 'P02'}]
    by_video = []
    for vid in sample_ids.values():
        records = {r['model']: r for r in per_video if r['video_id'] == vid}
        by_video.append([vid, *[f"{records[m]['person_frames']}／{records[m]['exports']}" for m in full_order],
                        f"{records[c_s['model']]['person_frames']}／{records[c_s['model']]['exports']}",
                        f"{records[c_m['model']]['person_frames']}／{records[c_m['model']]['exports']}"])
    replay = (RESULTS / 'real-comparison-20261226/cascade-replay.md').read_text()
    replay_table = '\n'.join(line for line in replay.splitlines() if line.startswith('|'))
    interval_table = [[r['video_id'], NAMES[r['model']], r['segments_seconds']]
                      for r in per_video if r['model'] in {c_s['model'], c_m['model']}]
    runtime = read(ROOT / 'benchmarks/runtime-environment.json')
    inventory_table = [[e['id'], e['title'], e['model_profile_groups'], e['saved_runs'],
                        '汇总，未新增运行' if e['aggregate_not_new_measurements'] else '独立测量'] for e in index]
    doc = f'''# PersonCut NAS 测试与选型档案

测试期间：2026 年 12 月 26—27 日（Asia/Shanghai）。本档案汇总模型、资源、检测效果与双模型方案的全部已保存报告，用于后续排查、回归对比和开源介绍。正式产品尚未实现，NAS 尚未实测。

当前开发建议为 **Tiny＋M 智能筛查**：在同批素材中，以比 Tiny＋S 多约 10.6% 的单次耗时补回两张已标注漏检画面；它与旧全量 M 的人物存在结果一致。早期单模型报告推荐 S／Nano，是当时仅有单模型证据下的结论，后续双模型实测更新了推荐；本档案记录选型阶段，生产实现与验收另见 README。

## 1. 阅读口径与证据入口

真实录像的每组数据均只完整运行一次，JSON 中历史字段 `median_*` 在这些组里就是该单次值；只有 S01 合成素材组重复三次并取中位数。汇总 R01 复用 R01A／R01B／R01C，不能重复计入运行数量。

共收录 **{len(index)} 份顶层报告、{len(summaries)} 个独立模型／资源组、{len(all_runs)} 次独立测量**，另含离线回放。短片预检与合成素材不纳入真实录像检测结论。

{table(['索引', '内容', '模型／资源组', '保存运行数', '性质'], inventory_table)}

公开数据入口：[全部单次测量](benchmark-data/all-runs.csv)、[各组统计](benchmark-data/model-summary.csv)、[真实单模型](benchmark-data/real-models.csv)、[双模型](benchmark-data/cascade-comparison.csv)、[逐视频结果](benchmark-data/per-video.csv)、[补查覆盖及新增索引](benchmark-data/review-windows.csv)、[标签统计](benchmark-data/audit-summary.csv)、[人工复核逐帧对照](benchmark-data/audit-frames.csv)、[机器可读汇总](benchmark-data/summary.json)。CSV 使用 UTF-8 BOM，可供表格软件读取。

[实验索引](benchmark-data/experiment-index.json)记录原报告位置；[证据压缩包](benchmark-data/evidence.zip)包含各轮 JSON／CSV／Markdown／日志、环境、输入与模型来源以及人工标签的脱敏副本；[证据校验索引](benchmark-data/evidence-index.json)同时记录本地原件和归档副本的 SHA-256。本地用户名与绝对路径替换为占位符，数值不改写。原片、私人截图和视频副本保留本地，不进入此公开数据包。

## 2. 环境、版本与公共参数

- 宿主：Apple M2，24 GB 内存，macOS 15.5 ARM64；Docker Desktop 原生 Linux ARM64，CPUExecutionProvider。引擎分配 8 CPU、约 11.67 GiB 内存。
- 容器档位：1 CPU／512 MiB、2 CPU／1 GiB，禁用 swap；单进程、单分析任务。双模型两轮均使用 CPU 集 2,3。
- Python：{runtime['python'].split()[0]}；NumPy：{runtime['numpy']}；ONNX Runtime：{runtime['onnxruntime']}；FastAPI：{runtime['fastapi']}；Uvicorn：{runtime['uvicorn']}；FFmpeg：7.0.2 静态 Linux ARM64 构建。全部依赖在归档中的 `requirements-lock.txt`。
- 检测：1 fps，人物置信度 0.3，NMS IoU 0.45；Nano／Tiny 输入 416×416，S／M／YOLOv8n 输入 640×640。模型和输入尺寸同时变化，不构成等输入尺寸实验。
- 命中区间前保留 1 秒、后保留 2 秒，再按既有规则合并。双模型的 ±5 秒是高模型补查窗口，与导出前后保留不是同一个参数。
- 总耗时含分析和导出，不含模型下载、转换、镜像构建和首次加载；分析与解码存在流水线重叠，分项 CPU／墙钟时间不可直接相加。
- MiB＝2²⁰ 字节，GiB＝2³⁰ 字节。镜像展开体积与磁盘新增占用不同：镜像层可共享。gzip 体积为完整 `docker image save` 流以 level 6 压缩的测量，不是仓库传输量；测量后未保存大型 tar／gzip。
- 容器峰值取 cgroup `memory.peak`，含 FFmpeg、文件缓存与内核开销；服务 RSS 只统计 Python 进程。完成运行、没有 OOM，与是否触及内存上限分别记录。

模型下载来源、文件大小、SHA-256 及原报告记录的许可字段见 [模型来源表](benchmark-data/model-provenance.csv)。许可字段仅保留历史记录；本档案不替项目确定开源许可证。原始镜像身份与强制资源配置保存在证据包中。

## 3. 真实录像素材

5 段真实录像合计 **4296.746 秒（71.6 分钟）、640 MiB**，3840×2160 H.265，原片带 Opus 音频。V01—V04 为连续录像文件，V05 为另一日录像。输入 SHA-256 与流元数据见 [输入清单](benchmark-data/input-manifest.csv)，没有复制或改写原片。

{table(['视频编号', '容器记录时长（秒）', '1 fps 采样帧数'], sample_table)}

时长按容器／流元数据记录，采样帧数受 `fps=1` 输出舍入影响，不等于直接对每段秒数取整；合计 4296 帧。

## 4. 真实单模型性能和内存

R01A—R01C：五模型、两个资源档位，共十次完整运行，每组一次。不同任务曾在互不重叠的 CPU 集上并行，但仍共享宿主内存、缓存和存储；没有控制冷缓存。以下为探索性单次记录，不是稳定排名或 NAS 吞吐承诺。

{table(['模型', '1 CPU 耗时（分钟）', '2 CPU 耗时（分钟）', '完整镜像（MiB）', 'save gzip（MiB）'], full_table)}

{table(['模型', '容器峰值 1／2 CPU（MiB，含缓存）', '服务 RSS 峰值 1／2 CPU（MiB）', '512 MiB 档触顶事件'], memory_table)}

十组的 OOM／OOM kill 均为 0。S／M 在 512 MiB 档分别发生 510／1953 次 `memory.events.max`，因此不能把该档视为有充足余量。2 CPU 档 Tiny 总耗时短于 Nano，但 Nano 推理耗时更少，单次总耗时受解码与宿主状态影响。

## 5. 检测效果与人工复核

固定每 30 秒抽取 146 张画面，8 张有人、138 张未见人物；五个单模型和两个组合在这些抽查时刻均 TP 8、TN 138、FP 0、FN 0。该网格未覆盖 V01 的短暂人物事件，不能估计整段漏检率。

另复核全部 12 个模型判断不一致的 1 fps 索引；从原文件起点经过 `fps=1` 解码提取对应帧，12 张均可见人物。复核采用宿主 VideoToolbox 解码，性能测试采用容器 CPU 解码，两者用途不同。

{table(['模型／组合', '12 张差异画面检出', '其中漏检', '完整运行有人采样帧', '导出片段数'], detection_table)}

差异画面按模型分歧挑选，有选择偏差。**“Tiny＋M 漏 0 张”只对应这 12 张已复核画面；不是全部原片零漏检，也不是整体准确率、召回率或 mAP。** 未逐帧标注整段录像，未评估人数、婴儿单独检出，也未覆盖夜视、远距离小人物等更多场景。固定抽查的零误报也不是整段零误报结论。

两资源档位对每款单模型的全部人物存在决定和区间一致。V04 的 654—659 采样帧可见被床架遮挡、弯腰的人物：Nano／Tiny／YOLOv8n 漏检，S／M 检出，轻量模型把一个事件切成两段，S／M 保持连续片段。

## 6. 双模型离线回放

先用保存的检测数组计算候选补查窗口；**没有重新推理，没有测量真实双模型耗时**。表中覆盖的是全量 S／M 的模型参考命中，并非人工真值。

{replay_table}

Tiny ±5 秒的 281 帧窗口覆盖本批素材全量 S 的 235 帧和 M 的 237 帧。不能把 6.54% 的高模型调用比例解释为总耗时减少 93.46%，4K 解码与 Tiny 全程推理仍有成本。Nano 回放结果没有对应的新鲜 Nano＋M 实测。

## 7. Tiny＋S、Tiny＋M 重新推理实测

C01／C02 都重新对五段原片运行 Tiny；高模型补查新 Tiny 命中前后各 5 秒，最终人物存在取 Tiny OR 高模型。每视频只完整解码一次，从原图分别缩放两个模型输入，以最多 5 帧前瞻复用画面。没有运动触发、定期抽查或全量高模型第二遍。

{table(['方案（2 CPU）', '总耗时（秒）', '分钟', '有人采样帧', '导出数', 'RSS 峰值（MiB）', '容器峰值（MiB）', '镜像（MiB）'], cascade_table)}

- 两组合均高模型补查 **281／4296 帧（6.54%）**，Tiny 结果和补查索引一致。Tiny＋S 相对 Tiny 补出 7 帧，Tiny＋M 补出 9 帧。
- Tiny＋S 比旧全量 S 单次少耗 54.4%；Tiny＋M 比旧全量 M 单次少耗 74.9%。旧单模型测试曾并行，本轮组合没有与其他模型基准并行，缓存与宿主负载不同，不能当作稳定加速比例。
- Tiny＋M 比 Tiny＋S 多 **73.38 秒（10.6%）**，服务 RSS 增加 **105.4 MiB**；容器峰值 **1021.8 MiB**，接近 1 GiB。两轮内存触顶、OOM／OOM kill、swap 均为 0。
- 新 Tiny 和旧 Tiny 的逐帧检测计数一致，模型分数容差 1e-6；选中窗口内高模型结果与旧单模型一致。
- Tiny＋S 最终命中与旧全量 S 一致，5／5 导出文件字节一致；Tiny＋M 与旧全量 M 一致，5／5 导出文件字节一致。参考输出一致仍不等于真实人物全部被发现。

{table(['组合', 'Tiny 推理累计墙钟（秒）', '高模型推理累计墙钟（秒）', '解码 CPU 时间（秒）'],
       [['Tiny＋S', '466.73', '79.21', '658.65'], ['Tiny＋M', '456.05', '163.15', '645.93']])}

### 7.1 逐视频命中与导出

表格单元为“有人采样帧／导出段数”，单模型取 2 CPU 档，1 CPU 结果一致。

{table(['视频', 'Nano', 'Tiny', 'S', 'M', 'YOLOv8n', 'Tiny＋S', 'Tiny＋M'], by_video)}

### 7.2 补回的具体画面和区间

{table(['视频', '采样帧数', '高模型补查帧数', '补查占比', 'S 相对 Tiny 新增索引', 'M 相对 Tiny 新增索引'],
       [[r['video_id'], r['sampled_frames'], r['reviewed_frames'], f"{r['reviewed_fraction']*100:.2f}%",
         r['s_added_vs_tiny_indices'], r['m_added_vs_tiny_indices']] for r in review_rows])}

Tiny＋S 在 V01 补回 774 帧，在 V04 补回 654—659 帧。Tiny＋M 额外补回 V01 的 763 帧和 V05 的 522 帧：

{table(['视频', '采样帧索引', 'Tiny 分数', 'M 分数', '相对 Tiny＋S'],
       [['V01', 763, '0.049437', '0.492920', '新增人物命中'], ['V05', 522, '0.062013', '0.582245', '新增人物命中']])}

以下是请求导出区间，单位为相对各原文件起点的秒，不是最终复制文件的精确时长。

{table(['视频', '组合', '请求区间（秒）'], interval_table)}

两组合均导出五段。V01 请求边界从 [763,777] 改为 [762,777]，V05 中间片段从 [461,523] 改为 [461,524]，其余不变。关键帧流复制可能扩大实际区间，因此采样边界变化未必使最终文件字节变化。

## 8. 合成素材资源验证与短片预检

S01 使用 240 秒 1080p／25 fps 素材：H.264 120 秒、H.265 60 秒、无人合成画面 H.264 60 秒。各模型／档位重复三次，共 18 次；总耗时为中位数，峰值为三次最大值。公开图片与重复合成画面只验证处理流程、资源和重复性，不纳入真实效果选型。

{table(['模型', '输入', '资源档位', '镜像 MiB', 'gzip MiB', '空闲 RSS MiB', '容器峰值 MiB', '耗时中位数秒', '录像秒／耗时秒'], synthetic_table)}

18 次无 OOM，分析决定一致，216 个导出文件的元数据和首帧校验通过。未对全部导出逐帧完整解码。S00 为此前单次预检；P01／P02 只处理五段真实录像的开头小片段，不能代表全量速度或效果：

{table(['实验', '模型', '档位', '处理录像秒', '耗时秒', '导出数', '触顶事件', 'OOM'], pilots)}

## 9. 验证范围与已知限制

- 原片与权重 SHA-256、镜像身份、强制 CPU／内存限制、完整采样覆盖、区间合并和导出清单都有历史核验记录。
- 真实单模型十组 56 个导出元数据和首帧校验通过；两轮组合各五段同样通过。不是逐帧完整解码检查。
- 基准导出只复制视频流，不含音频，采用 `_benchmarkNNN` 临时命名，实际时长受关键帧边界影响。正式产品的实际起止时间命名、摄像头／开始日期归档、音频保留和跨日检索尚未实现。
- Tiny 完全漏掉的独立事件不会触发邻近补查。周期性 M 抽查和运动触发均未包含在任何已测组合中。
- 测试主机与目标 i5-3210M（2 核 4 线程、8 GB DDR3）不同；Mac 限 CPU 和内存不能模拟旧 Intel NAS 的速度或验证其指令兼容性。
- 没有同条件 Go 原型对照，不能宣传 Python 比 Go 更省资源。采用 Python 的依据是已有可运行原型与当前测试证据。

## 10. 可用于开源介绍的表述

推荐连同条件使用以下表述：

> 在 Apple M2 的原生 ARM64 Docker、2 CPU／1 GiB 限制下，对五段合计 71.6 分钟的 4K H.265 录像，以每秒一帧执行 Tiny 初检和 M 邻近补查，单次分析及导出耗时 12.75 分钟。M 补查 6.54% 的采样帧；最终人物存在结果及五段导出与本批素材的全量 M 参考运行一致。在十二张已人工复核的模型分歧画面中，Tiny＋M 均检出人物。

比较 Tiny＋S 时，可写“同批素材的单次记录增加约 10.6% 耗时，补回两张已标注漏检画面”。比较全量 M 时，要同时写明单次测量、宿主负载与缓存未受控。

不使用“所有录像零漏检／100% 准确率”“只需 1 GiB 即可稳定运行正式产品”“旧 NAS 保证 5.6 倍实时”“性能稳定提高四倍”“减少 93% 总耗时”等超出证据的表述。本档案提供测试证据，项目仍处于开发前验证阶段。

## 11. 开发建议与尚未实测的变更

优先开发 Tiny＋M 智能筛查，另提供按 1 fps 全量 M 的精细筛查。新增稀疏 M 独立抽查暂定每 10 秒一次、可配置，命中后扩展 ±5 秒并复用结果；规则须在实现中验证，短于间隔的事件仍可能漏掉。现有 12.75 分钟、281 帧补查数字不适用于加入兜底后的新规则。

正式部署建议一个活动分析任务、2 CPU、2 GiB 内存预算，以对 1021.8 MiB 的实测峰值留余量。2 GiB 档没有测试，这是工程预算建议。

第一阶段做通“选择录像→持久入队→检测→正式导出→网页查看→重启恢复”；之后接入写入稳定性检查、自动扫描、失败重试及工作台／人物片段／来源与规则页面。技术方向为 Python＋FastAPI＋ONNX Runtime＋FFmpeg＋SQLite。NAS 验收放在可用版本之后。

## 12. 复用、复验与清理后恢复

本档案不重新运行推理。生成脚本只读取已有证据，可在完整本地结果仍保留时重新生成：

```sh
python3 benchmarks/consolidate_reports.py
```

开源使用者可以读取公开 CSV／JSON 和证据包；复现实测需自行准备匹配 SHA-256 的原片、对应架构的 FFmpeg 与权重。私人真实录像未随本档案发布，没有原片时不能复现同一批检测数值。

缓存清理后原始报告和标签仍保留；完全相同的视频通过硬链接共享一份数据，原输出路径保持可读，本地媒体索引记录对应关系。历史校验结果保持不变，但旧校验脚本检查历史镜像 ID，废弃镜像删除后其镜像检查不能原样重跑。需要时重建测试镜像并生成新的运行身份；不能用重建镜像 ID 冒充历史身份。

以下命令会重新测量，请使用新的结果目录，避免覆盖历史报告。`INPUT_DIR` 指向自行准备的输入目录，CPU 集应按宿主实际可用值设置：

```sh
docker build -t personcut-nas-bench:real-runtime -f benchmarks/Dockerfile benchmarks
python3 benchmarks/run_real.py --input-dir "$INPUT_DIR" --manifest benchmarks/real-manifest.json --result-dir benchmarks/results/new-real-run
python3 benchmarks/run_cascade.py --input-dir "$INPUT_DIR" --result-dir benchmarks/results/new-cascade-s --cpuset-cpus 2,3
python3 benchmarks/run_cascade.py --input-dir "$INPUT_DIR" --result-dir benchmarks/results/new-cascade-m --cpuset-cpus 2,3 --high-model yolox-m
```

后续对比须记录硬件／架构、依赖、输入与模型哈希、采样和阈值、资源限制、并发／缓存条件、重复次数、总耗时、容器峰值、触顶／OOM、人工标签范围及导出差异。新增兜底规则、模型或素材使用新实验索引，不改写本轮历史表格。
'''
    cleanup_path = ROOT / 'benchmarks/maintenance/20261227/cleanup-result.json'
    if cleanup_path.is_file():
        cleanup = read(cleanup_path)
        public_cleanup = {k: cleanup[k] for k in [
            'video_paths_preserved', 'distinct_video_inodes', 'duplicate_content_bytes_removed',
            'images_removed', 'cache_records_removed', 'cache_records_remaining_targets',
            'untargeted_images_preserved', 'all_container_identities_and_statuses_preserved',
            'all_volume_names_preserved', 'untargeted_cache_records_preserved',
            'all_original_evidence_hashes_preserved', 'all_video_hashes_preserved']}
        public_cleanup['scope'] = 'Project-local duplicate video data, bytecode, and explicitly identified Docker artifacts.'
        write_json(OUT / 'cleanup-summary.json', public_cleanup)
        doc += f'''
## 13. 本轮存储维护记录

报告、日志、逐帧数据、标签与原始私人录像保留。{cleanup['video_paths_preserved']} 个测试导出路径通过硬链接共享 {cleanup['distinct_video_inodes']} 份独立视频数据，去除 {cleanup['duplicate_content_bytes_removed']/MIB:.2f} MiB 的重复内容；所有视频内容哈希保持一致。这里统计冗余文件内容，不是整个宿主磁盘可用空间的增量测量。

已按确认的项目身份删除 {cleanup['images_removed']} 个废弃测试镜像和 {cleanup['cache_records_removed']} 条指定构建缓存，并清理项目内 Python 字节码。保留 Tiny＋M 镜像、真实测试运行底座、模型和工具；没有使用全局清理，没有删除其他项目的镜像、容器、数据卷或缓存。未选中的镜像、全部容器身份与状态、卷名称及缓存 ID 已核对保持不变。

公开结果见 [维护摘要](benchmark-data/cleanup-summary.json)；精确命令、目标 ID、前后库存和硬链接对应关系保存在本地 `benchmarks/maintenance/20261227/`，该目录不进入 Git。历史测试数值和核验记录不因存储维护而改写。
'''
    (ROOT / 'docs/benchmark-report.md').write_text(doc)
    # The archive is independently checked before any cleanup can begin.
    with zipfile.ZipFile(OUT / 'evidence.zip') as archive:
        assert archive.testzip() is None
        for item in hashes:
            assert hashlib.sha256(archive.read(item['path'])).hexdigest() == item['archived_sha256']
    assert len(all_runs) == 34, len(all_runs)
    assert len(real_rows) == 10 and len(cascade_rows) == 2 and len(audit_rows) == 14
    print(json.dumps({'document': 'docs/benchmark-report.md', 'independent_runs': len(all_runs),
        'model_profile_groups': len(summaries), 'evidence_files': len(hashes),
        'archive_bytes': (OUT / 'evidence.zip').stat().st_size}, ensure_ascii=False))


if __name__ == '__main__':
    main()
