#!/usr/bin/env python3
"""Prepare pinned build inputs; reuse verified local benchmark models without copying."""

import hashlib
import json
import os
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS = {
    "yolox-tiny": ("yolox_tiny.onnx", "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7"),
    "yolox-m": ("yolox_m.onnx", "21ff6cfdeb53b013bac2249599e55f00bff3cfdfdab37ed7a4620818c1d15b3f"),
}
FFMPEG_SHA = "1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433"


def sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(url, path, expected):
    temp = path.with_suffix(".download")
    try:
        urllib.request.urlretrieve(url, temp)
        if sha(temp) != expected:
            raise RuntimeError(f"SHA-256 mismatch: {url}")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def main():
    model_dir = ROOT / "models"
    model_dir.mkdir(exist_ok=True)
    manifest = []
    for name, (asset, digest) in MODELS.items():
        path = model_dir / (name + ".onnx")
        url = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/" + asset
        if not path.exists():
            old = ROOT / "benchmarks" / "models" / path.name
            if old.exists() and sha(old) == digest:
                os.link(old, path)
            else:
                fetch(url, path, digest)
        if sha(path) != digest:
            raise RuntimeError(f"Model checksum mismatch: {path}")
        manifest.append(
            dict(name=name, source=url, sha256=digest, bytes=path.stat().st_size, license="Apache-2.0")
        )
        print("Verified", name, digest)
    (model_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    vendor = ROOT / "vendor"
    vendor.mkdir(exist_ok=True)
    ffmpeg = vendor / "ffmpeg-9.1.tar.xz"
    if not ffmpeg.exists():
        fetch("https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz", ffmpeg, FFMPEG_SHA)
    if sha(ffmpeg) != FFMPEG_SHA:
        raise RuntimeError("FFmpeg checksum mismatch")
    print("Verified FFmpeg 9.1 source")


if __name__ == "__main__":
    main()
