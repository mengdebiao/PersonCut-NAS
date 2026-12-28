#!/usr/bin/env python3
"""Prepare tiny, entirely synthetic recordings for public UI screenshots."""

import argparse
import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from personcut.config import DEFAULTS
from personcut.media import Exporter
from personcut.store import Store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    work = args.directory.resolve()
    work.mkdir(parents=True, exist_ok=False)
    (work / ".personcut-demo").write_text("Synthetic README screenshots only\n")
    storage = work / "storage"
    for name in ("camera/entrance", "camera/hall", "clips", "empty"):
        (storage / name).mkdir(parents=True)
    store = Store(work / "data/personcut.db")
    store.set_settings(DEFAULTS | {"auto_scan": False})
    store.set_paused(True)
    sample = work / "synthetic.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=10",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "3", "-c:v", "libx264",
                    "-c:a", "aac", str(sample)], check=True)
    exporter = Exporter(storage / "clips", work / "data")
    for camera, folder, name in (("00", "entrance", "门口摄像头"), ("01", "hall", "走廊摄像头")):
        source = store.save_source(dict(name=name, camera=camera, path="/storage/camera/" + folder,
                                        output_path="/storage/clips", enabled=True, recursive=True))
        for index in range(4):
            clock = datetime(2026, 12, 27, 10 + index, int(camera) * 10)
            filename = f"{camera}_{clock:%Y%m%d%H%M%S}_{clock + timedelta(seconds=3):%Y%m%d%H%M%S}.mp4"
            path = storage / "camera" / folder / filename
            os.link(sample, path)
            stat = path.stat()
            file = store.observe_file(source["id"], filename, "/storage/camera/" + folder + "/" + filename,
                                      stat.st_size, stat.st_mtime_ns, 0)
            store.update_media(file["id"], 3, "filename", "demo")
            task = store.enqueue(file["id"])
            if index < 3:
                clip = exporter.export(path, camera, clock, (0, 2), camera + str(index), lambda: None,
                                       thumbnail_time=1)
                store.update_task(task["id"], analysis=dict(frames=3, target_frames=2, target_times={"person": [1, 2]}, reviewed_frames=2,
                                                           segments=[(0, 2)]), frames=3, target_frames=2,
                                  reviewed_frames=2)
                store.finish_task(task["id"], [clip | {"output_root": "/storage/clips", "targets": ["person"]}])
    store.event("info", "演示环境：页面数据和预览视频全部为合成素材")
    print("Prepared synthetic demo: 2 sources, 8 files, 6 clips, 2 queued tasks")


if __name__ == "__main__":
    main()
