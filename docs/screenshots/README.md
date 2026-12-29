# 截图与目录验收

本目录的 PNG（包括识别范围、声音设置、实际标签与分类筛选截图）来自真实运行的 Web 页面，使用 `testsrc2` 和正弦音轨生成的合成素材，以及演示用数据库记录。不包含私人录像、访问密码或个人宿主机路径，演示结果不用于评价模型准确率。

完成镜像构建并安装 Python 测试依赖、npm 依赖后，可用以下命令重建演示环境。它不修改正式容器数据。生成目录必须不存在，脚本会写入 `.personcut-demo` 标记。

```sh
PYTHONPATH=. .venv/bin/python scripts/prepare_readme_demo.py validation/private/readme-demo

docker run -d --name personcut-readme-demo \
  --cpus 2 --memory 2g --memory-swap 2g \
  --user "$(id -u):$(id -g)" --read-only \
  --tmpfs /tmp:size=64m,mode=1777 \
  -p 127.0.0.1:8093:8000 \
  -e STORAGE_ROOT=/storage -e STORAGE_HOST_PATH=/volume1/videos \
  -e PERSONCUT_PASSWORD=README-demo-only \
  -v "$PWD/validation/private/readme-demo/storage:/storage" \
  -v "$PWD/validation/private/readme-demo/data:/data" \
  personcut-nas:0.0.3

TEST_URL=http://127.0.0.1:8093 TEST_PASSWORD=README-demo-only \
  TEST_BROWSER=chrome README_SCREENSHOTS=docs/screenshots \
  node tests/ui-storage-paths.mjs

TEST_URL=http://127.0.0.1:8093 TEST_PASSWORD=README-demo-only \
  TEST_BROWSER=webkit node tests/ui-storage-paths.mjs

docker rm -f personcut-readme-demo
```

Chrome 使用本机安装的浏览器；WebKit 需要 `npx playwright install webkit`。截图测试会建立和移除演示来源、验证保存/浏览/重叠错误、真实媒体播放和切换、删除风险确认、亮暗主题，以及 390/320 px 布局。没有开启原片清理。

测试结束后可以删除带 `.personcut-demo` 标记的演示目录。保留本目录的公开截图即可，正式原片与应用数据不参与清理。

哭声设置与标签截图来自独立的声音功能演示容器，预览图是纯色合成画面，不含真实人脸。`tests/ui-audio.mjs` 使用 `TEST_BASE` 指定独立测试地址，验证默认关闭、参数保存、声音独有组合、片段筛选、播放器导航和明暗主题的 1440/1024/390/320 px 布局。

`runtime-light.png`、`runtime-dark.png` 仅截取“本地运行环境”卡片，展示 11 项核心组件的实际版本，不包含来源配置或录像数据。`tests/ui-runtime-versions.mjs` 使用 `TEST_BASE` 指定地址，核对版本与接口一致、明暗主题及四种宽度，并验证页面刷新保留设置草稿。可通过 `PLAYWRIGHT_MODULE` 指定已安装的 Playwright 模块路径。

`manual-cleanup-light.png`、`manual-cleanup-dark.png` 来自独立合成原片环境，展示历史原片预览、来源筛选、选择容量和永久删除确认。没有读取或删除实际用户录像。

可用测试镜像启动 `tests.manual_cleanup_ui_fixture:app`，设置 `FIXTURE_ROOT=/tmp/manual-fixture`，并使用 2 CPU、2 GiB、可写 `/tmp` 与独立的 8096 端口。运行 `TEST_BROWSER=chrome TEST_BASE=http://127.0.0.1:8096 node tests/ui-manual-cleanup.mjs` 验证默认不选、确认重置、蒙版保持打开、明暗主题及四种宽度、停止批次、预览后新增录像隔离和部分成功。测试会删除该合成环境中选中的原片，必须使用独立测试容器；不要指向实际部署。
