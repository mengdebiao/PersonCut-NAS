# 单容器部署与运维

FastAPI 同时提供界面和接口，扫描、处理线程、FFmpeg 子进程和 SQLite 均运行在一个容器中，无需外部数据库或单独 Web 服务。

## 直接使用发布镜像

推荐在 NAS 上使用 `ghcr.io/mengdebiao/personcut-nas:0.0.2`。镜像含应用、Tiny/M 模型和 FFmpeg，支持 Intel/AMD 的 `linux/amd64` 与 ARM 的 `linux/arm64`；Docker 自动选择对应架构，无需在 NAS 编译。镜像发布工作流在两个原生架构的 GitHub Runner 上构建，并以非 root、2 CPU、2 GiB、无额外 swap 运行后端测试与短视频真实推理，通过后才合并发布版本标签。

通过 SSH 登录 NAS，以下以群晖路径为例，其他系统替换 `/volume1`：

```sh
mkdir -p /volume1/docker/personcut
cd /volume1/docker/personcut
curl -fL https://raw.githubusercontent.com/mengdebiao/PersonCut-NAS/v0.0.2/compose.nas.yaml -o compose.yaml
curl -fL https://raw.githubusercontent.com/mengdebiao/PersonCut-NAS/v0.0.2/.env.nas.example -o .env
id -u
id -g
```

首次安装时下载上述文件；已有 `.env` 时保留它，不要用示例覆盖自己的目录和密码。编辑 `.env`：

```dotenv
PERSONCUT_IMAGE=ghcr.io/mengdebiao/personcut-nas:0.0.2
STORAGE_DIR=/volume1/videos
DATA_DIR=/volume1/docker/personcut/data
EXPORTS_DIR=/volume1/docker/personcut/exports
PUID=填写有权操作这些目录的NAS用户UID
PGID=填写该用户的GID
BIND_ADDRESS=0.0.0.0
PERSONCUT_PORT=8090
PERSONCUT_PASSWORD=填写自己的访问密码
TZ=Asia/Shanghai
```

`STORAGE_DIR` 填现有原片目录与计划生成目录的共同父目录，例如 `/volume1/videos` 下的 `camera` 和 `clips`。`DATA_DIR` 用 NAS 本地磁盘，存放 SQLite 数据库、WAL 与会话密钥；`EXPORTS_DIR` 是旧版导出兼容目录，新安装可为空。保留宿主机这些目录并继续挂载，删除或重建容器不会删除其中的数据。更换成空的 `DATA_DIR` 会显示为新安装，原数据仍在旧目录。

准备 `.env` 指定的数据与兼容导出目录，并在 NAS 文件管理器或 ACL 设置中给该 UID/GID 对应用户授权：读取原片、写入生成目录和数据目录。`id` 必须查看该 NAS 用户的身份；不要直接照抄示例 UID/GID。开启原片清理还需要原片目录的删除权限，默认清理关闭。

默认数据目录下的启动命令：

```sh
mkdir -p /volume1/docker/personcut/data /volume1/docker/personcut/exports
chmod 600 .env
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
docker compose logs --tail=100 personcut
```

若 `DATA_DIR` 或 `EXPORTS_DIR` 用了其他路径，创建实际目录并授予权限。Docker 与 Compose 需使用有权操作 Docker 的 NAS 账号；需要时为 Docker 命令加 `sudo`。浏览器打开 `http://NAS地址:8090`，输入 `.env` 中设置的密码，在“录像设置”添加来源：原片 `/camera`、生成 `/clips` 分别对应 `/volume1/videos/camera` 和 `/volume1/videos/clips`。

### 使用群晖 Container Manager

在文件管理器创建应用目录，放入上述 `compose.yaml` 与编辑好的 `.env`，创建数据和兼容导出目录并授予权限。在 Container Manager 的“项目”中新建项目，选择这个应用目录并使用现有 `compose.yaml` 构建项目。服务直接拉取镜像，Compose 已设置 2 CPU、2 GiB、无额外 swap，项目启动后用浏览器访问 8090 端口。不同 DSM 版本的入口名称可能不同；也可使用上面的 SSH 命令。

### 更新与调整资源

更新前等待活动任务完成，停止服务并备份整个 `DATA_DIR`、`.env` 和生成目录，然后恢复运行。将 `.env` 中 `PERSONCUT_IMAGE` 改成目标版本，运行：

```sh
docker compose pull
docker compose up -d
```

