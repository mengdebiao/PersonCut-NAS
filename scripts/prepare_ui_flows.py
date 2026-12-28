#!/usr/bin/env python3
"""Small, repeatable browser fixtures; no production database is modified."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

from personcut.config import DEFAULTS
from personcut.store import Store

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "validation/private/ui-flow-work"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    marker = WORK / ".personcut-ui-fixture"
    if WORK.exists():
        if not args.reset or not marker.is_file():
            raise RuntimeError("Fixture directory exists; reset only a marked browser fixture")
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    marker.write_text("PersonCut NAS browser flow fixtures\n")
    data = WORK / "data"
    output, recordings = [WORK / "storage" / name for name in ("clips", "recordings")]
    for path in (data, output, recordings):
        path.mkdir(parents=True)
    (data / "thumbnails").mkdir()
    store = Store(data / "personcut.db")
    store.set_settings(DEFAULTS | {"auto_scan": False, "stable_seconds": 5, "scan_seconds": 5})
    store.set_paused(True)
    negative = next((ROOT / "validation/private/fixtures/negative").glob("*.mp4"))
    positive = next((ROOT / "validation/private/fixtures/positive").glob("*.mp4"))
    media = output / "fixture.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "3", "-c:v", "libx264",
                    "-c:a", "aac", str(media)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(media), "-frames:v", "1", "-update", "1",
                    str(data / "thumbnails/fixture.jpg")], check=True)
    manifest = {"files": [], "clips": [], "tasks": [], "sources": []}
    now = time.time() - 7200
    for camera in ("A", "B", "LIVE"):
        folder = recordings / camera
        folder.mkdir()
        source = store.save_source(dict(name="测试来源" + camera, camera=camera,
                                       path="/storage/recordings/" + camera, output_path="/storage/clips",
                                       enabled=True, recursive=True))
        manifest["sources"].append(source)
        names = []
        if camera == "LIVE":
            names = [("LIVE_NEG_20261227120000_20261227120010.mp4", negative),
                     ("LIVE_POS_20261226235950_20261227000015.mp4", positive),
                     ("LIVE_BROKEN.mp4", None)]
        else:
            for index in range(30):
                keyword = "事件" if index % 2 == 0 else "静态"
                if index == 28:
                    keyword = "literalXneedle"
                if index == 29:
                    keyword = "literal_needle%&<中文>"
                names.append((f"{camera}_{index:02d}_{keyword}_20261227120000_20261227120010.mp4", negative))
        for index, (name, input_path) in enumerate(names):
            path = folder / name
            if input_path:
                os.link(input_path, path)
            else:
                path.write_bytes(b"not a video\n")
            stat = path.stat()
            file = store.observe_file(source["id"], name, "/storage/recordings/" + camera + "/" + name,
                                      stat.st_size, stat.st_mtime_ns, now)
            manifest["files"].append(file | {"camera": camera, "missing": 0})
            if camera == "LIVE":
                continue
            task = store.enqueue(file["id"])
            ordinal = index + (30 if camera == "B" else 0)
            if ordinal < 53:
                at = datetime(2026, 12, 26 + index % 3, 12, 0) + timedelta(seconds=index)
                clip = dict(id=hashlib.sha256((camera + str(index)).encode()).hexdigest()[:32],
                            path="fixture.mp4", thumbnail="thumbnails/fixture.jpg", name=f"{camera}_{index:02d}_{name}",
                            camera=camera, start_at=at.isoformat(timespec="milliseconds"),
                            end_at=(at + timedelta(seconds=2)).isoformat(timespec="milliseconds"),
                            start=0, end=2, duration=2, size=media.stat().st_size, audio=1, targets=["person"])
                clips = [clip]
                if ordinal == 1:
                    clip.update(id="midnight-end-fixture", name="A_午夜边界结束.mp4",
                                start_at="2026-12-26T23:59:58.000", end_at="2026-12-27T00:00:00.000")
                if ordinal == 2:
                    clip.update(id="midnight-start-fixture", name="A_午夜边界开始.mp4",
                                start_at="2026-12-27T00:00:00.000", end_at="2026-12-27T00:00:02.000")
                if ordinal == 0:
                    cross = clip | {"id": "cross-midnight-fixture", "name": "A_跨天事件.mp4",
                                    "start_at": "2026-12-26T23:59:59.000", "end_at": "2026-12-27T00:00:01.000"}
                    clips.append(cross)
                store.finish_task(task["id"], clips)
                manifest["clips"].extend(c | {"source_file": name, "rules": task["rules"]} for c in clips)
            else:
                status = {53: "failed", 54: "failed", 55: "cancelled", 56: "cancelled",
                          57: "queued", 58: "retrying", 59: "cancelled"}[ordinal]
                with store.db() as db:
                    db.execute("UPDATE tasks SET status=?,stage=?,attempts=?,error=?,due_at=? WHERE id=?",
                               (status, "error" if status == "failed" else "waiting", 3 if status == "failed" else 0,
                                "浏览器任务状态测试数据" if status in ("failed", "retrying") else None,
                                time.time() + 86400 if status == "retrying" else 0, task["id"]))
            with store.db() as db:
                db.execute("UPDATE tasks SET created_at=? WHERE id=?", (now + ordinal, task["id"]))
            manifest["tasks"].append(store.get_task(task["id"]) | {"relative_path": name})
        if camera == "A":
            missing = store.observe_file(source["id"], "A_离线录像.mp4", "/storage/recordings/A/A_离线录像.mp4", 100, 0, now)
            with store.db() as db:
                db.execute("UPDATE files SET missing=1 WHERE id=?", (missing["id"],))
            manifest["files"].append(missing | {"camera": "A", "missing": 1})
    (recordings / "UI").mkdir()
    (WORK / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({key: len(value) for key, value in manifest.items()}))


if __name__ == "__main__":
    main()
