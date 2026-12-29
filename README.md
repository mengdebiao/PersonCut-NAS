# PersonCut NAS 0.0.7

把摄像头长录像整理成可检索的目标片段。默认只识别人，也可为每个摄像头单独启用交通工具、动物和婴儿哭声。一个 Docker 容器提供网页、后台检测、精确导出和持久任务；关闭网页后处理继续，服务重启后恢复中断任务。视频、画面检测与声音分析始终留在本地。

默认保留原片。只有明确开启“成功处理后清理原片”、完成风险确认并保存规则后，新任务才会在处理成功、观察期结束且全部校验通过后删除原片。

## 页面预览

以下截图来自真实运行的界面，列表、播放器及缩略图均为合成演示素材，不包含用户录像或真实人脸；演示检测结果用于展示功能，不作为检测准确率证据。

### 工作台

分别查看待处理原片和历史累计处理的数量、原片容量、总时长，以及目标片段和净节省空间；当前任务单独显示进度与已用时，录像队列、处理任务和详情显示处理耗时。可手动扫描、批量入队、暂停/继续和重新筛查。时长尚未统计完整时，显示已知时长及待统计文件数量。

![工作台](docs/screenshots/workbench.png)

### 目标片段

按摄像头、日期、片段或原片名筛选，默认最新在前，可切换最旧在前。跨天片段只保存一份，在涉及日期均可查到。

![目标片段列表](docs/screenshots/clips.png)

![最旧片段在前](docs/screenshots/clips-oldest-first.png)

播放器按当前筛选和排序直接切换上一个/下一个，支持跨页；可下载带原文件名的 MP4。

![片段播放器](docs/screenshots/player.png)

### 录像设置

配置原片目录、生成目录、摄像头标识、全局和来源独立规则。页面中的 `/` 对应首次挂载的宿主机目录。

![录像设置](docs/screenshots/settings.png)

“本地运行环境”展示 Python、FastAPI、Uvicorn、Starlette、Pydantic、SQLite、FFmpeg、FFprobe、ONNX Runtime、LiteRT 和 NumPy 的实际版本。版本在服务启动时读取并缓存，页面刷新不会重复探测；未安装或读取异常时明确显示状态。

生产镜像固定使用 FastAPI 0.170.1、NumPy 2.6.0 与 SQLite 3.55.0。SQLite 从官方源码校验后编译，Python 标准 `sqlite3` 模块直接加载该版本；部署时无需另外安装数据库。

<img src="docs/screenshots/runtime-light.png" alt="核心运行组件版本（明亮模式）" width="340"> <img src="docs/screenshots/runtime-dark.png" alt="核心运行组件版本（暗黑模式）" width="340">

![高级检测设置](docs/screenshots/settings-advanced.png)

![来源与生成目录配置](docs/screenshots/source-edit.png)

![挂载范围内浏览目录](docs/screenshots/directory-browser.png)

### 按摄像头选择识别范围

在“录像设置 → 添加来源 / 编辑”中勾选识别范围，默认只选人物。支持任意非空组合，也可以只选动物或交通工具；至少选择一项。

| 选项 | 支持对象 |
| --- | --- |
| 人物（默认） | 人 |
| 交通工具 | 自行车、汽车、摩托车、飞机、公交车、火车、卡车、船 |
| 动物 | 鸟、猫、狗、马、羊、牛、象、熊、斑马、长颈鹿 |

这是现有 COCO 模型的类别范围；兔子、仓鼠及其他未列出的动物不支持，声音识别使用独立的 YAMNet 模型，需在来源中单独开启。检测结果可能漏检或误判。

来源卡片显示已选范围；片段和播放器显示实际识别到的目标标签。列表可按人物、交通工具、动物或婴儿哭声筛选，排序、分页和播放器的上一个 / 下一个均遵守当前筛选。多种目标出现在同一保留区间时合并成一份 MP4，显示多个标签。

修改来源只影响之后入队的任务；已入队任务固定使用原识别范围。需要应用到已有原片时，在工作台点击“重新筛查”并确认。重试失败任务仍沿用原任务范围。

![明亮主题的摄像头识别范围](docs/screenshots/source-targets-light.png)

