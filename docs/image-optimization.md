# 镜像体积优化

0.0.4 在保留全部识别模型、CPU 推理和媒体处理能力的前提下精简生产镜像。模型、采样规则、识别阈值、线程设置、编码参数和业务代码均保持原样；应用版本号更新为 0.0.4。

## 实测大小

以下为原生 Linux 环境中生产镜像的展开大小，使用 2 CPU / 2 GiB / 无额外 swap 验证。MiB 是 1024² 字节，部分 NAS 界面会将此单位显示为 MB。

| 平台 | 0.0.3 | 0.0.4 | 减少 |
| --- | --- | --- | --- |
| AMD64（Intel / AMD） | 500.4 MiB | 440.7 MiB | 59.7 MiB，11.9% |
| ARM64 | 496.1 MiB | 440.1 MiB | 56.1 MiB，11.3% |

两个平台各自通过 180 项测试、133 项子测试，无跳过；四类任务的处理耗时差异均不超过 0.5%，检测结果、导出视频和实际运行内容全部一致；启动耗时及内存对照也通过。该优化保留原运行实现，测试数值用于确认体积变化没有带来可观察的性能退步。

发布镜像的标准 gzip 压缩层总大小：AMD64 从 253.5 MiB 降到 233.6 MiB，ARM64 从 246.5 MiB 降到 227.7 MiB。镜像 `0.0.4` 的多架构索引摘要为 `sha256:66254dbeff3119624edb96957cc072aee0441f5d70b1f405d86b6ccaa79afd10`，已验证可匿名拉取，两个架构的源码版本均为 `3493197aa467396b7365a4ad2ba3c75220f4a6d5`。

## 精简范围

原镜像已经使用 Python slim、多阶段构建、FFmpeg 功能裁剪，以及无缓存安装。编译工具、开发测试依赖和运行数据不进入生产阶段，因此本次从推理依赖中清理产品运行不使用的内容：

| 内容 | 处理 |
| --- | --- |
| NumPy 自带测试及类型声明、头文件等开发材料 | 不复制到生产镜像；保留运行源码、字节码和动态库 |
| ONNX Runtime 模型转换、量化、Transformer 开发工具 | 不复制到生产镜像；应用仍直接加载预置 ONNX 模型 |
| LiteRT AOT、开发工具及 WebGPU 加速库 | 不复制到生产镜像；保留当前使用的 CPU 解释器及其依赖 |
| SQLite 非运行调试段 | 编译后使用 `strip --strip-debug` 去除，保留运行段和动态符号 |
| 镜像传输层 | 使用标准 gzip 的最高压缩级别发布；不改变容器内文件 |

保留三个检测模型、Python 源码和运行字节码、所有实际加载的动态库、FFmpeg/FFprobe、第三方许可证及 FFmpeg 对应源码。不会在启动时重新下载模型或解压自定义模型包。基础镜像已有的 pip 保留，不重复复制。

清理逻辑在 [compact_python.py](../scripts/compact_python.py) 中，作用于构建阶段；运行时不执行该脚本。生产镜像保持非 root、只读根文件系统和原来的容器资源限制。

## 功能与性能验证

完整测试在 2 CPU、2 GiB、无额外 swap 的隔离容器中执行，包括实际 ONNX / LiteRT 推理、媒体解码导出、持久队列、数据库、登录、筛选与清理规则。公开狗、车辆、自行车图片和哭声样本经 SHA-256 校验后生成 12 秒 1080p 视频，不使用私人录像。

性能对比按每种任务的 `旧、新、新、旧` 顺序交替执行，避免整组先测旧镜像、后测新镜像带来的缓存和机器负载偏差。每组重复三次，任务首轮作为模型冷启动，随后各轮参与正常处理耗时的中位数。每个镜像单独测量二十次应用进程启动，并核对容器实际 CPU、内存和交换空间上限。

覆盖默认人物智能筛查、人物/交通工具/动物智能筛查、精细筛查及人物/哭声联合筛查。要求各次检测区间、目标时间、哭声事件和 MP4 文件 SHA-256 完全一致；同时比较实际加载的源码、有效字节码、动态库运行段、模型及媒体二进制。SQLite 比较忽略移除调试段导致的 ELF 非运行元信息变化。

性能检查不会通过调低精度换取速度：同一测试环境下，正常处理时间回退超过 10% 即停止发布，启动和内存也有上限检查。这个门限用于识别测量中的明显退步，不代表允许更改算法而牺牲性能。短样本不能代表所有 NAS、摄像头编码或长录像，首次部署仍应检查自己的录像效果和资源占用。

发布工作流在 Intel/AMD 和 ARM64 的原生 Linux runner 上各自运行完整测试及相同对照，全部通过后才发布版本标签。实测大小、性能和发布记录见 [验证数据](../validation/image-optimization.json)。

复现命令如下。测试目录应独立于真实录像目录，目录需允许容器的用户 10001 写入；`旧镜像引用` 使用需要比较的已发布索引摘要：

```sh
python3 scripts/prepare_build.py
python3 scripts/prepare_image_fixture.py /tmp/personcut-image-fixtures
chmod -R a+rwX /tmp/personcut-image-fixtures
docker build --target runtime -t personcut-nas:benchmark .
docker pull '旧镜像引用'
python3 scripts/run_image_benchmarks.py \
  --before-image '旧镜像引用' --after-image personcut-nas:benchmark \
  --fixtures /tmp/personcut-image-fixtures --output /tmp/personcut-image-results
python3 scripts/compare_image_benchmarks.py \
  /tmp/personcut-image-results/personcut-before.json \
  /tmp/personcut-image-results/personcut-after.json \
  --before-image '旧镜像引用' --after-image personcut-nas:benchmark \
  --output /tmp/personcut-image-results/personcut-image-performance.json
```

## 在 NAS 中更新

将原 Compose 的镜像引用改成 `ghcr.io/mengdebiao/personcut-nas:0.0.4`，拉取后重新创建容器。继续挂载原来的媒体目录和应用 `data` 目录，来源、规则、任务和历史片段沿用已有数据。不要删除宿主机挂载目录。

镜像仓库显示的是压缩层大小，Docker / NAS 界面可能显示展开大小，两种数值不能直接比较；多架构索引也不会让 NAS 下载两个架构。发布验证记录分别记录每个架构的大小。
