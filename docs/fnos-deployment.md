# 飞牛 fnOS 首次部署

本教程使用 Docker Compose 部署一个容器。模型、FFmpeg 和数据库组件已在镜像内，不需要在 NAS 上编译，也不需要安装独立数据库。容器创建时限制为 2 CPU、2 GiB 内存、无额外交换空间。

本文目录都是示例。飞牛中请在文件管理器右键文件夹，打开“详细信息”，复制“原始路径”；不要把文件管理器显示的“我的文件”等名称当作 Linux 路径。不同存储空间、用户和团队文件夹的实际路径可能不同。

## 1. 准备 Docker 和文件夹

用管理员账号登录飞牛，在应用中心安装并启动 Docker。

保留摄像头正在写入的原片目录，在它的父目录下准备独立的生成目录。再创建应用目录及其 `data` 子目录。例如：

```text
/vol1/1000/videos/
├── XiaomiCamera_00_B888800B7B81/   摄像头原片
└── clips/                        生成的 MP4

/vol1/1000/docker/personcut/
├── compose.yaml                  容器配置
└── data/                         数据库、任务、设置、缩略图与校验记录
```

摄像头原片如果已经位于别处，不必移动它们。找到原片目录与生成目录的共同父目录作为挂载根；生成目录必须在原片目录之外，不能被原片扫描包含。应用数据目录单独放在 NAS 本地磁盘。

本例的两个挂载是：

| NAS 真实目录 | 容器目录 | 用途 |
| --- | --- | --- |
| `/vol1/1000/videos` | `/storage` | 网页可选择的原片与生成目录范围 |
| `/vol1/1000/docker/personcut/data` | `/data` | 持久保存应用数据 |

`data` 不能放在远程 SMB/NFS 挂载上。原片与生成目录的更换、每个来源的配置都在网页完成，不需要增加单独的 exports 挂载。

## 2. 确认运行用户和权限

在飞牛“设置 → SSH”开启 SSH。首次管理员默认拥有 SSH 权限；其他管理员可能需要在“用户管理 → 用户详情 → 更多”启用 SSH。使用电脑终端连接：

```sh
ssh 你的飞牛用户名@NAS局域网IP
id -u
id -g
```

如果修改过 SSH 端口，连接时增加 `-p 实际端口`。记下两个命令返回的数字，分别是 UID 和 GID；以下 `1000:1000` 只是示例，以实际返回结果为准。不要运行 `sudo id` 来查询应用运行身份，那会显示 root。

在文件管理器对这些目录设置权限：

- 原片目录：该 NAS 用户可以进入目录、读取文件。
- 生成目录和 `data`：该用户可以进入目录、创建和修改文件。
- 后续要开启原片清理：该用户还需要原片目录的重命名与删除权限。

可以通过文件夹右键“详细信息 → 权限”查看和修改，并让权限覆盖后续新增的子目录和文件。用户编号只是运行身份，不会自动授予文件权限。不必把整个录像目录改成任何人可写，也不必批量更改摄像头文件的所有者。

## 3. 用飞牛图形界面创建项目

推荐首次使用此方法。打开 Docker，在左侧选择“Compose”，点击“新增项目”。项目名称填 `personcut`，保存位置选择前面创建的应用目录。

把下面配置粘贴到 YAML 编辑区。先根据自己的 NAS 修改：镜像、`user`、两个宿主机目录、`STORAGE_HOST_PATH` 和访问密码。路径左侧是 NAS 真实路径，右侧的 `/storage`、`/data` 以及容器端口 `8000` 保持原值。

```yaml
services:
  personcut:
    image: ghcr.io/mengdebiao/personcut-nas@sha256:cd8da02393b61a8a9160643fc250b2c8aa338ee126ab7d79087e46b08647ba6f
    container_name: personcut-nas
    restart: unless-stopped
    user: "1000:1000"
    ports:
      - "8090:8000"
    environment:
      TZ: Asia/Shanghai
      PERSONCUT_PASSWORD: "请替换为你自己的访问密码"
      ORT_THREADS: "1"
      STORAGE_ROOT: /storage
      STORAGE_HOST_PATH: /vol1/1000/videos
    volumes:
      - "/vol1/1000/videos:/storage"
      - "/vol1/1000/docker/personcut/data:/data"
    cpus: 2
    mem_limit: 2g
    memswap_limit: 2g
    pids_limit: 128
    stop_grace_period: 20s
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    read_only: true
    tmpfs:
      - /tmp:size=64m,mode=1777
    logging:
      driver: json-file
      options:
        max-size: 10m
        max-file: "3"
```

`PERSONCUT_PASSWORD` 的示例文字必须替换，保持引号。若密码包含 `$`，Compose YAML 中要写成 `$$`，应用收到的是单个 `$`。没有单独的用户名，网页用这一个访问密码登录；这与飞牛账号密码是两套配置。