![暗黑主题的摄像头识别范围](docs/screenshots/source-targets-dark.png)

![按动物筛选目标片段](docs/screenshots/clips-targets-light.png)

![暗黑主题的目标标签和筛选](docs/screenshots/clips-targets-dark.png)

画面识别范围复用现有 Tiny / M 模型；场景中目标出现更频繁时，智能筛查会进行更多 M 补查，处理耗时可能增加。NAS 默认仍按容器创建时的 2 核 / 2 GiB 运行。

开启原片清理后，**未检测到所选目标的原片会整段删除**。选择范围时需确认哪些画面要保留；默认仍保留原片，开启清理须确认风险并保存规则。

### 婴儿哭声识别（默认关闭）

在“录像设置 → 添加来源 / 编辑 → 声音识别”中勾选“婴儿哭声”。可与人物、车辆、动物一起使用，也可只选择哭声。开启后显示来源独立的哭声置信度（默认 **0.3**）与最短持续时间（默认 **0.5 秒**）；调整并保存后用于新入队任务。已入队任务固定使用原配置，需要应用到已有原片时确认“重新筛查”。

使用镜像内置 YAMNet TFLite 模型，每 0.24 秒分析一个约 0.975 秒的音频窗口，默认关闭时不加载音频模型、不解码音轨。候选区间必须达到所设置信度，较低分数只能延续该区间；允许命中窗口之间最多 0.5 秒的短暂停顿。最短持续时间按命中窗口的时间覆盖计算，重叠部分只计一次，未命中的空隙不计入。符合要求后，用与画面检测相同的前后保留和间隔合并规则整理片段，多种事件重叠只导出一份 MP4。来源卡片、片段标签、筛选和播放器显示“婴儿哭声”；任务详情显示音频窗口数、事件范围和耗时。

原片无音轨时明确记录“已跳过”，继续画面筛查并保留原片；有音轨但解码或推理失败时任务失败并保留原片，不安排自动清理。没有视觉命中的哭声片段，预览图取哭声事件内的画面。音频模型、缩略图和分析记录不写进生成目录。

**通用模型可能漏检或误报。电视、手机播放的哭声也可能触发，不能确认声音来自现场婴儿。** 默认值不是已验证适合所有摄像头的阈值；可用真实录像调整，检测结果不宜作为删除重要录像的唯一依据。

![明亮主题的哭声设置](docs/screenshots/source-audio-light.png)

![暗黑主题的哭声设置](docs/screenshots/source-audio-dark.png)

![哭声标签与筛选](docs/screenshots/clips-audio-light.png)

![暗黑主题的哭声标签](docs/screenshots/clips-audio-dark.png)

额外耗时由音频分析和新增片段导出共同决定，不能按模型数量推算。在 Docker Desktop 的 2 CPU / 2 GiB / 无交换限制下，已对同一批 60 秒 1080p 合成录像进行关闭 / 开启对比。结果和范围见[哭声模型与性能验证](docs/audio-benchmark.md)；实际 NAS 速度和真实摄像头识别效果仍需验证。新发布的镜像包含哭声识别，已有安装需要重新拉取镜像并创建容器。

YAMNet 与三个 EfficientAT 候选在允许 2 核 / 4 GiB 预算下的实际比较，见[音频模型比较](docs/audio-model-comparison.md)。

### 任务详情与确认弹窗

查看任务规则快照、处理状态和统计；移除来源与开启原片清理均使用应用内弹窗。开启清理须勾选风险说明、点击确认，并另行保存规则。

![任务详情](docs/screenshots/task-detail.png)

![移除来源确认](docs/screenshots/source-remove-confirm.png)

![原片清理风险确认](docs/screenshots/cleanup-confirm.png)

### 登录、主题与手机

设置访问密码后显示登录页。主题图标菜单提供明亮、暗黑和跟随系统选项，支持悬停、点击、键盘和触屏。

![访问密码登录](docs/screenshots/login.png)

![主题菜单](docs/screenshots/theme-menu.png)

<details>
<summary>查看暗黑主题和手机页面</summary>

![暗黑工作台](docs/screenshots/workbench-dark.png)

