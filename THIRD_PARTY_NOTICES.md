# Third-party components

PersonCut NAS uses YAMNet (Google/TensorFlow, Apache-2.0), LiteRT (Google, Apache-2.0), and YOLOX (Megvii, Apache-2.0), ONNX Runtime (Microsoft, MIT), FastAPI (MIT), Uvicorn (BSD-3-Clause), NumPy (BSD-3-Clause), Pydantic (MIT), and Python (PSF).

The Docker image builds FFmpeg 9.1 with libx264 enabled. This FFmpeg build is GPL-2.0-or-later; libx264 is GPL-2.0-or-later. Image redistribution must include the applicable license notices and fulfill corresponding source obligations. FFmpeg source is pinned and supplied by the build preparation script; Debian provides libx264. Upstream component licenses remain authoritative.

YOLOX models are the COCO-pretrained YOLOX-Tiny (416) and YOLOX-M (640) weights exported to raw, undecoded ONNX using the official YOLOX exporter. Model provenance and SHA-256 are stored in `models/manifest.json`. COCO model detections are person presence, not identification of individuals.

YAMNet is the Google MediaPipe float32 v1 TFLite audio classifier. The image ships the fixed model (SHA-256 `4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf`) and analyzes only the `Baby cry, infant cry` category (index 20). It does not identify who produced a sound. Model provenance and size are included in `models/manifest.json`; the Apache-2.0 license is in `licenses/YAMNet-Apache-2.0.txt`. LiteRT is installed through the `ai-edge-litert` Python package; its upstream license is included in the distribution.

Official sources:

- YAMNet source: https://github.com/tensorflow/models/tree/master/research/audioset/yamnet
- YAMNet model: https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite
- LiteRT: https://github.com/google-ai-edge/LiteRT
- YOLOX: https://github.com/Megvii-BaseDetection/YOLOX
- ONNX Runtime: https://github.com/microsoft/onnxruntime
- FFmpeg source and licenses: https://ffmpeg.org/download.html / https://ffmpeg.org/legal.html
- x264: https://www.videolan.org/developers/x264.html
- FastAPI: https://github.com/fastapi/fastapi
- Python: https://www.python.org
- SQLite: https://sqlite.org/download.html / https://sqlite.org/copyright.html

The Docker image builds SQLite 3.55.0 from the official source archive, verified with a fixed SHA-256. Python's standard `sqlite3` module loads this shared library. SQLite is in the public domain; the build tools retain their upstream licenses and are not shipped in the production image.

The PersonCut brand mark and visual reference come from the user's companion PersonCut desktop project. PersonCut NAS application source is provided under the MIT license in `LICENSE`; component notices and licenses must be preserved in redistribution. No private benchmark video is included in the production image.