以上镜像引用固定到 2026 年 12 月 29 日验证发布的 `0.0.7` 构建，源码提交 `322c11e551070736ab2ea298ae621311b17184b3`。Intel/AMD 和 ARM64 平台各通过 220 项测试、138 项子测试，零失败、零跳过；测试容器限制为 2 CPU、2 GiB、无额外 swap。`0.0.7` 与 `latest` 指向相同的双架构索引，已验证匿名访问及版本、源码标签；Docker 自动选择 NAS 对应架构。[发布验证记录](../validation/release-0.0.7.json)包含摘要和测试范围。

0.0.7 新增同时处理 1～4 个视频，默认 1；工作台显示各视频独立进度和处理耗时。两核预算下的公开短素材实测推荐 2 并发，详情见[并发处理验证](concurrency-benchmark.md)。镜像保留 0.0.6 的短促、间歇哭声修复，继续使用内置 YAMNet，默认哭声置信度为 0.3、最短持续时间为 0.5 秒。已保存的来源规则保持原值，可在网页中按需调整。历史体积与性能验证见 [镜像体积优化](image-optimization.md)。

保存并启动项目，等待拉取镜像和创建容器完成。可以在 Docker 的容器列表查看 `personcut-nas`、状态、日志和资源设置。首次显示 `starting` 时稍等，正常会变为 `healthy`。如果 8090 已被其他服务占用，只修改左侧宿主机端口，例如 `8091:8000`。

本配置已经在创建容器时设置资源限制：`cpus: 2` 表示最多使用相当于两个 CPU 核心的算力，`mem_limit: 2g` 表示内存上限为 2 GiB，`memswap_limit: 2g` 与内存上限相同表示不给额外交换空间。它们不会预先占满两核和 2 GiB，也没有在应用内部锁死硬件配置。

图形界面若不识别部分 Compose 字段，先查看生成的 YAML 和容器实际设置；可按下一节直接使用 SSH。只需要启动一套，不要再手动创建第二个同名容器。

## 4. SSH 部署方式

已通过上一节创建项目时，跳过本节。下面命令在 NAS 的 SSH 终端执行；示例目录换成自己的实际路径。

```sh
mkdir -p /vol1/1000/docker/personcut/data
mkdir -p /vol1/1000/videos/clips
cd /vol1/1000/docker/personcut
curl -fL https://raw.githubusercontent.com/mengdebiao/PersonCut-NAS/main/compose.nas.yaml -o compose.yaml
curl -fL https://raw.githubusercontent.com/mengdebiao/PersonCut-NAS/main/.env.nas.example -o .env
chmod 600 .env
```

这是首次安装的下载命令，已有 `.env` 时保留自己的文件。编辑 `.env`，例如：

```dotenv
PERSONCUT_IMAGE=ghcr.io/mengdebiao/personcut-nas@sha256:eb8807b31424b5f02637b46a7bcf9df8d685491fea7742bfb31ce6b3ba46aa8b
STORAGE_DIR=/vol1/1000/videos
DATA_DIR=/vol1/1000/docker/personcut/data
PUID=1000
PGID=1000
BIND_ADDRESS=0.0.0.0
PERSONCUT_PORT=8090
PERSONCUT_PASSWORD='请替换为你自己的访问密码'
TZ=Asia/Shanghai
```

这里 `PUID`、`PGID` 是 Compose 用来填写运行身份的变量；如果在 GUI 手工创建容器，要设置运行用户，单纯增加这两个环境变量没有效果。`.env` 中的密码可以使用单引号避免 `$` 被展开；如果密码本身带单引号，请按 Compose 的环境文件转义规则填写。

确认目录已经创建且权限已授予，再执行：

```sh
sudo docker compose config --quiet
sudo docker compose pull
sudo docker compose up -d
sudo docker compose ps
sudo docker compose logs --tail=100 personcut
```

若当前账号已经有 Docker 权限，可以不加 `sudo`。使用 `config --quiet` 校验配置，避免将含密码的完整配置输出到终端或发给他人。

## 5. 打开网页并添加摄像头

电脑或手机连接同一局域网，在浏览器打开：

```text
http://NAS局域网IP:8090
```

如果改了宿主机端口，使用新端口。这里要填 NAS IP，不能使用电脑上的 `127.0.0.1`。

输入刚才设置的访问密码。在“录像设置”中添加来源，例如：

| 页面字段 | 本例填写 |
| --- | --- |
| 来源名称 | 小米摄像头 |
| 摄像头前缀 | 儿童房 |
| 原片目录 | `/XiaomiCamera_00_B888800B7B81` |
| 生成目录 | `/clips` |
| 画面识别范围 | 人物 |
| 婴儿哭声识别 | 首次验证时保持关闭，可按摄像头开启 |
| 自动删除原片 | 首次验证时保持关闭 |

网页中的 `/` 对应挂载的 `/vol1/1000/videos`，因此原片目录实际指向 `/vol1/1000/videos/XiaomiCamera_00_B888800B7B81`，生成目录实际指向 `/vol1/1000/videos/clips`。网页无需重复填写 `/vol1/1000/videos`。若摄像头下面还有日期子目录，选择该摄像头的父目录即可。

