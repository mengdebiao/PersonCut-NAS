# PersonCut NAS 0.0.3

把摄像头长录像整理成可检索的人物片段。一个 Docker 容器提供网页、后台检测、精确导出和持久任务；关闭网页后处理继续，服务重启后恢复中断任务。视频与人物检测始终留在本地。

默认保留原片。只有明确开启“成功处理后清理原片”、完成风险确认并保存规则后，新任务才会在处理成功、观察期结束且全部校验通过后删除原片。

## 页面预览

以下截图来自真实运行的界面，列表、播放器及缩略图均为合成演示素材，不包含用户录像或真实人脸；演示检测结果用于展示功能，不作为检测准确率证据。

### 工作台

查看录像、原片大小与总时长、任务、进度和活动记录，可手动扫描、批量入队、暂停/继续和重新筛查。时长尚未统计完整时，显示已知时长及待统计文件数量。

![工作台](docs/screenshots/workbench.png)

### 人物片段

按摄像头、日期、片段或原片名筛选，默认最新在前，可切换最旧在前。跨天片段只保存一份，在涉及日期均可查到。

![人物片段列表](docs/screenshots/clips.png)

![最旧片段在前](docs/screenshots/clips-oldest-first.png)

播放器按当前筛选和排序直接切换上一个/下一个，支持跨页；可下载带原文件名的 MP4。

![片段播放器](docs/screenshots/player.png)

### 录像设置

配置原片目录、生成目录、摄像头标识、全局和来源独立规则。页面中的 `/` 对应首次挂载的宿主机目录。

![录像设置](docs/screenshots/settings.png)

![高级检测设置](docs/screenshots/settings-advanced.png)

![来源与生成目录配置](docs/screenshots/source-edit.png)

![挂载范围内浏览目录](docs/screenshots/directory-browser.png)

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
<img src="docs/screenshots/mobile-clips.png" alt="手机人物片段" width="390">
<img src="docs/screenshots/mobile-settings.png" alt="手机录像设置" width="390">
<img src="docs/screenshots/mobile-source-edit.png" alt="手机目录配置" width="390">
<img src="docs/screenshots/mobile-cleanup-confirm.png" alt="手机原片清理确认" width="390">

</details>

## 快速启动

NAS 推荐直接拉取预构建镜像 `ghcr.io/mengdebiao/personcut-nas:0.0.3`，支持 `linux/amd64`（Intel / AMD）与 `linux/arm64`。只需要 Docker Engine 和 Docker Compose，无需在 NAS 编译模型或 FFmpeg。

```sh
mkdir -p /volume1/docker/personcut
cd /volume1/docker/personcut
curl -fL https://raw.githubusercontent.com/mengdebiao/PersonCut-NAS/v0.0.3/compose.nas.yaml -o compose.yaml
curl -fL https://raw.githubusercontent.com/mengdebiao/PersonCut-NAS/v0.0.3/.env.nas.example -o .env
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

`data` 的实际位置以 `.env` 中的 `DATA_DIR` 为准。浏览器访问 `http://NAS地址:8090`，登录后在“录像设置”添加来源。目录映射、群晖图形界面操作、权限和备份步骤见 [NAS 部署与运维](docs/deployment.md)。

### 从源码构建

准备 Docker Engine、Docker Compose 和用于准备构建材料的 Python 3。源码构建会下载并校验两个人物检测模型和 FFmpeg 源码，详见 [部署与运维](docs/deployment.md)。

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

工作台、人物片段、录像设置使用 `/`、`/clips`、`/settings`，支持直接访问、刷新和浏览器前进后退。页面导航不使用 URL 片段。

工作台的原片总时长与大小一样，只统计当前在线的录像。后台逐个读取稳定文件的时长元数据并缓存到 SQLite；刷新页面只读取缓存，不会重新读取录像，也不会为了统计启动人物检测。文件大小或修改时间变化后重新等待稳定并更新缓存，暂停处理同时暂停补充统计；读取失败会延后重试，其他文件继续统计。缓存随应用数据目录持久保存。

## 检测与导出

- **智能筛查**：YOLOX-Tiny 初检，YOLOX-M 补查人物前后画面，并定期独立抽查。
- **精细筛查**：YOLOX-M 分析全部采样画面，通常更慢。
- 默认采样 1 fps、置信度 0.3，补充窗口前后各 5 秒，独立抽查每 10 秒。人物出现前和离开后各保留 3 秒，保留区间之间间隔不超过 20 秒时合并。评估说明见 [默认规则](docs/default-rules.md)。
- 默认每 30 秒扫描；文件在两次观察间保持大小和修改时间不变，且达到 60 秒稳定等待后才会入队。写入暂停可能超过等待期时，应增加稳定时间，或让摄像头完成后改名/提供完成信号。
- 持久队列单任务处理，有限重试与退避、取消、暂停/继续、重启恢复、完成去重及文件变化重新入队。规则和生成目录在入队时保存快照。
- 精确裁剪 H.264 + AAC MP4，原片有音轨时保留。校验后原子发布，重试复用完整片段，外部同名文件不会覆盖。
- 按 `摄像头/片段开始日期/摄像头_实际开始时间_实际结束时间.mp4` 归档。非标准原片文件名按修改时间减去时长估算开始时间，详情会标记。

两个档位均使用采样检测。短暂、遮挡或远处的人物可能漏检，不能承诺整段录像零漏检。

## 原片清理

开关默认关闭，“恢复默认”也关闭。启用时弹窗说明永久删除、无人录像整段删除、检测漏检和无法在应用内恢复；勾选“我已了解”并确认后仍须保存规则。历史任务与关闭开关时入队的任务不会追溯删除。

新任务成功后默认再观察 60 分钟，清理前核对原片身份、大小、修改时间和 SHA-256，以及全部片段的旁车记录、内容、时长和音轨。失败、取消、原片变化、片段损坏或权限不足会保留原片。关闭清理、暂停或停用来源会停止待执行清理。

空间统计显示已清理原片数、等待清理数和原片减片段体积的净变化。再编码可能使片段大于原片，NAS 快照、回收站及硬链接会影响实际磁盘释放量。完整说明见 [部署与运维](docs/deployment.md)。

## 资源、测试与许可证

Compose 在创建容器时设置 **2 CPU 配额、2 GiB 内存、无额外 swap**；应用保持单活动任务。部署者可在 Compose 调整资源配置。非 root 用户、只读根文件系统、受限临时目录和日志轮转均已配置。

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests -q
.venv/bin/ruff check personcut tests scripts
npm ci
```

浏览器验收需安装 Playwright WebKit，或使用已安装的 Chrome。`scripts/validate_ui_flows.py` 使用隔离容器运行历史综合录像流程，需自行准备含人物及无人录像的测试素材，结束后移除临时数据；私人素材不随仓库提供。`scripts/prepare_readme_demo.py` 可生成很小的合成截图素材，`tests/ui-storage-paths.mjs` 验证目录配置和页面展示，复现步骤见 [截图与目录验收](docs/screenshots/README.md)。

[功能验收](docs/acceptance.md)记录验证范围。[测试与选型档案](docs/benchmark-report.md)保留历史模型比较和公开数值证据；硬件兼容性及速度仍需在实际 NAS 验证。私人媒体、运行数据库、访问密码和测试输出不进入 Git，README 的合成界面截图随源码提供。

项目源码采用 [MIT](LICENSE)。组件、模型来源与许可证见 [第三方说明](THIRD_PARTY_NOTICES.md)。
