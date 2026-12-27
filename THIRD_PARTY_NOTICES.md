# Third-party components

PersonCut NAS uses YOLOX (Megvii, Apache-2.0), ONNX Runtime (Microsoft, MIT), FastAPI (MIT), Uvicorn (BSD-3-Clause), NumPy (BSD-3-Clause), Pydantic (MIT), and Python (PSF).

The Docker image builds FFmpeg 9.1 with libx264 enabled. This FFmpeg build is GPL-2.0-or-later; libx264 is GPL-2.0-or-later. Image redistribution must include the applicable license notices and fulfill corresponding source obligations. FFmpeg source is pinned and supplied by the build preparation script; Debian provides libx264. Upstream component licenses remain authoritative.

YOLOX models are the COCO-pretrained YOLOX-Tiny (416) and YOLOX-M (640) weights exported to raw, undecoded ONNX using the official YOLOX exporter. Model provenance and SHA-256 are stored in `models/manifest.json`. COCO model detections are person presence, not identification of individuals.

Official sources:

- YOLOX: https://github.com/Megvii-BaseDetection/YOLOX
- ONNX Runtime: https://github.com/microsoft/onnxruntime
- FFmpeg source and licenses: https://ffmpeg.org/download.html / https://ffmpeg.org/legal.html
- x264: https://www.videolan.org/developers/x264.html
- FastAPI: https://github.com/fastapi/fastapi
- Python: https://www.python.org

The PersonCut brand mark and visual reference come from the user's companion PersonCut desktop project. PersonCut NAS application source is provided under the MIT license in `LICENSE`; component notices and licenses must be preserved in redistribution. No private benchmark video is included in the production image.
