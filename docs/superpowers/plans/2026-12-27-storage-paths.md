# 挂载相对路径 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 页面直接配置挂载范围内的原片与导出目录，更新本机容器，完善开源文档后清空测试数据。

**Architecture:** 新增路径转换模块；SQLite 持久化来源目标、任务输出快照和片段输出根目录，旧数据迁移保持原输出位置。Compose 单次挂载父目录，界面与浏览接口只展示相对路径。

**Tech Stack:** Python、FastAPI、SQLite、原生 Web 页面、Docker Compose、pytest、Playwright。

**Spec:** `docs/superpowers/plans/2026-12-27-storage-paths-design.md`

## Global Constraints

- 版本保持 0.0.1；登录保持启用；容器限制 2 CPU、2 GiB、无额外 swap。
- 原片删除默认关闭，原有二次确认和内容校验必须保留。
- 原片及目标目录已有文件不得删除或覆盖；所有清理仅限本项目测试产物。
- 不调用子代理，不全局清理 Docker。

---

### Task 1: 路径与持久化

**Files:** 新建 `personcut/paths.py`、`tests/test_storage_paths.py`；修改 `config.py`、`store.py`、`scanner.py`。

**Interfaces:** `StoragePaths.resolve(value: str) -> Path` 将 `/test` 转为 `mount_root/test`，拒绝 `..` 和越界软链接；`display(path) -> str` 反向转换。来源增加 `output_path`，片段增加 `output_root`，任务 `snapshot.output_path` 固定目标。

- [x] 写路径根目录/子目录/越界、数据库迁移、输出快照回归测试；运行 `.venv/bin/python -m pytest tests/test_storage_paths.py -q` 确认缺失行为失败。
- [x] 实现转换与 schema 2 迁移，运行上述测试确认通过。

### Task 2: 接口、处理与界面

**Files:** 修改 `app.py`、`worker.py`、`cleanup.py`、`static/index.html`、`static/app.js`、`static/ui-polish.css`、相关 UI 测试。

**Interfaces:** `/api/status.storage` 描述挂载根目录；来源返回 `path` 和 `output_path` 相对路径；浏览接口返回相对路径。运行时和清理从持久化根目录定位输出。

- [x] 补充保存/浏览/重叠、修改目标后旧片段仍播放、隔离清理回归，运行上述测试确认缺失行为失败。
- [x] 实现接口与每任务 Exporter；新目标参与输出身份，防止同一 clip ID 对应不同目录。
- [x] 菜单改为“录像设置”；来源弹窗加入生成目录及根目录说明，两个输入均可浏览选择。
- [x] 运行全部 pytest、ruff、JS 语法验证，以及双浏览器路径保存/浏览/布局测试。

### Task 3: 开源文档与截图

**Files:** 修改 `README.md`、`docs/deployment.md`；新增 `docs/screenshots/*.png`、截图脚本。

- [x] 在隔离演示环境生成少量合成媒体，截取登录、三个页面、来源编辑/浏览、播放器、任务详情、二次确认、主题菜单及手机界面。
- [x] README 说明一次挂载、相对路径例子、默认值、删除风险、登录、资源配额及截图。核对全部图片引用有效，无个人录像/密码。

### Task 4: 本机部署与清理

**Files:** 修改 `compose.yaml`、`.env.example`，更新忽略的本机 `.env` 和来源记录，写 `validation/storage-paths-summary.json`。

- [x] 记录原片与目标目录已有文件身份；构建并更新本机容器，配置指定路径。
- [x] 验证登录、映射、读取原片、导出目录权限、资源配额；停止容器后清空项目测试产物与数据库业务记录。
- [x] 保留来源与登录，关闭原片清理和自动扫描，启动后确认任务/片段为零、原片与已有目标文件一致。
- [x] 中文 Commitizen 提交全部已验证变更，提供入口和测试说明。
