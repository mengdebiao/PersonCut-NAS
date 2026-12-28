#!/usr/bin/env python3
"""Exercise the running single-container service. No browser owns processing."""

import argparse
import json
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path


def request(path, method="GET", body=None):
    url = BASE + "/api" + path
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"} if data else {}
    )
    with urllib.request.urlopen(r, timeout=30) as response:
        return json.load(response)


def wait(check, timeout=300):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        try:
            value = check()
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            value = None
        if value:
            return value
        time.sleep(1)
    raise RuntimeError("Acceptance wait timed out")


def fixture_run(container, output):
    report = {"checks": []}
    settings = request("/settings")
    request("/settings", "PUT", settings | {"stable_seconds": 5, "scan_seconds": 5})
    request("/control", "POST", {"paused": True})
    positive = request(
        "/sources",
        "POST",
        dict(
            name="跨天真实画面验收", camera="CROSS", path="/recordings/positive", output_path="/clips", enabled=True, recursive=True
        ),
    )
    request(
        "/sources",
        "POST",
        dict(
            name="无人真实画面验收", camera="NEG", path="/recordings/negative", output_path="/clips", enabled=True, recursive=True
        ),
    )
    broken = request(
        "/sources",
        "POST",
        dict(name="损坏文件验收", camera="ERR", path="/recordings/broken", output_path="/clips", enabled=True, recursive=True),
    )
    request("/scan", "POST")
    assert request("/tasks")["total"] == 0
    report["checks"].append("new files wait for stability")
    time.sleep(6)
    request("/scan", "POST")
    tasks = request("/tasks")["items"]
    assert len(tasks) == 3
    good = next(t for t in tasks if t["snapshot"]["source_id"] == positive["id"])
    bad = next(t for t in tasks if t["snapshot"]["source_id"] == broken["id"])
    request("/tasks/" + bad["id"] + "/cancel", "POST")
    assert request("/tasks/" + bad["id"])["status"] == "cancelled"
    report["checks"].append("queued cancellation persists")
    request("/control", "POST", {"paused": False})
    wait(lambda: request("/status")["active"])
    subprocess.run(["docker", "restart", container], check=True, capture_output=True)
    wait(lambda: request("/status"))
    report["checks"].append("container restart recovers persistent queue")
    wait(lambda: request("/tasks/" + good["id"])["status"] == "running")
    wait(lambda: request("/tasks/" + good["id"])["frames"] >= 5)
    request("/control", "POST", {"paused": True})
    wait(lambda: request("/tasks/" + good["id"])["status"] == "queued")
    report["checks"].append("pause interrupts and requeues active file")
    request("/control", "POST", {"paused": False})
    completed = wait(
        lambda: t if (t := request("/tasks/" + good["id"]))["status"] == "completed" else None, 600
    )
    assert completed["target_frames"] > 0
    smart = request("/clips")["items"]
    assert smart
    cross = next(
        c for c in smart if c["camera"] == "CROSS" and c["start_at"] < "2026-12-27T00:00:00" < c["end_at"]
    )
    for day in ["2026-12-26", "2026-12-27"]:
        assert cross["id"] in [c["id"] for c in request("/clips?day=" + day)["items"]]
    assert cross["audio"]
    report["checks"] += [
        "smart inference and audio export",
        "one cross-midnight clip searchable on both dates",
    ]
    for kind in ["video", "download", "thumbnail"]:
        with urllib.request.urlopen(BASE + "/api/clips/" + cross["id"] + "/" + kind, timeout=30) as r:
            assert r.status == 200
            if kind == "download":
                assert "attachment" in r.headers["Content-Disposition"]
    range_request = urllib.request.Request(
        BASE + "/api/clips/" + cross["id"] + "/video", headers={"Range": "bytes=0-1023"}
    )
    with urllib.request.urlopen(range_request) as r:
        assert r.status == 206 and len(r.read()) == 1024
    report["checks"].append("video range playback, thumbnail, named download")
    before = request("/tasks")["total"]
    request("/scan", "POST")
    assert request("/tasks")["total"] == before
    report["checks"].append("scan never duplicates completed or cancelled files")
    new = request("/queue", "POST", {"file_ids": [good["file_id"]], "force": True, "mode": "fine"})["items"][
        0
    ]["task_id"]
    fine = wait(lambda: t if (t := request("/tasks/" + new))["status"] == "completed" else None, 600)
    assert fine["reviewed_frames"] == fine["frames"]
    assert fine["target_frames"] > 0
    report["checks"].append("fine M processes every sampled frame and replaces generation")
    request("/tasks/" + bad["id"] + "/retry", "POST")
    failed = wait(lambda: t if (t := request("/tasks/" + bad["id"]))["status"] == "failed" else None, 400)
    assert failed["attempts"] == 3
    report["checks"].append("corrupt recording retries exactly three times then stops")
    report.update(
        smart=completed, fine=fine, failed=failed, status=request("/status"), clips=request("/clips")["items"]
    )
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print("Fixture acceptance passed:", len(report["checks"]), "checks", flush=True)


