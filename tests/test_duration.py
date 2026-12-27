"""Original duration totals, stable-file metadata caching and bounded background reads."""

import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from personcut.config import Config
from personcut.store import Store
from personcut.worker import Runtime


@pytest.fixture
def setup(tmp_path):
    camera = tmp_path / "storage" / "camera"
    camera.mkdir(parents=True)
    store = Store(tmp_path / "data" / "personcut.db", default_output=tmp_path / "exports")
    store.set_settings(store.settings() | {"auto_scan": False})
    source = store.save_source(dict(name="demo", camera="00", path=str(camera),
                                    enabled=True, recursive=True))
    runtime = Runtime(Config(data=tmp_path / "data", output=tmp_path / "exports",
                             roots=[tmp_path / "storage"], workers=False), store)
    return store, source, runtime, camera


def observe(store, source, name, size=10, now=1000):
    path = Path(source["path"]) / name
    store.observe_file(source["id"], name, path, size, 100_000_000_000, now - 120)
    return store.observe_file(source["id"], name, path, size, 100_000_000_000, now)


def reader(runtime):
    assert hasattr(runtime, "duration_reader"), "background duration caching has not been implemented"
    return runtime.duration_reader


def video(store, source, name="sample.mp4", now=1000):
    path = Path(source["path"]) / name
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=10",
                    "-t", "4", "-c:v", "libx264", str(path)], check=True)
    os.utime(path, ns=(100_000_000_000, 100_000_000_000))
    return observe(store, source, name, path.stat().st_size, now)


def test_totals_report_partial_coverage_and_exclude_missing_files(setup):
    store, source, _, _ = setup
    first = observe(store, source, "first.mp4")
    second = observe(store, source, "second.mp4", size=20)
    missing = observe(store, source, "missing.mp4", size=30)
    observe(store, source, "unknown.mp4", size=40)
    for file, seconds in [(first, 120.5), (second, 59.5), (missing, 1000)]:
        store.update_media(file["id"], seconds, "estimated", "hash")
    with store.db() as db:
        db.execute("UPDATE files SET missing=1 WHERE id=?", (missing["id"],))
    stats = store.stats()
    assert stats.get("source_seconds") == 180
    assert stats.get("source_duration_known") == 2
    assert stats.get("source_duration_pending") == 1
    assert stats["files"] == 3 and stats["source_bytes"] == 70


def test_empty_library_has_complete_zero_duration(setup):
    store, _, _, _ = setup
    stats = store.stats()
    assert stats.get("source_seconds") == 0
    assert stats.get("source_duration_known") == 0
    assert stats.get("source_duration_pending") == 0


def test_changed_file_invalidates_duration_and_rejects_old_worker_result(setup):
    store, source, _, _ = setup
    file = observe(store, source, "changed.mp4")
    store.update_media(file["id"], 10, "estimated", "hash")
    changed = store.observe_file(source["id"], file["relative_path"], file["path"],
                                 11, file["mtime_ns"], 1001)
    assert changed["duration"] is None
    assert not store.update_media(file["id"], 10, "estimated", "old-hash",
                                  file_signature=file["signature"])
    assert store.stats()["source_duration_pending"] == 1


def test_background_reads_unprocessed_video_once_and_persists_cache(setup):
    store, source, runtime, _ = setup
    file = video(store, source)
    assert reader(runtime).poll_once(now=1000)
    assert store.stats()["source_seconds"] == pytest.approx(4, abs=.1)
    assert store.stats()["source_duration_pending"] == 0
    assert not reader(runtime).poll_once(now=1001)
    reopened = Store(store.path)
    assert reopened.get_file(file["id"])["duration"] == pytest.approx(4, abs=.1)
    assert reopened.stats()["source_duration_pending"] == 0
    assert store.stats()["tasks"] == {}


def test_background_respects_stability_and_requires_two_observations(setup):
    store, source, runtime, camera = setup
    path = camera / "writing.mp4"
    path.write_bytes(b"still writing")
    os.utime(path, ns=(100_000_000_000, 100_000_000_000))
    store.observe_file(source["id"], path.name, path, path.stat().st_size, path.stat().st_mtime_ns, 1000)
    assert not reader(runtime).poll_once(now=1100)
    store.observe_file(source["id"], path.name, path, path.stat().st_size, path.stat().st_mtime_ns, 1020)
    assert not reader(runtime).poll_once(now=1030)


