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
SQLITE_SHA = "1d9c4569215c99f8e8e1c4a8aa405a89105de45bb1ce010a6bfba9dfa74049e8"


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
    audio = model_dir / "yamnet.tflite"
    audio_url = "https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite"
    audio_sha = "4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf"
    if not audio.exists():
        fetch(audio_url, audio, audio_sha)
    if sha(audio) != audio_sha:
        raise RuntimeError("YAMNet model checksum mismatch")
    manifest.append(dict(name="yamnet", source=audio_url, sha256=audio_sha,
                         bytes=audio.stat().st_size, license="Apache-2.0"))
    (model_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print("Verified YAMNet", audio_sha)
    vendor = ROOT / "vendor"
    vendor.mkdir(exist_ok=True)
    ffmpeg = vendor / "ffmpeg-9.1.tar.xz"
    if not ffmpeg.exists():
        fetch("https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz", ffmpeg, FFMPEG_SHA)
    if sha(ffmpeg) != FFMPEG_SHA:
        raise RuntimeError("FFmpeg checksum mismatch")
    print("Verified FFmpeg 9.1 source")
    sqlite = vendor / "sqlite-autoconf-3550000.tar.gz"
    if not sqlite.exists():
        fetch("https://sqlite.org/2026/sqlite-autoconf-3550000.tar.gz", sqlite, SQLITE_SHA)
    if sha(sqlite) != SQLITE_SHA:
        raise RuntimeError("SQLite checksum mismatch")
    print("Verified SQLite 3.55.0 source")


if __name__ == "__main__":
    main()