def production_run(output):
    report = {"checks": []}
    request(
        "/sources",
        "POST",
        dict(name="门口摄像头", camera="00", path="/recordings", output_path="/clips", enabled=True, recursive=True),
    )
    settings = request("/settings")
    request("/settings", "PUT", settings | {"scan_seconds": 5, "stable_seconds": 5})
    request("/scan", "POST")
    time.sleep(6)
    request("/scan", "POST")
    tasks = request("/tasks")["items"]
    assert len(tasks) == 5
    start = time.monotonic()
    while True:
        snapshot = request("/status")
        if snapshot["stats"]["tasks"].get("failed", 0):
            raise RuntimeError("A real recording failed")
        if snapshot["stats"]["tasks"].get("completed", 0) == 5:
            break
        active = snapshot.get("active")
        print(
            json.dumps(
                dict(
                    elapsed=round(time.monotonic() - start),
                    file=active["snapshot"]["relative_path"] if active else None,
                    stage=active["stage"] if active else None,
                    frames=active["frames"] if active else 0,
                    completed=snapshot["stats"]["tasks"].get("completed", 0),
                )
            ),
            flush=True,
        )
        time.sleep(20)
        if time.monotonic() - start > 5400:
            raise RuntimeError("Real recording acceptance timeout")
    request("/settings", "PUT", settings)
    report.update(
        elapsed_seconds=time.monotonic() - start,
        status=request("/status"),
        tasks=request("/tasks")["items"],
        clips=request("/clips")["items"],
        files=request("/files?limit=200")["items"],
    )
    manifest = json.loads(
        (Path(__file__).resolve().parents[1] / "benchmarks" / "real-manifest.json").read_text()
    )
    hashes = {f["relative_path"]: f["fingerprint"] for f in report["files"]}
    assert all(hashes.get(entry["name"]) == entry["sha256"] for entry in manifest)
    assert report["status"]["stats"]["processed_files"] == 5
    assert all(c["audio"] for c in report["clips"])
    for c in report["clips"]:
        for kind in ["video", "download"]:
            with urllib.request.urlopen(BASE + "/api/clips/" + c["id"] + "/" + kind) as r:
                assert r.status == 200
                if kind == "download":
                    assert "attachment" in r.headers["Content-Disposition"]
    report["checks"].append("all source hashes match the original manifest")
    report["checks"] += [
        "five real 4K HEVC/Opus recordings automatically discovered",
        "all five persistent smart tasks completed",
        "all exported clips retain audio and are downloadable",
        "default rules restored; container left running",
    ]
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print("Real recording acceptance passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["fixtures", "production"])
    parser.add_argument("--url", default="http://127.0.0.1:8090")
    parser.add_argument("--container", default="personcut-nas")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    BASE = args.url
    args.output.parent.mkdir(parents=True, exist_ok=True)
    wait(lambda: request("/status"), timeout=30)
    fixture_run(args.container, args.output) if args.phase == "fixtures" else production_run(args.output)
