#!/usr/bin/env python3
"""Run only in a disposable container; keep export dependencies out of runtime."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import urllib.request

ROOT = Path('/bench/models')
ROOT.mkdir(exist_ok=True)
TARGET = ROOT / 'yolov8n.onnx'
SOURCE = 'https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8n.pt'
if not TARGET.exists():
    subprocess.run(['python', '-m', 'pip', 'install', '--no-cache-dir',
                    'torch==2.6.0+cpu', 'torchvision==0.21.0',
                    '--index-url', 'https://download.pytorch.org/whl/cpu'], check=True)
    subprocess.run(['python', '-m', 'pip', 'install', '--no-cache-dir',
                    'ultralytics==8.3.233', 'onnx==1.19.1'], check=True)
    subprocess.run(['python', '-m', 'pip', 'install', '--no-cache-dir', '--no-deps',
                    'opencv-python-headless'], check=True)
    pt = ROOT / 'yolov8n.pt'
    if not pt.exists():
        with urllib.request.urlopen(SOURCE, timeout=120) as r:
            pt.write_bytes(r.read())
    from ultralytics import YOLO
    exported = Path(YOLO(str(pt)).export(format='onnx', imgsz=640, batch=1,
                                       dynamic=False, simplify=False, opset=17,
                                       device='cpu', nms=False))
    if exported != TARGET:
        shutil.copy2(exported, TARGET)
data = {'name': 'yolov8n', 'source': SOURCE, 'bytes': TARGET.stat().st_size,
        'sha256': hashlib.sha256(TARGET.read_bytes()).hexdigest(), 'family': 'yolov8',
        'license': 'AGPL-3.0; review distribution obligations before final selection',
        'export_tool': 'ultralytics==8.3.233; torch==2.6.0+cpu; onnx==1.19.1',
        'export_options': {'imgsz': 640, 'batch': 1, 'dynamic': False, 'simplify': False, 'opset': 17}}
(ROOT / 'yolov8n.json').write_text(json.dumps(data, indent=2))
print(json.dumps(data), flush=True)