![暗黑片段列表](docs/screenshots/clips-dark.png)

![暗黑录像设置](docs/screenshots/settings-dark.png)

<img src="docs/screenshots/mobile-workbench.png" alt="手机工作台" width="390">
<img src="docs/screenshots/mobile-clips.png" alt="手机目标片段" width="390">
<img src="docs/screenshots/mobile-settings.png" alt="手机录像设置" width="390">
<img src="docs/screenshots/mobile-source-edit.png" alt="手机目录配置" width="390">
<img src="docs/screenshots/mobile-cleanup-confirm.png" alt="手机原片清理确认" width="390">

</details>

## 快速启动

NAS 推荐直接拉取预构建镜像 `ghcr.io/mengdebiao/personcut-nas:0.0.7`，支持 `linux/amd64`（Intel / AMD）与 `linux/arm64`。只需要 Docker Engine 和 Docker Compose，无需在 NAS 编译模型或 FFmpeg。

```sh
mkdir -p /volume1/docker/personcut
cd /volume1/docker/personcut
curl -fL https://raw.githubusercontent.com/mengdebiao/PersonCut-NAS/main/compose.nas.yaml -o compose.yaml
curl -fL https://raw.githubusercontent.com/mengdebiao/PersonCut-NAS/main/.env.nas.example -o .env
```

编辑 `.env`，设置实际录像父目录、NAS 本地数据目录、具有相应文件权限的 UID/GID，并填写自己的访问密码。部署只需要两个目录挂载：

| 配置 | 用途 |
| --- | --- |
| `STORAGE_DIR` | 原片和生成目录的共同父目录，网页中的 `/` 对应这里 |
| `DATA_DIR` | 持久保存数据库、配置、任务及登录密钥 |
| `PUID` / `PGID` | 容器运行使用的 NAS 用户编号和用户组编号 |
| `PERSONCUT_PASSWORD` | 网页访问密码 |

NAS 配置在密码为空时拒绝启动。准备好数据目录后运行：

```sh
mkdir -p data
chmod 600 .env
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
```

`data` 的实际位置以 `.env` 中的 `DATA_DIR` 为准。浏览器访问 `http://NAS地址:8090`，登录后在“录像设置”添加来源。飞牛用户可按 [fnOS 首次部署教程](docs/fnos-deployment.md) 使用 Docker Compose 图形界面或 SSH 完成安装；其他系统的目录映射、权限和备份步骤见 [NAS 部署与运维](docs/deployment.md)。

### 从源码构建

准备 Docker Engine、Docker Compose 和用于准备构建材料的 Python 3。源码构建会下载并校验两个画面检测模型、YAMNet 音频模型，以及 FFmpeg 和 SQLite 源码，详见 [部署与运维](docs/deployment.md)。

```sh
python3 scripts/prepare_build.py
cp .env.example .env
mkdir -p storage/camera storage/clips data
```

在 `.env` 中设置一次宿主机父目录，原片和生成目录都应位于它的范围内：

```dotenv
STORAGE_DIR=/volume1/videos
DATA_DIR=/volume1/docker/personcut/data
PUID=10001
PGID=10001
BIND_ADDRESS=0.0.0.0
PERSONCUT_PORT=8090
PERSONCUT_PASSWORD=请改成自己的访问密码
TZ=Asia/Shanghai
```

`PUID` / `PGID` 应拥有读取原片和写入生成目录、数据目录的权限；开启原片清理还需要原片所在目录的删除权限。Mac 本机测试可使用 `id -u`、`id -g` 的结果。SQLite 数据必须存放在本地磁盘，不适合放远程 SMB/NFS。

```sh
docker compose up -d --build
```

访问 `http://localhost:8090`，NAS 上使用 `http://NAS地址:8090`。在“录像设置”添加来源：

| 首次挂载的宿主机目录 | 页面填写 | 实际宿主机位置 |
| --- | --- | --- |
| `/volume1/videos` | 原片 `/camera` | `/volume1/videos/camera` |
| `/volume1/videos` | 生成 `/clips` | `/volume1/videos/clips` |
| `/volume1/videos` | `/` | `/volume1/videos` 本身 |