def test_change_during_read_does_not_publish_duration(setup):
    store, source, runtime, camera = setup
    file = video(store, source)

    def change(*args, **kwargs):
        with (camera / file["relative_path"]).open("ab") as stream:
            stream.write(b"new bytes")
        return 4

    duration_reader = reader(runtime)
    with patch("personcut.duration.probe_duration", side_effect=change):
        assert duration_reader.poll_once(now=1000)
    assert store.get_file(file["id"])["duration"] is None
    assert store.stats()["source_seconds"] == 0


def test_stale_database_version_cannot_receive_duration(setup):
    store, source, runtime, _ = setup
    file = video(store, source)

    def change(*args, **kwargs):
        store.observe_file(source["id"], file["relative_path"], file["path"],
                           file["size"] + 1, file["mtime_ns"], 1001)
        return 4

    duration_reader = reader(runtime)
    with patch("personcut.duration.probe_duration", side_effect=change):
        assert duration_reader.poll_once(now=1000)
    assert store.get_file(file["id"])["duration"] is None


def test_background_does_not_overwrite_detection_metadata(setup):
    store, source, runtime, _ = setup
    file = video(store, source)

    def detection_finishes(*args, **kwargs):
        store.update_media(file["id"], 4, "filename", "verified-hash",
                           file_signature=file["signature"])
        return 123

    with patch("personcut.duration.probe_duration", side_effect=detection_finishes):
        assert reader(runtime).poll_once(now=1000)
    saved = store.get_file(file["id"])
    assert saved["duration"] == 4
    assert saved["fingerprint"] == "verified-hash" and saved["clock_kind"] == "filename"


def test_bad_video_is_deferred_and_does_not_block_other_files(setup):
    store, source, runtime, camera = setup
    bad = camera / "bad.mp4"
    bad.write_bytes(b"not a video")
    os.utime(bad, ns=(100_000_000_000, 100_000_000_000))
    file = observe(store, source, bad.name, bad.stat().st_size, now=990)
    video(store, source, now=1000)
    duration_reader = reader(runtime)
    assert duration_reader.poll_once(now=1000)
    failed = store.get_file(file["id"])
    assert failed["duration"] is None and failed["duration_error"]
    assert failed["duration_retry_at"] > 1001
    assert duration_reader.poll_once(now=1001)
    assert store.stats()["source_seconds"] == pytest.approx(4, abs=.1)
    assert store.stats()["source_duration_pending"] == 1
    assert not duration_reader.poll_once(now=1002)


def test_running_detection_owns_metadata_read(setup):
    store, source, runtime, _ = setup
    file = video(store, source)
    store.enqueue(file["id"])
    task = store.claim_task()
    assert not reader(runtime).poll_once(now=1000)
    assert store.get_task(task["id"])["status"] == "running"


def test_queued_detection_is_unchanged_by_metadata_read(setup):
    store, source, runtime, _ = setup
    file = video(store, source)
    task = store.enqueue(file["id"])
    assert reader(runtime).poll_once(now=1000)
    assert store.get_task(task["id"])["status"] == "queued"
    assert store.stats()["source_duration_pending"] == 0


def test_disabled_source_is_not_read(setup):
    store, source, runtime, _ = setup
    video(store, source)
    store.save_source(source | {"enabled": False}, source["id"])
    assert not reader(runtime).poll_once(now=1000)


def test_symlink_cannot_read_outside_the_source(setup, tmp_path):
    store, source, runtime, camera = setup
    external = tmp_path / "external.mp4"
    external.write_bytes(b"private")
    os.utime(external, ns=(100_000_000_000, 100_000_000_000))
    (camera / "link.mp4").symlink_to(external)
    file = observe(store, source, "link.mp4", external.stat().st_size)
    assert reader(runtime).poll_once(now=1000)
    assert store.get_file(file["id"])["duration"] is None
    assert store.get_file(file["id"])["duration_error"]