资源调整在 `compose.yaml` 修改 `cpus`、`mem_limit`、`memswap_limit` 后执行 `docker compose up -d`。例如 4 CPU、4 GiB、无额外 swap 对应 `cpus: 4`、`mem_limit: 4g`、`memswap_limit: 4g`。继续沿用同一个 `DATA_DIR` 和媒体挂载即可保留数据库、配置与视频。不要删除宿主机数据目录。

## 从源码首次构建

准备一个用于存放原片和生成片段的宿主机父目录，以及独立的应用数据目录。SQLite WAL 数据必须位于 NAS 本地磁盘。

```sh
python3 scripts/prepare_build.py
cp .env.example .env
```

示例配置：

```dotenv
STORAGE_DIR=/volume1/videos
DATA_DIR=/volume1/docker/personcut/data
EXPORTS_DIR=./exports
PUID=10001
PGID=10001
BIND_ADDRESS=0.0.0.0
PERSONCUT_PORT=8090
PERSONCUT_PASSWORD=填写自己的访问密码
TZ=Asia/Shanghai
```

父目录中例如放置 `camera` 和 `clips` 两个互不重叠的子目录。容器按所选 UID/GID 运行，必须能读取原片，写入数据和生成目录；开启原片清理还需原片目录的删除权限。Mac 可用 `id -u` 和 `id -g` 确定 UID/GID。Docker 不会自动修正 NAS 权限。

```sh
docker compose up -d --build
docker compose ps
docker compose logs --tail=100 personcut
```

浏览器打开 `http://NAS地址:8090`。Compose 在容器创建时设置 2 CPU 配额、2 GiB 内存、无额外 swap；应用内部未限制可配置的 CPU/内存上限，保持单活动任务及受控推理/编码线程。根文件系统只读，临时目录使用 64 MiB tmpfs，日志最多 3 个、每个 10 MiB。

## 在网页配置目录

“录像设置”添加来源时填写原片目录 `/camera`、生成目录 `/clips`。顶部显示宿主机挂载根目录；页面的 `/` 表示这个目录本身，因此以上配置分别对应 `/volume1/videos/camera` 和 `/volume1/videos/clips`。两个输入都可浏览选择。生成目录不存在时会自动创建，原片目录必须已存在。

不同来源的原片目录不能重叠，任何来源的生成目录都不能与原片目录重叠。路径不能使用 `..`，浏览和扫描不跟随软链接；越界软链接不能用于配置目录。若原片填写 `/`，同一挂载范围内将没有与之独立的生成目录，应改用单独的录像子目录。

每个来源可选择不同生成目录。任务入队保存原片、规则和输出位置快照；修改配置不会改变已入队任务，也不会移动历史文件。数据库记录各片段的输出根目录，旧目录保持挂载与可读时，历史片段仍可播放和下载。已完成录像不会因更换生成目录自动重跑，需要在工作台“重新筛查”。

更换挂载范围内的子目录只需保存网页配置。要访问另一个宿主机父目录，修改 `STORAGE_DIR`，然后执行：

```sh
docker compose up -d --no-build --force-recreate personcut
```

先完成正在处理的任务，并保留历史目录的挂载与访问条件。仅重启容器不会更新环境变量或挂载。不要挂载宿主机整个文件系统，也不需要 Docker socket。

### 升级旧版本

旧版用 `RECORDINGS_DIR` 挂载单一录像目录，新版改为 `STORAGE_DIR` 挂载原片和输出共同父目录。首次升级需在“录像设置”编辑旧来源，重新填写挂载相对的原片与生成目录；在此之前旧路径会显示为离线，不会错误地映射到另一个目录。

保留 `EXPORTS_DIR` 对应的旧输出目录，Compose 仍挂载到 `/exports`，数据库升级会为旧任务和片段补齐这个位置，保持旧片段播放。未完成旧任务应在旧挂载下完成，或取消后按新目录扫描/入队。新来源的输出位置由网页设置，不再由 `EXPORTS_DIR` 决定。更换挂载父目录不会自动迁移原片、历史片段或旧任务。

## 自动处理与检索

默认每 30 秒扫描，文件连续 60 秒保持大小和修改时间不变，且两次观察间没有变化才会入队。临时扩展名、空文件和未知格式不入队。摄像头中途可能长时间暂停写入时，增大稳定等待时间；严格完成判定应依赖写完改名或完成信号。处理开始、导出前和发布前还会核对原片。