前缀支持中文，用来组织生成录像、显示标签，不必等于原文件名里的 `00`。画面默认只识别人，交通工具和动物在摄像头配置中勾选；哭声识别使用镜像内置模型，不用添加新容器或挂载。

首次配置保留默认筛查规则即可：出现前后各保留 3 秒，合并间隔 20 秒。保存后到工作台观察文件发现、稳定等待、排队和处理状态；文件仍在写入时不会立即入队。

## 6. 首次验证

先使用几段保留了原片副本的录像确认实际摄像头效果：

1. 工作台能发现正确目录的录像，正在增长的文件显示等待稳定。
2. 已稳定录像完成处理，人物片段库能播放、下载、切换下一段。
3. 生成目录只有 MP4；缩略图与内部校验记录位于应用 `data` 中。
4. NAS 资源限制为 2 CPU、2 GiB；同时观察其他 NAS 服务是否正常。
5. 重启本项目容器后，来源、配置、任务、统计和历史片段仍存在。
6. 按需分别测试动物、交通工具和哭声。模型可能误判或漏检，不能替代原片备份。

可以在 SSH 中检查实际限制和挂载，命令不会显示访问密码：

```sh
sudo docker inspect personcut-nas --format 'CPU={{.HostConfig.NanoCpus}} Memory={{.HostConfig.Memory}} MemorySwap={{.HostConfig.MemorySwap}}'
sudo docker inspect personcut-nas --format '{{range .Mounts}}{{println .Source "->" .Destination}}{{end}}'
sudo docker stats --no-stream personcut-nas
curl -fsS http://127.0.0.1:8090/health
```

资源配置应为 CPU `2000000000`、Memory `2147483648`、MemorySwap `2147483648`。`docker stats` 里占用可以低于上限，CPU 100% 通常对应一个核心的算力。

确认效果后再评估原片清理。自动开关默认关闭，开启需要风险确认，只作用于按启用后的规则入队的录像；之前已处理的原片使用工作台“清理已处理原片”预览、选择、确认。没有目标的原片可能整段删除。自动清理的“最早清理”是到期开始校验的时间，实际删除还取决于文件及输出校验。

## 7. 更新、备份和调整资源

数据库和配置保存在 NAS 的 `data`，原片与生成视频保存在媒体目录。删除或重建容器时，继续挂载相同目录即可保留数据；新建空 `data` 会显示为全新安装。

备份前等待活动任务完成并停止本项目容器，用飞牛文件管理器或自己的备份工具保存整个 `data`、Compose 配置和 `.env`（若使用），以及生成目录；原片按自己的策略备份。不要只复制正在写入的 SQLite 单个数据库文件。

GUI 部署可在项目中修改镜像、拉取并重新创建；SSH 部署在原应用目录执行：

```sh
sudo docker compose pull
sudo docker compose up -d
```

固定了镜像摘要时，更新前先修改镜像引用。使用相同版本标签更新时仍需 `pull`，只重启容器不会获取新镜像。

以后要改成 4 核、4 GiB，在 Compose 中修改：

```yaml
    cpus: 4
    mem_limit: 4g
    memswap_limit: 4g
```

保存后重建项目或执行 `docker compose up -d`，继续沿用相同挂载。CPU/内存限制不会改变 SQLite 或视频的保存位置。

## 8. 常见问题

| 现象 | 处理 |
| --- | --- |
| 镜像拉取超时、连接 GHCR 失败 | 检查 NAS 到 `ghcr.io` 的网络、DNS 及 Docker 代理；Docker Hub 镜像加速设置不一定覆盖 GHCR |
| 容器反复退出 | 看本项目日志，确认 `data` 可写、模型与镜像完整、实际内存限制 |
| 能登录但找不到目录 | 检查挂载左侧是否为真实原始路径，网页目录是否相对挂载根，原片目录是否存在 |
| `Permission denied` | 对运行 UID/GID 对应用户检查文件夹及父目录权限，包含后续新文件的权限继承 |
| 网页打不开 | 确认容器正常、8090 端口未冲突、NAS IP 正确，检查防火墙放行局域网访问 |
| 视频一直等待稳定 | 检查摄像头是否仍在写入、文件修改时间、稳定等待规则 |
| 重建后像全新安装 | 检查 `/data` 挂载是否指向原来同一个 NAS 目录 |

只使用局域网访问时，不需要路由器端口转发。需要远程访问时按自己的 VPN 或反向代理方案配置 HTTPS，仍保留应用访问密码。

更多处理规则和清理说明见 [部署与运维](deployment.md)。飞牛 SSH 和权限说明可参阅 [官方账号说明](https://help.fnnas.com/articles/v1/contact/user-role) 与 [官方文件权限说明](https://help.fnnas.com/articles/v1/file/acl)，Docker 配置参阅 [Compose 服务](https://docs.docker.com/reference/compose-file/services/) 和 [资源限制](https://docs.docker.com/engine/containers/resource_constraints/)。
