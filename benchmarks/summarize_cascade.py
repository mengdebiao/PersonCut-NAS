#!/usr/bin/env python3
"""Render verified cascade measurements and their limits for human review."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('result_dir', type=Path)
    args = parser.parse_args()
    root = args.result_dir.resolve()
    report = json.loads((root / 'report.json').read_text())
    comparison = json.loads((root / 'comparison.json').read_text())
    verification = json.loads((root / 'verification.json').read_text())
    assert report['all_profiles_passed'] and verification['presence_union_and_segments_verified']
    entry = report['results'][0]
    run = entry['runs'][0]
    performance = comparison['performance']
    tiny, high, cascade = (performance[k] for k in ('previous_tiny', 'previous_s', 'fresh_cascade'))
    saved = (1 - performance['wall_ratio_vs_previous_s']) * 100
    lines = [
        '# Tiny 初检＋S 补查：真实录像实测', '',
        f'5 个原始视频已全部重新运行 Tiny，S 按新 Tiny 命中前后各 5 秒补查。'
        f'最终检出 **{comparison["final_positive_frames"]} 个有人采样帧、导出 {comparison["final_exports"]} 段**，'
        f'比本轮 Tiny 多补出 {comparison["added_vs_fresh_tiny"]} 帧；'
        f'相对之前全量 S，缺少 {comparison["missing_vs_previous_s"]} 帧、额外 {comparison["extra_vs_previous_s"]} 帧。', '',
        f'本轮总耗时 **{run["wall_seconds"] / 60:.2f} 分钟**。相比旧 S 的 '
        f'{high["median_wall_seconds"] / 60:.2f} 分钟，单次记录耗时减少 **{saved:.1f}%**。'
        '新旧测试的宿主负载和缓存未严格控制，因此这个比例是本批录像的实测对照，不是稳定加速保证。', '',
        '## 条件与规则', '',
        '- 原片与上一轮相同：5 段 3840×2160 H.265，共 4296.746 秒（71.6 分钟）、640 MiB。',
        '- Mac 原生 ARM64 Docker、CPU 推理；2 CPU、1 GiB、CPU 集 2,3、禁用 swap；每组完整运行一次。',
        '- 1 fps、人物置信度 0.3、NMS IoU 0.45；Tiny 输入 416×416，S 输入 640×640，与单模型对照一致。',
        '- 只有距离 Tiny 命中不超过 5 秒的采样帧调用 S；没有运动触发、定期兜底或全量 S 第二遍。',
        '- 最终人物存在判定为 Tiny OR S。计数字段只是存在判定的辅助值，不用于合并人数。',
        '- Tiny 先处理每帧，S 通过最多 5 帧前瞻得到与全视频 Tiny 初检后补查相同的范围。',
        '- 每个视频只做一次完整 CPU 解码，同时从原图分别缩放 Tiny 和 S 输入；S 输入不由 Tiny 图像放大。',
        '- 命中保留前 1 秒、后 2 秒，按原有规则合并；本轮没有改动导出规则。', '',
        '## 性能与资源', '',
        '| 方案 | 总耗时（分钟） | 服务峰值 RSS（MiB） | 容器峰值含缓存（MiB） | 有人采样帧 | 导出段数 |',
        '|---|---:|---:|---:|---:|---:|',
    ]
    for name, metrics in [('旧 Tiny 全量', tiny), ('旧 S 全量', high), ('本轮 Tiny＋S', cascade)]:
        lines.append(f'| {name} | {metrics["median_wall_seconds"] / 60:.2f} | '
                     f'{metrics["service_peak_rss_bytes"] / 1048576:.1f} | '
                     f'{metrics["container_peak_bytes_including_cache"] / 1048576:.1f} | '
                     f'{metrics["person_frames_each_run"][0]} | {metrics["export_count_each_run"][0]} |')
    lines += ['', f'S 实际补查 **{comparison["reviewed_frames"]}／{comparison["frames"]} 帧（'
              f'{comparison["reviewed_fraction"] * 100:.2f}%）**。'
              f'Tiny 的 ONNX 调用累计 {performance["tiny_inference_wall_seconds"]:.2f} 秒，'
              f'S 补查累计 {performance["s_review_inference_wall_seconds"]:.2f} 秒；'
              f'FFmpeg 解码 CPU 时间 {run["decoder_cpu_seconds"]:.2f} 秒。'
              '解码和推理有流水线重叠，这些时间不能直接相加得出总耗时。', '',
              f'双模型完整镜像 {entry["image_uncompressed_bytes"] / 1048576:.1f} MiB。'
              f'容器 memory.events.max={run["after"]["memory.events"]["max"]}，'
              'OOM／OOM kill 均为 0；两个模型同时驻留，服务 RSS 要单独权衡。', '',
              '新旧均为完整单次运行。旧单模型测试曾与其他基准在不同 CPU 集上并行，'
              '本轮没有其他模型基准并行；CPU 配额相同，缓存与宿主竞争仍有差异。'
              'Mac 数据不能直接换算为 i5-3210M NAS 的处理速度。', '',
              '## 检测与片段', '',
              '| 视频编号 | 旧 Tiny 有人帧 | 本轮 Tiny 有人帧 | 旧 S 有人帧 | 双模型有人帧 | S 补查帧 | 旧 Tiny／旧 S／双模型段数 |',
              '|---|---:|---:|---:|---:|---:|---:|']
    for i, sample in enumerate(comparison['samples'], 1):
        lines.append(f'| {i} | {sample["previous_tiny_positive_frames"]} | {sample["fresh_tiny_positive_frames"]} | '
                     f'{sample["previous_s_positive_frames"]} | {sample["final_positive_frames"]} | '
                     f'{sample["reviewed_frames"]} | {len(sample["previous_tiny_segments"])}／'
                     f'{len(sample["previous_s_segments"])}／{sample["final_exports"]} |')
    lines += ['', '逐视频补出帧和保留区间：', '']
    for i, sample in enumerate(comparison['samples'], 1):
        lines.append(f'- 视频 {i} `{sample["sample"]}`：补出帧 {sample["added_vs_fresh_tiny"]}；'
                     f'最终区间 {sample["final_segments"]} 秒。')
    lines += ['', f'本轮 Tiny 与旧 Tiny、补查 S 与旧 S 的逐帧差异计数：'
              f'`{json.dumps(comparison["prediction_mismatches"], ensure_ascii=False)}`。'
              '分数比较容差为 1e-6，检测计数比较要求完全相等。', '',
              f'与旧 S 对应片段逐文件比较 SHA-256：{comparison["exports_byte_identical_to_previous_s"]}／'
              f'{comparison["final_exports"]} 个导出文件字节一致。', '',
              '## 既有画面标签复核', '',
              '沿用上一轮已查看并保存哈希的画面标签，重新对照本轮结果。', '',
              '| 标签集 | 帧数 | 双模型 TP | TN | FP | FN |',
              '|---|---:|---:|---:|---:|---:|']
    for name, key in [('每 30 秒固定抽查', 'fixed_grid'), ('模型分歧画面', 'targeted_disagreements')]:
        data = comparison['audit'][key]
        lines.append(f'| {name} | {data["frames"]} | {data["tp"]} | {data["tn"]} | {data["fp"]} | {data["fn"]} |')
    lines += ['', '固定抽查是稀疏检查，快速定位画面在边界处可能与 fps=1 采样不同。'
              '分歧画面按旧模型差异挑选，有选择偏差。以上均不能估算整段召回率。', '',
              '与全量 S 一致只代表覆盖了这一批 S 的参考输出。Tiny 若完全漏掉一个独立事件，'
              '该事件附近不会触发 S；S 本身也存在漏检。这轮没有验证新的兜底规则。', '',
              '## 核验与证据', '',
              f'- 8 项解码／窗口测试通过；核验器的 6 项有效数据与错误数据测试通过。',
              '- 原片、两模型权重、运行镜像身份和镜像内文件哈希一致；全部 5 个视频共 4296 帧已处理。',
              '- 补查帧从本轮 Tiny 命中独立重算，Tiny OR S、保留区间和导出清单一致。',
              f'- {verification["exports_metadata_and_first_frame_verified"]} 个导出片段的元数据和首帧解码验证通过，测试容器已移除。',
              '- 导出仍是视频流复制，不含音频，关键帧边界可能扩大实际时长；仍采用 _benchmarkNNN 临时命名。',
              '- 未对导出逐帧全量解码，未逐帧标注所有原片，未做 NAS 测试。', '',
              '[完整实测](report.json) · [逐帧对照](frames.csv) · [统计与标签对照](comparison.json) · [独立校验](verification.json)', '',
              '[窗口与解码测试记录](pipeline-tests.json) · [核验器测试记录](verification-tests.json)', '',
              '复验与报告生成：', '', '```sh',
              f'python3 benchmarks/verify_cascade.py {root.relative_to(Path.cwd())}/report.json',
              f'python3 benchmarks/summarize_cascade.py {root.relative_to(Path.cwd())}', '```', '']
    path = root / 'report.md'
    path.write_text('\n'.join(lines))
    print(path)


if __name__ == '__main__':
    main()
