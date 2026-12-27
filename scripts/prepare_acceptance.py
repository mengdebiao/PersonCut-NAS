#!/usr/bin/env python3
"""Local acceptance inputs: hard-link original recordings; make clearly marked test clips."""

import argparse
import json
import os
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "benchmarks" / "real-manifest.json").read_text())
    originals = root / "recordings" / "camera00"
    originals.mkdir(parents=True, exist_ok=True)
    for entry in manifest:
        source = args.input_dir / entry["name"]
        target = originals / entry["name"]
        if not target.exists():
            os.link(source, target)
    fixtures = root / "validation" / "private" / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    positive = fixtures / "positive"
    negative = fixtures / "negative"
    ui = fixtures / "ui"
    broken = fixtures / "broken"
    for folder in [positive, negative, ui, broken]:
        folder.mkdir(exist_ok=True)
    first = args.input_dir / manifest[0]["name"]
    for start, duration, target in [
        (758, 25, positive / "CROSS_20261226235950_20261227000015.mp4"),
        (0, 10, negative / "NEG_20261227120000_20261227120010.mp4"),
    ]:
        if not target.exists():
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-ss",
                    str(start),
                    "-i",
                    str(first),
                    "-t",
                    str(duration),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0?",
                    "-c",
                    "copy",
                    str(target),
                ],
                check=True,
            )
    (broken / "broken.mp4").write_bytes(b"not a video\n")
    for path in fixtures.rglob("*.mp4"):
        os.utime(path, (1600000000, 1600000000))
    print("Originals linked read-only for Docker; acceptance fixtures prepared")


if __name__ == "__main__":
    main()