def test_paused_processing_also_pauses_background_reads(setup):
    store, source, runtime, _ = setup
    video(store, source)
    store.set_paused(True)
    assert not reader(runtime).poll_once(now=1000)


def test_probe_timeout_terminates_subprocess(setup):
    from personcut import media

    assert hasattr(media, "probe_duration"), "bounded duration probe has not been implemented"
    popen = subprocess.Popen
    processes = []

    def delayed(command, **kwargs):
        process = popen([sys.executable, "-c", "import time; time.sleep(10)"], **kwargs)
        processes.append(process)
        return process

    start = time.monotonic()
    with patch("personcut.media.subprocess.Popen", side_effect=delayed):
        with pytest.raises(RuntimeError, match="超时"):
            media.probe_duration("unused.mp4", timeout=.2)
    assert time.monotonic() - start < 3
    assert processes[0].poll() is not None


def test_probe_stop_interrupts_without_reading(setup):
    from personcut import media

    assert hasattr(media, "probe_duration"), "bounded duration probe has not been implemented"

    def stop():
        raise media.Interrupted()

    with pytest.raises(media.Interrupted):
        media.probe_duration("unused.mp4", check=stop)


def test_shutdown_interrupts_background_probe_without_error_record(setup):
    store, source, runtime, _ = setup
    file = video(store, source)
    runtime.stop_event.set()
    assert not reader(runtime).poll_once(now=1000)
    assert not store.get_file(file["id"]).get("duration_error")


@pytest.mark.parametrize("action", ["pause", "shutdown"])
def test_pause_or_shutdown_terminates_inflight_background_probe(setup, action):
    store, source, runtime, _ = setup
    file = video(store, source)
    popen = subprocess.Popen
    processes = []

    def delayed(command, **kwargs):
        process = popen([sys.executable, "-c", "import time; time.sleep(10)"], **kwargs)
        processes.append(process)
        if action == "pause":
            store.set_paused(True)
        else:
            runtime.stop_event.set()
        return process

    start = time.monotonic()
    with patch("personcut.media.subprocess.Popen", side_effect=delayed):
        assert not reader(runtime).poll_once(now=1000)
    assert time.monotonic() - start < 3 and processes[0].poll() is not None
    saved = store.get_file(file["id"])
    assert saved["duration"] is None and not saved["duration_error"]


def test_schema_two_migration_preserves_verified_duration_and_discards_stale_value(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as db:
        db.executescript("""
          CREATE TABLE files(id TEXT PRIMARY KEY, source_id TEXT NOT NULL, relative_path TEXT NOT NULL,
            path TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, signature TEXT NOT NULL,
            stable_since REAL NOT NULL, seen_at REAL NOT NULL, missing INTEGER DEFAULT 0,
            fingerprint TEXT, duration REAL, clock_kind TEXT, UNIQUE(source_id,relative_path));
          INSERT INTO files VALUES('known','source','known.mp4','/camera/known.mp4',10,1,'a',0,1,0,'hash',4,'estimated');
          INSERT INTO files VALUES('stale','source','stale.mp4','/camera/stale.mp4',20,2,'b',0,1,0,NULL,9,'estimated');
          INSERT INTO files VALUES('empty','source','empty.mp4','/camera/empty.mp4',20,2,'c',0,1,0,'',9,'estimated');
        """)
    store = Store(path)
    assert store.stats().get("source_seconds") == 4
    assert store.stats().get("source_duration_pending") == 2
    with store.db() as db:
        assert db.execute("SELECT duration FROM files WHERE id='stale'").fetchone()[0] is None


def test_status_returns_cached_totals_without_video_io(setup):
    from fastapi.testclient import TestClient

    from personcut.app import create_app

    store, source, runtime, _ = setup
    file = observe(store, source, "known.mp4")
    store.update_media(file["id"], 4, "estimated", "hash")
    with TestClient(create_app(runtime.config)) as client:
        for _ in range(3):
            stats = client.get("/api/status").json()["stats"]
            assert stats.get("source_seconds") == 4
            assert stats.get("source_duration_pending") == 0
