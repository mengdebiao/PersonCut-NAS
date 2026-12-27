#!/usr/bin/env python3
"""Render the verified Tiny+M / Tiny+S comparison with explicit label scope."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('result_dir', type=Path)
    args = parser.parse_args()
    root = args.result_dir.resolve()
    report = json.loads((root / 'report.json').read_text())
    verification = json.loads((root / 'verification.json').read_text())
    comparison = json.loads((root / 'comparison.json').read_text())
    assert report['all_profiles_passed'] and verification['presence_union_and_segments_verified']
    entry = report['results'][0]
    run = entry['runs'][0]
    pair, reference = comparison['combinations'], comparison['full_m_reference']
    performance = comparison['performance']
    m_audit = comparison['audit']['tiny_m']['targeted_disagreements']
    s_audit = comparison['audit']['tiny_s']['targeted_disagreements']
    delta = performance['tiny_m_minus_tiny_s_wall_seconds']
    lines = ['# Tiny＋M 与 Tiny＋S：真实录像实测对比', '',
             f'同一批 5 段录像已完整重新运行 Tiny＋M。M 补查 '
             f'**{pair["reviewed_frames"]}／{pair["frames"]} 帧（{comparison["reviewed_fraction"] * 100:.2f}%）**。'
             f'相对上一轮 Tiny＋S，多命中 **{pair["added_frames"]} 帧**，少命中 {pair["missing_frames"]} 帧。', '',
             f'在已人工复核的 {m_audit["frames"]} 张差异画面里，Tiny＋S 漏 {s_audit["fn"]} 帧，'
             f'Tiny＋M 漏 **{m_audit["fn"]} 帧**。这不是全部录像的逐帧漏检总数，原片没有完整真值标注。', '',
             '## 两个组合的实际结果', '',
             '| 组合 | 总耗时（分钟） | 有人采样帧 | 导出段数 | 12 张差异画面漏检 | 服务峰值 RSS（MiB） | 容器峰值含缓存（MiB） |',
             '|---|---:|---:|---:|---:|---:|---:|']
    for name, key in [('Tiny＋S', 'tiny_s'), ('Tiny＋M', 'tiny_m')]:
        metrics = performance[key]
        data = comparison['audit'][key]['targeted_disagreements']
        lines.append(f'| {name} | {metrics["median_wall_seconds"] / 60:.2f} | '
                     f'{metrics["person_frames_each_run"][0]} | {metrics["export_count_each_run"][0]} | '
                     f'{data["fn"]} | {metrics["service_peak_rss_bytes"] / 1048576:.1f} | '
                     f'{metrics["container_peak_bytes_including_cache"] / 1048576:.1f} |')
    lines += ['', f'Tiny＋M 相对 Tiny＋S 的耗时差为 {delta:+.2f} 秒，'
              f'耗时比 {performance["tiny_m_wall_ratio_vs_tiny_s"]:.3f}。'
              '两次都完整处理 71.6 分钟录像，包含分析与导出，不含构建和模型启动。'
              '同样的 CPU 配额下，宿主负载和缓存仍有差异，不能把单次比例当作稳定加速保证。', '',
              '## 补回的帧与片段边界', '',
              '| 视频 | Tiny＋S 有人帧 | Tiny＋M 有人帧 | M 补查帧 | 相对 Tiny＋S 新增帧索引 |',
              '|---|---:|---:|---:|---|']
    actual = {s['sample']: s for s in run['samples']}
    for i, sample in enumerate(pair['samples'], 1):
        lines.append(f'| {i} | {sample["tiny_s_positive_frames"]} | {sample["tiny_m_positive_frames"]} | '
                     f'{sample["reviewed_frames"]} | {sample["added_vs_tiny_s"]} |')
    lines += ['', '新增帧的本轮模型分数（阈值 0.3）：', '']
    for i, sample in enumerate(pair['samples'], 1):
        for index in sample['added_vs_tiny_s']:
            frame = int(index)
            data = actual[sample['sample']]
            lines.append(f'- 视频 {i}，采样帧索引 {frame}：Tiny '
                         f'{data["tiny"]["frame_scores"][frame]:.6f}，M '
                         f'{data["m_review"]["frame_scores"][frame]:.6f}。')
    lines += ['', '各视频的导出请求区间（秒）：', '']
    for i, sample in enumerate(pair['samples'], 1):
        lines.append(f'- 视频 {i} `{sample["sample"]}`：Tiny＋S '
                     f'{sample["tiny_s_segments"]}；Tiny＋M {sample["tiny_m_segments"]}。')
    lines += ['', '## 与旧全量 M 核对', '',
              f'Tiny＋M 最终命中 {reference["final_positive_frames"]} 个有人采样帧，'
              f'相对本轮 Tiny 补出 {reference["added_vs_fresh_tiny"]} 帧。'
              f'相对旧全量 M，缺少 {reference["missing_vs_old_m"]} 帧、额外 {reference["extra_vs_old_m"]} 帧。'
              f'旧 M 的命中中，有 {reference["old_m_hits_outside_candidates"]} 帧位于本轮补查窗口之外。', '',
              f'本轮 Tiny 与旧 Tiny、所选 M 与旧全量 M 的检测计数和分数差异：'
              f'`{json.dumps(reference["prediction_mismatches"], ensure_ascii=False)}`。分数容差 1e-6。', '',
              f'{reference["exports_byte_identical_to_old_m"]}／'
              f'{performance["tiny_m"]["export_count_each_run"][0]} 个导出文件与旧全量 M 字节一致。', '',
              f'旧全量 M 耗时 {performance["old_full_m"]["median_wall_seconds"] / 60:.2f} 分钟；'
              f'本轮 Tiny＋M 为 {run["wall_seconds"] / 60:.2f} 分钟。'
              '旧全量模型基准曾与其他基准在不同 CPU 集上并行，时间比较只作为本批素材的探索记录。', '',
              '## 条件、资源与验证', '',
              '- 5 段原始 3840×2160 H.265，4296.746 秒、640 MiB；原片和权重哈希与旧对照一致。',
              '- Mac 原生 ARM64 Docker，2 CPU／1 GiB、CPU 集 2,3、禁用 swap。每个组合完整运行一次。',
              '- Tiny 416×416、S/M 640×640，1 fps、人物置信度 0.3、NMS IoU 0.45。',
              '- Tiny 命中前后各 5 秒补查，人物存在取 Tiny OR M；两轮 Tiny 检测结果和补查索引已核对一致。',
              '- 每视频一次完整 CPU 解码；两种输入分别从原图缩放，前瞻窗口保持不变。',
              '- 没有运动触发、定期兜底或全量 M 第二遍。',
              f'- 本轮 Tiny ONNX 调用累计 {performance["tiny_inference_wall_seconds"]:.2f} 秒，'
              f'M 补查累计 {performance["m_review_inference_wall_seconds"]:.2f} 秒；'
              f'解码 CPU 时间 {run["decoder_cpu_seconds"]:.2f} 秒。解码与推理有重叠，不能直接相加。',
              f'- 双模型完整镜像 {entry["image_uncompressed_bytes"] / 1048576:.1f} MiB。'
              f'容器触顶事件 memory.events.max={run["after"]["memory.events"]["max"]}，'
              'OOM／OOM kill 为 0，swap 为 0。',
              '- 全部 4296 帧、独立重算补查窗口、人物存在合并、模型身份和镜像内文件哈希已核验。',
              f'- {verification["exports_metadata_and_first_frame_verified"]} 个导出片段元数据、清单和首帧解码通过，测试容器已移除。', '',
              '## 人工标签与局限', '',
              '| 标签集 | Tiny＋S TP／TN／FP／FN | Tiny＋M TP／TN／FP／FN |',
              '|---|---|---|']
    for name, key in [('每 30 秒固定抽查（146 帧）', 'fixed_grid'), ('旧模型分歧画面（12 帧）', 'targeted_disagreements')]:
        values = []
        for model in ('tiny_s', 'tiny_m'):
            data = comparison['audit'][model][key]
            values.append('／'.join(str(data[n]) for n in ('tp', 'tn', 'fp', 'fn')))
        lines.append(f'| {name} | {values[0]} | {values[1]} |')
    lines += ['', '差异画面按旧模型分歧挑选，有选择偏差；固定抽查较稀疏且定位画面可能有边界差异。'
              '两组标签均不能估算整段召回率。与旧 M 参考输出一致也不能证明所有真实人物都检出。', '',
              'Tiny 完全漏掉的独立事件仍不会触发 M 补查；本轮没有验证这类事件的兜底机制。'
              'Mac 的时间与内存数据不代表 i5-3210M NAS 的硬件表现。', '',
              '基准导出仍只复制视频流，不含音频；实际时长受关键帧影响，仍用 _benchmarkNNN 临时命名。'
              '未逐帧完整解码所有导出，也未实现正式产品的命名、归档和任务持久化。', '',
              '[原始实测](report.json) · [组合及全量 M 对照](comparison.json) · [逐帧 CSV](frames.csv) · [独立核验](verification.json)', '',
              '[预检测试](pipeline-tests.json) · [核验与对比测试](verification-tests.json)', '',
              '复验与报告生成：', '', '```sh',
              f'python3 benchmarks/verify_cascade_m.py {root.relative_to(Path.cwd())}/report.json',
              f'python3 benchmarks/summarize_cascade_m.py {root.relative_to(Path.cwd())}', '```', '']
    path = root / 'report.md'
    path.write_text('\n'.join(lines))
    print(path)


if __name__ == '__main__':
    main()