Mac 示例：首次挂载 `/Users/yourname/Downloads` 后，原片填写 `/XiaomiCamera_00_XXXXXXXXXXXX`，生成目录填写 `/test`。更换挂载范围内的子目录只需保存网页设置；更换挂载父目录需修改 `.env` 并重新创建容器。

生成目录不存在时，保存来源会自动创建。原片目录必须存在；原片与生成目录不能重叠，不同来源的原片目录也不能重叠。`/` 指挂载目录本身；将原片设为 `/` 会覆盖整个挂载范围，无法同时在同一范围内配置独立生成目录，应将录像放到单独子目录。路径不能用 `..` 或软链接越过挂载范围。

每个来源独立配置生成目录，任务入队固定输出位置。之后更换生成目录不会移动历史片段，也不会改变已排队任务的输出位置；历史位置保持挂载和文件完整时仍可播放、下载。生成位置统一由网页配置。部署只挂载媒体父目录和应用数据目录。

工作台、目标片段、录像设置使用 `/`、`/clips`、`/settings`，支持直接访问、刷新和浏览器前进后退。页面导航不使用 URL 片段。

处理耗时累计同一任务实际检测、导出和校验所花的时间，包含失败重试，不包含排队、暂停、重试等待及原片清理。重新筛查创建新任务，耗时从零开始。计时使用单调时钟，沿用进度更新保存累计值；正常暂停、取消、完成和退出会保存本轮耗时。进程被强制终止时，恢复最近一次保存的累计值，不把服务停机时间算入处理时间。任务详情中的阶段耗时仅对应最近一次完成的处理，不累计之前的尝试。

工作台的“待处理原片”统计当前在线、尚未完成处理的录像，包含处理中和待重试的文件；“累计处理”统计历史成功处理的原片数量、容量和时长，删除原片不会扣减，同一原片版本重新筛查不会重复计数。文件大小或修改时间变化后的新版本单独累计。时长尚未统计完整时显示已知时长及待统计数量。

后台逐个读取稳定文件的时长元数据并缓存到 SQLite，任务成功时保存该原片版本的时长；刷新页面只读取数据库，不会重新读取录像，也不会为了统计启动目标检测。文件大小或修改时间变化后重新等待稳定并更新缓存，暂停处理同时暂停补充统计；读取失败会延后重试，其他文件继续统计。统计随应用数据目录持久保存。

## 同时处理多个视频

“录像设置 → 处理规则 → 任务调度”可选择同时处理 **1～4 个视频**，默认 **1**；所有录像来源共用上限，其他视频继续排队。保存后立即用于调度，包括已排队任务；调低上限时，已开始的视频继续完成，运行数量降到上限以下后才领取新任务。恢复默认会回到 1。

工作台为每个活动视频显示独立进度和累计处理耗时。暂停会中断并重新排队所有活动任务，取消只影响所选任务，服务重启后恢复中断任务。各处理线程使用独立模型，按需加载；调低上限后，停用线程释放模型引用。同一原片不会同时重筛，同名片段先分别预留输出路径，再并行编码。

并发数和容器资源是两个设置：网页选择并发数不会增加 CPU 或内存；调整资源需编辑 Compose 并重新创建容器。此功能从 `0.0.7` 开始提供，实测方法、2 核 / 2 GiB 和 2 核 / 4 GiB 的结果见[并发处理验证](docs/concurrency-benchmark.md)。

## 检测与导出