单活动任务，浏览器退出不影响处理。暂停中断当前处理并重新排队，继续从该文件重新开始；取消的任务不会自动再次入队，可人工重试。失败有限退避重试，重启恢复中断任务，已完成文件去重。文件大小或修改时间变化后作为新版本重新等待稳定。

工作台保留原片大小，并显示当前在线录像的总时长。没有完整统计时显示已知时长和待统计数量。检测任务读取的时长直接复用，其余稳定录像由后台逐个读取元数据，一次处理一个，尝试之间等待 1 秒；读取上限 10 秒，失败后至少 5 分钟再试，不阻塞其他文件。页面刷新仅查询 SQLite 缓存，暂停处理也会中断补充统计。文件变化后旧时长失效，重新稳定后再统计；缓存随 `DATA_DIR` 持久化，升级时自动迁移有效旧时长。

默认智能筛查使用 Tiny 初检、M 补查与独立抽查，精细筛查使用 M 分析所有采样画面。采样 1 fps、置信度 0.3，补查前后各 5 秒、独立抽查每 10 秒，人物前后各保留 3 秒，保留区间间隔不超过 20 秒时合并。两个档位均可能漏检。修改规则只影响后续入队任务。

输出精确裁剪的 H.264/AAC MP4，原片有音轨时保留。按摄像头/开始日期归档，文件名使用实际片段起止时间；跨天只保存一份，按日期交集检索。非标准原片文件名按修改时间减时长估算开始时间，详情标记。片段校验后原子发布，外部同名文件不会覆盖，重试复用完整输出。新一轮筛查成功后切换列表结果，旧文件不会自动移除。

移除来源停止扫描和清理，保留原片、片段和任务；停用来源不停止已入队任务，要停止处理使用暂停或取消。

## 原片清理

开关默认关闭。打开时弹窗说明永久删除、无人录像整段删除、检测漏检和无法在应用内恢复；勾选风险说明、点击确认后仍须保存。取消、Esc、关闭或点击遮罩保持关闭，每次开启均需确认。“恢复默认”关闭开关。

接口将清理从关闭改为开启时，必须提交严格布尔值 `confirm_delete_originals: true`；确认标记不持久保存。新任务成功后默认再观察 60 分钟（可配 1～10080 分钟），校验原片身份、大小、修改时间、SHA-256，以及任务完整性和片段旁车、SHA-256、时长、音轨。历史已完成任务、关闭开关时入队任务不会追溯删除。

删除前在同目录原子捕获为 `.personcut-cleanup-任务ID`，再次核对文件身份，避免删除同名新文件；中断尽量恢复原路径，崩溃后恢复持久清理记录。新文件阻止恢复时保留暂存原片并报告，不强行覆盖。任务失败、取消、原片变化、片段损坏或权限不足均保留原片。关闭清理、暂停、停用或移除来源停止待执行清理。更换生成目录后仍核验任务原先导出的片段。

净空间变化按原片减片段体积计算，编码可能使片段更大；快照、回收站和硬链接会影响实际释放量。

## 登录、备份与排查

默认只向本机发布端口；局域网使用 `BIND_ADDRESS=0.0.0.0` 并设置访问密码。密码非空即启用登录，保护管理接口、播放和下载；密码为空关闭登录。当前为单一访问密码，没有注册或多用户管理。修改密码后重新创建容器。

备份前停止本项目容器，保存 `DATA_DIR`（含会话密钥）、全部生成目录、旧 `EXPORTS_DIR` 和 `.env`；原片按自己的策略备份。更新时重建镜像并重新创建容器，不要使用 `down -v` 删除持久数据。

| 现象 | 检查 |
| --- | --- |
| 目录不存在或越界 | 宿主机挂载父目录、相对路径和软链接 |
| 没发现录像 | 来源启用、原片权限、扩展名和自动扫描开关 |
| 稳定等待 | 文件是否仍在写入、修改时间是否在未来 |
| 排队不动 | 暂停状态、活动任务、模型、日志 |
| 导出失败 | 生成目录权限、剩余空间和 FFmpeg 错误 |
| 历史片段离线 | 原输出目录是否继续挂载、文件是否被移动 |
| 日期不符 | 摄像头时间、原片命名和估算时间标记 |

健康检查 `/health`，应用活动记录保留最近 2000 条。[功能验收](acceptance.md)与 [路径改造摘要](../validation/storage-paths-summary.json)记录验证范围。README 公开截图使用合成演示素材，运行数据库、私人录像与本地密码不纳入 Git。
