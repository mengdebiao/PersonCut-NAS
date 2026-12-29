# 音频模型比较

2026-12-29，接续短促哭声漏检修复，比较现有 YAMNet 与 EfficientAT 的 MN10、DyMN10、DyMN20。替代模型测试允许 2 核 / 4 GiB，无 swap；YAMNet 对照限制为 2 核 / 2 GiB。

**本轮建议：保留修复后的 YAMNet。** 所有候选都能在 2 核 / 4 GiB 下运行，最大候选的容器峰值约 556 MiB，内存没有成为本次测试的瓶颈。现有模型已在正式重新筛查中保留四段哭声事件；候选仍需要独立标注和校准来证明替换收益。

## 实测结果

同一段完整音轨，采用现有默认置信度 0.3 时：

| 模型 | 四个关注位置的覆盖 | 推理耗时 | 进程峰值 RSS | 容器峰值内存 |
| --- | ---: | ---: | ---: | ---: |
| YAMNet | 4/4 | 1.37 秒 | 94 MiB | 79 MiB |
| EfficientAT MN10 | 0/4 | 32.76 秒 | 160 MiB | 236 MiB |
| EfficientAT DyMN10 | 2/4 | 108.11 秒 | 203 MiB | 305 MiB |
| EfficientAT DyMN20 | 3/4 | 199.50 秒 | 341 MiB | 556 MiB |

RSS 和容器内存来自不同统计口径，不能相加。推理阶段的定义和测试次数见下文。不同模型的分数尺度不同，这张表说明直接套用现有参数的行为，不能据此给模型准确率排名。

单独降低候选阈值到 0.1，DyMN10 和 DyMN20 均覆盖四个关注位置，分别得到六个和五个区间，覆盖约 77 秒和 83 秒；YAMNet 当前四个区间覆盖约 7.5 秒。新增和较长的区间尚未独立标注，不能当作已经确认的误报，也不能当作已证明的检出收益。MN10 在 0.1 下仍只覆盖其中两个位置。

在同一批公开样本上分别扫描阈值，以下参数均能触发全部 20 条哭声录音，且未触发 33 条其他标签录音：

| 模型 | 示例校准阈值 | 哭声样本触发 | 其他标签样本触发 |
| --- | ---: | ---: | ---: |
| YAMNet | 0.075 | 20/20 | 0/33 |
| MN10 | 0.01 | 20/20 | 0/33 |
| DyMN10 | 0.03 | 20/20 | 0/33 |
| DyMN20 | 0.03 | 20/20 | 0/33 |

这些阈值来自同一批小规模校准样本，没有独立测试集；本轮没有把它们应用到生产配置。当前 YAMNet 默认 0.3 在这批公开样本中触发 19/20，原片四个关注位置均被保留。公开数据与原片的综合结果尚未证明某个候选值得替换。

正式任务已完成，原片哈希未变，当前生成一份同时带人物和哭声标签的 MP4。现有修复的 203 项后端测试和 138 个子测试再次通过，无跳过；Ruff 和 JavaScript 语法检查通过。新导出脚本实际复现了 MN10，三个候选均通过原始 PyTorch 推理对照。

## 模型定位与来源

YAMNet 是 Google 发布的通用声音分类模型，TensorFlow 官方仍提供使用它做音频迁移学习的教程，适合作为成熟的轻量基线。它识别 521 类声音，包含婴儿哭声，并非婴儿哭声专用模型。本项目使用校验哈希固定的 TFLite 版本。

EfficientAT 提供从 Transformer 蒸馏的轻量 CNN。官方整体 AudioSet 指标较高，但整类指标不能代替婴儿哭声检出率，且不能直接套用 YAMNet 的阈值和短窗口配置。本轮使用官方权重，源码固定在提交 `a425fdce92572e602a1d5634799bd9f1f2efa806`，每个权重和导出文件记录 SHA-256。

- [YAMNet 官方实现](https://github.com/tensorflow/models/tree/master/research/audioset/yamnet)
- [TensorFlow 官方音频迁移学习教程](https://www.tensorflow.org/tutorials/audio/transfer_learning_audio)
- [EfficientAT 官方实现和权重说明](https://github.com/fschmid56/EfficientAT/tree/a425fdce92572e602a1d5634799bd9f1f2efa806)

## 测试方法

公开样本沿用前一轮的素材和哈希：20 条标注为婴儿哭声，33 条其他类别，两条音源有争议的录音独立列出。三条 Wikimedia 尖叫样本本次下载返回 HTTP 403，未计入任何模型的比较。因此本次所有模型比较同一批 55 条录音，不能直接与前一轮的 58 条总数混用。

YAMNet 使用约 0.975 秒窗口，EfficientAT 使用 5 秒窗口，均每 0.24 秒推进。公开样本以窗口最高分比较阈值；摄像头事件采用现有覆盖时长、低分延续和短暂停顿规则。5 秒窗口会降低事件边界的精度。先前试用 MN10 的 2 秒窗口时出现大量异常高分，官方 PyTorch 推理同样复现，因此采用 5 秒窗口继续比较，没有据此认定模型本身无效。

EfficientAT 的前端使用官方 Kaldi mel 滤波器和 Hann 窗。PyTorch 2.9.1、torchaudio 2.9.1、torchvision 0.24.1、ONNX 1.20.0 仅用于隔离导出，实际比较使用生产镜像已有的 ONNX Runtime CPU。推理前验证原始 PyTorch 与导出结果，覆盖随机信号、真实哭声、雨声、说话和静音；误差必须小于 0.0001。DyMN 导出固定 5 秒输入，MN 使用动态输入。

摄像头对照分析完整的约 323.96 秒音轨，使用此前关注的约 2:21、2:37、5:00、5:20 四个位置检查覆盖。原片 SHA-256 与修复前一致。私有原片、音频和身份信息不进入公开记录。

推理耗时从预解码 PCM 开始，包含特征提取和模型推理，不包含音轨解码、模型加载、画面检测和导出。YAMNet 测三次，替代模型各测一次。这些是 Apple Silicon 上的 Docker Desktop 测量，不能用作所有 NAS 的吞吐量保证，也不是全应用内存峰值。

## 复现

公开素材清单、逐条分数、阈值扫描、资源限制和权重哈希见 [机器可读记录](../validation/audio-model-comparison.json)。准备同名的 32 kHz 单声道 float32 PCM（文件名追加 `.f32`）和 16 kHz PCM MOV（追加 `.mov`），将素材清单保存为 `manifest.json`。私有摄像头音轨为可选输入，不需要它即可复现公开样本比较。

将固定提交的 EfficientAT 源码和官方权重放在外部目录，权重位于源码的 `resources/`，在临时 Python 环境安装上文导出依赖，然后执行：

```sh
python scripts/export_audio_models.py --source /path/to/EfficientAT --output /path/to/artifacts --fixtures /path/to/fixtures
python scripts/benchmark_audio_models.py --artifacts /path/to/artifacts --fixtures /path/to/fixtures --model dymn20_as --output /path/to/result.json
```

比较命令须在装有生产依赖和 FFmpeg 的隔离容器中执行，挂载项目只读，CPU 配额为 2，内存上限为 4 GiB，swap 为 0，模型推理线程为 1。导出依赖和候选模型不加入生产镜像。