- **智能筛查**：YOLOX-Tiny 初检，YOLOX-M 补查目标前后画面，并定期独立抽查。
- **精细筛查**：YOLOX-M 分析全部采样画面，通常更慢。
- 默认采样 1 fps、置信度 0.3，补充窗口前后各 5 秒，独立抽查每 10 秒。目标出现前和离开后各保留 3 秒，保留区间之间间隔不超过 20 秒时合并。评估说明见 [默认规则](docs/default-rules.md)。
- 默认每 30 秒扫描；文件在两次观察间保持大小和修改时间不变，且达到 60 秒稳定等待后才会入队。写入暂停可能超过等待期时，应增加稳定时间，或让摄像头完成后改名/提供完成信号。
- 持久队列默认逐个处理，可选择同时处理 1～4 个视频；支持有限重试与退避、取消、暂停/继续、重启恢复、完成去重及文件变化重新入队。规则和生成目录在入队时保存快照。
- 精确裁剪 H.264 + AAC MP4，原片有音轨时保留。校验后原子发布，重试复用完整片段，外部同名文件不会覆盖。
- 生成目录只保存 MP4。列表预览缩略图和导出校验记录存放在应用数据目录 `DATA_DIR`，由程序管理，不在录像目录生成 JPG 或 JSON；备份或重建容器时应一并保留应用数据目录。
- 预览图取片段内实际检测到所选目标的采样时间，优先选择这些时间的中间一帧，避开目标出现前的保留画面；重新筛查改变目标出现时间时刷新预览，不额外运行目标检测。
- 按 `摄像头/片段开始日期/摄像头_实际开始时间_实际结束时间.mp4` 归档。非标准原片文件名按修改时间减去时长估算开始时间，详情会标记。

两个档位均使用采样检测。短暂、遮挡或远处的目标可能漏检，不能承诺整段录像零漏检。

## 原片清理

已处理的历史原片可在工作台点击 **“清理已处理原片”**。页面预览文件、来源、片段数量与总容量，默认不选择任何文件；选择所需文件、勾选永久删除的风险说明，再点击确认。无目标片段的原片会整段删除，已有片段保留。

确认后固定本批文件及版本，之后新生成或新处理完成的录像不会混入，无需重新筛查。删除前重新核验原片指纹和导出片段，发现变化、时间线异常或片段损坏时保留原片并说明原因。手动清理与自动清理开关独立，自动清理关闭时也能使用；确认后由后台逐个执行，不使用自动清理的观察等待期。暂停处理会暂停清理，关闭弹窗后继续在后台执行。通过“最近清理”查看结果，或点击“停止本批清理”保留尚未删除的原片；已删除的文件无法恢复。批次与结果随应用数据目录持久保存。

![手动清理已处理原片（明亮模式）](docs/screenshots/manual-cleanup-light.png)

![手动清理已处理原片（暗黑模式）](docs/screenshots/manual-cleanup-dark.png)

测试覆盖固定批次、原片替换、片段损坏、中断恢复、声音独有分析和明暗主题，结果见 [手动清理验收记录](validation/manual-cleanup.json)。删除验证仅使用独立的合成录像环境。

开关默认关闭，“恢复默认”也关闭。启用时弹窗说明永久删除、未检测到所选目标的录像整段删除、检测漏检和无法在应用内恢复；勾选“我已了解”并确认后仍须保存规则。历史任务与关闭开关时入队的任务不会追溯删除。

新任务成功后默认等待 60 分钟，工作台显示“最早清理”时间；到期后由独立后台线程逐个校验并清理，不必等待另一段录像分析完成。该时间是开始清理校验的最早时间，实际删除时间取决于校验耗时、暂停状态及权限等条件。清理前核对原片身份、大小、修改时间和 SHA-256，以及全部片段在应用数据目录中的校验记录、内容、时长和音轨。失败、取消、原片变化、片段损坏或权限不足会保留原片，页面显示原因和重试状态。关闭自动清理开关只停止自动清理计划；暂停处理或停用来源会停止对应待执行清理。

录像标记时长与采样数量不一致时，会额外核对视频轨末尾的实际时间戳。完整解码且覆盖实际视频时间线的录像可继续导出，片段以实际视频结束位置为上限，并记录提示、保留原片；解码报错或实际覆盖不足时仍判定失败。该核对只在时长不一致时进行，不额外完整解码录像。

重新筛查已完成录像时，单个或批量操作均先显示确认弹窗，说明处理规则、已有片段及原片清理的影响。确认入队后取消原有待清理计划，处理期间保留已有片段；成功后更新片段，并按本次规则重新计算清理等待时间。点击蒙版不会关闭弹窗，取消不会入队。

空间统计显示已清理原片数、等待清理数和原片减片段体积的净变化。再编码可能使片段大于原片，NAS 快照、回收站及硬链接会影响实际磁盘释放量。完整说明见 [部署与运维](docs/deployment.md)。

