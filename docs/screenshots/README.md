# 截图与目录验收

本目录的 PNG 来自真实运行的 Web 页面，使用 `testsrc2` 和正弦音轨生成的合成素材，以及演示用数据库记录。不包含私人录像、访问密码或个人宿主机路径，演示结果不用于评价模型准确率。

完成镜像构建并安装 Python 测试依赖、npm 依赖后，可用以下命令重建演示环境。它不修改正式容器数据。生成目录必须不存在，脚本会写入 `.personcut-demo` 标记。

```sh
PYTHONPATH=. .venv/bin/python scripts/prepare_readme_demo.py validation/private/readme-demo
mkdir -p validation/private/readme-demo/legacy

docker run -d --name personcut-readme-demo \
  --cpus 2 --memory 2g --memory-swap 2g \
  --user "$(id -u):$(id -g)" --read-only \
  --tmpfs /tmp:size=64m,mode=1777 \
  -p 127.0.0.1:8093:8000 \
  -e STORAGE_ROOT=/storage -e STORAGE_HOST_PATH=/volume1/videos \
  -e RECORDING_ROOTS=/storage -e PERSONCUT_PASSWORD=README-demo-only \
  -v "$PWD/validation/private/readme-demo/storage:/storage" \
  -v "$PWD/validation/private/readme-demo/data:/data" \
  -v "$PWD/validation/private/readme-demo/legacy:/exports" \
  personcut-nas:0.0.2

TEST_URL=http://127.0.0.1:8093 TEST_PASSWORD=README-demo-only \
  TEST_BROWSER=chrome README_SCREENSHOTS=docs/screenshots \
  node tests/ui-storage-paths.mjs

TEST_URL=http://127.0.0.1:8093 TEST_PASSWORD=README-demo-only \
  TEST_BROWSER=webkit node tests/ui-storage-paths.mjs

docker rm -f personcut-readme-demo
```

Chrome 使用本机安装的浏览器；WebKit 需要 `npx playwright install webkit`。截图测试会建立和移除演示来源、验证保存/浏览/重叠错误、真实媒体播放和切换、删除风险确认、亮暗主题，以及 390/320 px 布局。没有开启原片清理。

测试结束后可以删除带 `.personcut-demo` 标记的演示目录。保留本目录的公开截图即可，正式原片与应用数据不参与清理。
