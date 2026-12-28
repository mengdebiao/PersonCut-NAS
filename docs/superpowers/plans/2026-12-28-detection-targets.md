# 摄像头识别范围 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking. 用户已授权当前会话自主完成，不询问执行方式、不派代理、不提交代码。

**Goal:** 每个摄像头可选择人物、交通工具、动物，实际检测、保留、标签和筛选一致。

**Architecture:** targets.py 集中定义合法分组、类 ID 和标签。检测返回组集合，级联保留集合并集；来源与片段 JSON 列保存范围，任务快照固定范围。全部命中统一生成片段并选取预览帧。

**Tech Stack:** Python、FastAPI/Pydantic、SQLite JSON、ONNX Runtime/YOLOX、FFmpeg、原有 JavaScript/CSS、pytest、Playwright。

**Spec:** docs/superpowers/specs/2026-12-28-detection-targets.md

## Global Constraints

不新增模型或依赖；不加历史迁移／兼容代码；容器限制 2 CPU、2 GiB 内存和交换总额；默认保留原片；全部弹窗蒙版不关闭；导出目录仅 MP4；不处理声画同步；不提交或推送；保留已有未提交工作；公开截图不含真实人脸。

### Task 1: 识别与快照契约

**Files:** 创建 personcut/targets.py、tests/test_targets.py；修改 personcut/app.py、store.py、detector.py、logic.py、tests/test_core.py、test_detector.py。

**Interfaces:** Detector.detect(frame, confidence, nms, targets) -> frozenset[str]；Analyzer.analyze(..., *, targets) -> {target_frames, target_times: dict[str,list[float]], segments, ...}；SourceInput.targets 默认 ['person']；snapshot.targets 是数组。

- [x] 编写并运行 tests/test_targets.py，验证默认人物、合法非空范围、任务快照、车辆／动物阈值和级联集合传播。
- [x] 建立分组并实施真实检测和快照：`scores = output[:,4] * output[:,5:].max(axis=1)`；保留已选 class IDs，逐类别 NMS；窗口返回 `tiny | (high or frozenset())`。
- [x] 执行 `pytest tests/test_targets.py tests/test_core.py tests/test_detector.py -q`，修正旧测试到新契约。

### Task 2: 导出、标签与页面

**Files:** 修改 worker.py、cleanup.py、store.py、app.py、static/app.js、index.html、ui-polish.css；增加 tests/ui-targets.mjs；更新受影响的测试夹具。

**Interfaces:** clip.targets 为实际组数组；list_clips(..., target=None) 与 clip_navigation(..., target=None) 使用 `EXISTS (SELECT 1 FROM json_each(c.targets) WHERE value=?)`；片段范围内所有 target_times 中点选择缩略图。

- [x] 增加动物预览、多类合并、标签更新复用 MP4、分类筛选导航和清理完整性失败测试。
- [x] 实施持久标签、API 筛选、统一目标提示和来源复选框；空范围在页面与服务端均拒绝。
- [x] 执行完整 `pytest tests -q -p no:cacheprovider`、Ruff、JavaScript 语法与 diff 检查。

### Task 3: 可测试交付

**Files:** README.md、docs/deployment.md、docs/screenshots、package.json、本地 .env 镜像配置。

- [x] 在 2 CPU/2G 临时容器用真实 Tiny/M 检测公开动物／车辆图片生成的短录像，验证默认排除与勾选保留、输出仅 MP4和实际标签。
- [x] Playwright 验证添加／编辑默认与保存、空选、标签筛选排序播放器、明暗 1440/1024/390/320 布局和蒙版；保存不含人脸的公开截图。
- [x] 更新 README 能力和操作说明，构建增量镜像；检查开发数据状态，本地已有测试录像与任务，离线保留其数据到新 schema；无产品迁移代码。
- [x] 更新本地容器并核对登录、健康、挂载、2 CPU/2G、默认人物和无测试残留；记录测试证据及 HEAD 不变。