## 资源、测试与许可证

Compose 在创建容器时设置 **2 CPU 配额、2 GiB 内存、无额外 swap**；应用默认同时处理一个视频。部署者可在 Compose 调整资源配置，并在网页设置中调整并发数。非 root 用户、只读根文件系统、受限临时目录和日志轮转均已配置。

0.0.7 新增同时处理 1～4 个视频、独立进度和累计处理耗时，支持调节上限、暂停、单任务取消和重启恢复，并修复同名片段并发导出的路径冲突。两轮共 16 批、192 个视频的实测中，两核预算下推荐 2 并发；方法、结果和适用范围见[并发处理验证](docs/concurrency-benchmark.md)。AMD64、ARM64 发布测试各通过 220 项测试和 138 项子测试，零失败、零跳过；版本与 `latest` 指向同一双架构索引，摘要和验证范围见 [0.0.7 发布验证](validation/release-0.0.7.json)。

0.0.6 改善短促、间歇哭声漏检：音频窗口每 0.24 秒推进，按命中窗口的覆盖时长判断持续时间，并允许短暂停顿；默认哭声置信度为 0.3，最短持续时间为 0.5 秒。继续使用内置 YAMNet 和 2 CPU / 2 GiB 配置。已保存的来源规则保持原值，可在网页调整并确认重新筛查。AMD64、ARM64 发布测试各通过 203 项测试和 138 项子测试，零失败、零跳过；镜像摘要和范围见 [0.0.6 发布验证](validation/release-0.0.6.json)。修复验证见 [哭声模型与性能验证](docs/audio-benchmark.md)，候选模型比较见 [音频模型比较](docs/audio-model-comparison.md)。

0.0.5 新增逐任务累计处理耗时，处理中实时显示，完成后固定保存；暂停与等待重试不计时，重新筛查独立计时。任务详情提供最近一次处理的阶段用时。 AMD64、ARM64 发布测试各通过 193 项测试和 135 项子测试，详细范围及镜像摘要见 [0.0.5 发布验证](validation/release-0.0.5.json)。

0.0.4 进一步精简推理依赖中的测试、开发工具及 SQLite 调试段，保留模型和实际运行内容，并在发布前对照旧镜像验证启动、推理、导出和内存。优化范围、大小与验证方法见 [镜像体积优化](docs/image-optimization.md)。

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests -q
.venv/bin/ruff check personcut tests scripts
npm ci
```

浏览器验收需安装 Playwright WebKit，或使用已安装的 Chrome。`scripts/validate_ui_flows.py` 使用隔离容器运行历史综合录像流程，需自行准备含人物及无人录像的测试素材，结束后移除临时数据；私人素材不随仓库提供。`scripts/prepare_readme_demo.py` 可生成很小的合成截图素材，`tests/ui-targets.mjs` 验证默认范围、勾选保存、真实标签、筛选和播放器导航，以及刷新期间保留筛选草稿；`tests/ui-storage-paths.mjs` 验证目录配置和页面展示，复现步骤见 [截图与目录验收](docs/screenshots/README.md)。

真实模型测试可设置 `RUN_MODEL_TESTS=1`，并用 `MODEL_TARGET_FIXTURE` 指向一张同时含狗、自行车和车辆的测试图片；测试会生成很短的录像，验证智能 / 精细模式的默认排除和勾选保留。音频测试可执行 `python3 scripts/prepare_audio_fixture.py tests/fixtures/cry.mp4` 准备一段公开授权的测试素材，再设置 `AUDIO_CRY_FIXTURE` 指向该 MP4。它只进入测试镜像，不进入生产镜像。此次画面结果见 [识别范围验证](validation/detection-targets.json)。

[功能验收](docs/acceptance.md)记录验证范围。[测试与选型档案](docs/benchmark-report.md)保留历史模型比较和公开数值证据；硬件兼容性及速度仍需在实际 NAS 验证。私人媒体、运行数据库、访问密码和测试输出不进入 Git，README 的合成界面截图随源码提供。

项目源码采用 [MIT](LICENSE)。组件、模型来源与许可证见 [第三方说明](THIRD_PARTY_NOTICES.md)。
