"""Global concurrency is bounded; individual task state remains independent."""

import json
import queue
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from personcut.app import create_app
from personcut.config import Config
from personcut.store import Store
from personcut.worker import Runtime


def test_parallel_exports_reserve_distinct_paths_for_the_same_camera_and_time(tmp_path, monkeypatch):
    from personcut import media

    source = tmp_path / "source.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=10",
                    "-t", "2", "-c:v", "libx264", str(source)], check=True)
    original_write = media.atomic_json

    def delayed_reservation(path, value):
        if value.get("state") == "reserved":
            # Let every exporter observe the unused name before the first write.
            time.sleep(.05)
        original_write(path, value)

    monkeypatch.setattr(media, "atomic_json", delayed_reservation)
    ready = threading.Barrier(4)

    def export(index):
        exporter = media.Exporter(tmp_path / "out", tmp_path / "data")
        ready.wait(timeout=3)
        return exporter.export(source, "same-camera", datetime(2026, 12, 29), (0, 1),
                               str(index), lambda: None, thumbnail_time=0)

    with ThreadPoolExecutor(max_workers=4) as pool:
        clips = list(pool.map(export, range(4)))
    assert len({clip["path"] for clip in clips}) == 4
    assert len(list((tmp_path / "out").rglob("*.mp4"))) == 4
    for clip in clips:
        output = tmp_path / "out" / clip["path"]
        record = json.loads(media.export_record_path(tmp_path / "data", output).read_text())
        assert record["id"] == clip["id"]
        assert record["sha256"] == media.fingerprint(output)
        assert (tmp_path / "data" / Path(clip["thumbnail"])).exists()


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path / "data/state.db")
    result.set_settings(result.settings() | {"auto_scan": False})
    source = result.save_source(dict(name="test", camera="test", path=str(tmp_path / "camera"),
                                    output_path=str(tmp_path / "out"), enabled=True, recursive=False))
    for index in range(8):
        path = tmp_path / "camera" / f"{index}.mp4"
        file = result.observe_file(source["id"], path.name, str(path), 1024, 1, 1)
        result.enqueue(file["id"])
    return result


def test_default_and_old_settings_keep_one_slot(store):
    assert store.settings()["task_concurrency"] == 1
    store.set_settings({"mode": "fine"})
    assert store.settings()["task_concurrency"] == 1
    assert store.claim_task() is not None
    assert store.claim_task() is None


@pytest.mark.parametrize("cap", [2, 3, 4])
def test_parallel_claims_obey_global_capacity(store, cap):
    store.set_settings(store.settings() | {"task_concurrency": cap})
    with ThreadPoolExecutor(max_workers=8) as pool:
        claimed = list(pool.map(lambda _: store.claim_task(), range(8)))
    ids = [task["id"] for task in claimed if task]
    assert len(ids) == len(set(ids)) == cap
    assert store.list_tasks(status="running")["total"] == cap


def test_lowering_limit_finishes_existing_work_before_new_claims(store):
    store.set_settings(store.settings() | {"task_concurrency": 4})
    active = [store.claim_task(worker_index=i) for i in range(4)]
    store.set_settings(store.settings() | {"task_concurrency": 1})
    assert store.list_tasks(status="running")["total"] == 4
    for task in active[:3]:
        store.finish_task(task["id"], [])
        assert store.claim_task() is None
    store.finish_task(active[3]["id"], [])
    assert store.claim_task(worker_index=1) is None
    assert store.claim_task() is not None


def test_pause_is_checked_atomically_for_background_claims(store):
    store.set_paused(True)
    assert store.claim_task(respect_pause=True) is None
    store.set_paused(False)
    assert store.claim_task(respect_pause=True) is not None


def test_cancelled_running_file_cannot_be_rechecked_in_parallel(store):
    store.set_settings(store.settings() | {"task_concurrency": 2})
    old = store.claim_task()
    store.cancel_task(old["id"])
    new = store.enqueue(old["file_id"], force=True)
    other = store.claim_task()
    assert other["file_id"] != old["file_id"]
    store.finish_task(other["id"], [])
    # Finish every other queued file; the recheck stays waiting for its old worker.
    while task := store.claim_task():
        assert task["file_id"] != old["file_id"]
        store.finish_task(task["id"], [])
    assert store.get_task(new["id"])["status"] == "queued"
    store.interrupt_task(old["id"], cancelled=True)
    assert store.claim_task()["id"] == new["id"]


def test_parallel_clocks_checkpoint_retry_and_restart_independently(store, monkeypatch):
    seconds = [100.0]
    monkeypatch.setattr("personcut.store.time.monotonic", lambda: seconds[0])
    store.set_settings(store.settings() | {"task_concurrency": 3})
    first = store.claim_task()
    seconds[0] += 10
    second = store.claim_task()
    seconds[0] += 5
    third = store.claim_task()
    store.update_task(first["id"], progress=.5)
    store.update_task(second["id"], progress=.2)
    assert [store.get_task(t["id"])["processing_seconds"] for t in (first, second, third)] == [15, 5, 0]
    store.fail_task(first["id"], "retry")
    store.cancel_task(second["id"])
    store.interrupt_task(second["id"], cancelled=True)
    seconds[0] += 2
    store.update_task(third["id"], progress=.5)
    # A new Store has no monotonic clocks: downtime must never enter the total.
    restarted = Store(store.path)
    seconds[0] += 3600
    restarted.recover()
    assert [restarted.get_task(t["id"])["processing_seconds"] for t in (first, second, third)] == [15, 5, 2]
    resumed = restarted.claim_task(now=10**12)
    prior = resumed["processing_seconds"]
    seconds[0] += 4
    restarted.finish_task(resumed["id"], [])
    assert restarted.get_task(resumed["id"])["processing_seconds"] == prior + 4


def test_settings_validation_and_all_active_tasks(tmp_path):
    app = create_app(Config(data=tmp_path / "data", storage_root=tmp_path, workers=False))
    with TestClient(app) as client:
        settings = client.get("/api/settings").json()
        assert settings["task_concurrency"] == 1
        for value in [0, 5, 1.5, True, "2"]:
            assert client.put("/api/settings", json=settings | {"task_concurrency": value}).status_code == 422
        for value in [1, 2, 3, 4]:
            response = client.put("/api/settings", json=settings | {"task_concurrency": value})
            assert response.status_code == 200, response.text
            assert response.json()["task_concurrency"] == value
        assert app.state.runtime.wake.is_set()
        result = app.state.store
        source = result.save_source(dict(name="test", camera="test", path=str(tmp_path / "camera"),
                                        output_path=str(tmp_path / "out"), enabled=True, recursive=False))
        for i in range(4):
            file = result.observe_file(source["id"], f"{i}.mp4", str(tmp_path / f"{i}.mp4"), 1, 1, 1)
            result.enqueue(file["id"])
            assert result.claim_task()
        result.set_settings(settings)
        status = client.get("/api/status").json()
        assert len(status["active_tasks"]) == 4
        assert status["active"] == status["active_tasks"][0]
        response = client.post("/api/sources", json=dict(name="test2", camera="test2", path="/camera2",
                               output_path="/out", rules={"task_concurrency": 2}))
        assert response.status_code == 422


@pytest.mark.parametrize("cap", [1, 2, 3, 4])
def test_runtime_uses_stable_slots_and_independent_model_pairs(store, tmp_path, monkeypatch, cap):
    store.set_settings(store.settings() | {"task_concurrency": cap})
    created_visual, created_audio = [], []

    def visual(*args):
        model = object()
        created_visual.append(model)
        return model

    def audio(*args):
        model = object()
        created_audio.append(model)
        return model

    monkeypatch.setattr("personcut.worker.Analyzer", visual)
    monkeypatch.setattr("personcut.worker.AudioAnalyzer", audio)
    runtime = Runtime(Config(data=tmp_path / "data", storage_root=tmp_path), store)
    entered = queue.Queue()
    release = threading.Event()

    def process(task, *, analyzer=None, audio_analyzer=None):
        entered.put((task, analyzer or runtime.analyzer, audio_analyzer or runtime.audio_analyzer))
        assert release.wait(5)
        store.finish_task(task["id"], [])

    monkeypatch.setattr(runtime, "process", process)
    runtime.start()
    try:
        active = [entered.get(timeout=3) for _ in range(cap)]
        assert store.list_tasks(status="running")["total"] == cap
        assert len({id(item[1]) for item in active}) == cap
        assert len({id(item[2]) for item in active}) == cap
        assert len(created_visual) == len(created_audio) == cap
        release.set()
        next_task = entered.get(timeout=3)
        assert next_task[1] in [item[1] for item in active]
        assert len(created_visual) == len(created_audio) == cap
    finally:
        release.set()
        runtime.stop()
    assert all(not thread.is_alive() for thread in runtime.threads)


def test_scheduler_errors_do_not_leave_a_claimed_task_running(store, tmp_path, monkeypatch):
    runtime = Runtime(Config(data=tmp_path / "data", storage_root=tmp_path), store)
    entered = threading.Event()

    def broken(task):
        runtime.stop_event.set()
        entered.set()
        raise RuntimeError("test scheduler failure")

    monkeypatch.setattr(runtime, "process", broken)
    thread = threading.Thread(target=runtime.work)
    thread.start()
    assert entered.wait(3)
    thread.join(timeout=3)
    assert not thread.is_alive()
    assert store.list_tasks(status="running")["total"] == 0
    assert "test scheduler failure" in runtime.worker_error


def wait_until(predicate):
    deadline = time.monotonic() + 3
    while not predicate():
        assert time.monotonic() < deadline, "background state did not converge"
        threading.Event().wait(.01)


def test_running_scheduler_can_raise_limit_cancel_one_and_pause_all(store, tmp_path, monkeypatch):
    entered = queue.Queue()
    release = threading.Event()

    class GatedAnalyzer:
        def __init__(self, *args):
            pass

        def analyze(self, path, duration, rules, check, progress, **kwargs):
            entered.put(path)
            while not release.wait(.01):
                check()
            check()
            return dict(frames=1, reviewed_frames=0, target_frames=0, target_times={}, segments=[])

    for task in store.list_tasks()["items"]:
        path = tmp_path / "camera" / task["relative_path"]
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x" * 1024)
        # Keep snapshots exact while using deterministic fake inference and probe.
        with store.db() as db:
            db.execute("UPDATE files SET mtime_ns=? WHERE id=?", (path.stat().st_mtime_ns, task["file_id"]))
            snapshot = task["snapshot"] | {"mtime_ns": path.stat().st_mtime_ns}
            db.execute("UPDATE tasks SET snapshot=? WHERE id=?", (json.dumps(snapshot), task["id"]))
    monkeypatch.setattr("personcut.worker.Analyzer", GatedAnalyzer)
    monkeypatch.setattr("personcut.worker.probe", lambda _: dict(duration=12, audio=False))
    runtime = Runtime(Config(data=tmp_path / "data", storage_root=tmp_path), store)
    monkeypatch.setattr(runtime.duration_reader, "poll_once", lambda: False)
    runtime.start()
    try:
        entered.get(timeout=3)
        assert store.list_tasks(status="running")["total"] == 1
        store.set_settings(store.settings() | {"task_concurrency": 4})
        runtime.wake.set()
        for _ in range(3):
            entered.get(timeout=3)
        active = store.list_tasks(status="running")["items"]
        assert len(active) == 4
        cancelled = active[0]
        store.cancel_task(cancelled["id"])
        entered.get(timeout=3)
        assert store.get_task(cancelled["id"])["status"] == "cancelled"
        for task in active[1:]:
            assert store.get_task(task["id"])["status"] == "running"
        store.set_paused(True)
        wait_until(lambda: store.list_tasks(status="running")["total"] == 0)
        assert store.list_tasks(status="cancelled")["total"] == 1
        assert store.list_tasks(status="queued")["total"] == 7
    finally:
        release.set()
        runtime.stop()
    assert all(not thread.is_alive() for thread in runtime.threads)


def test_a_healthy_slot_does_not_clear_another_slots_scheduler_error(store, tmp_path, monkeypatch):
    store.set_settings(store.settings() | {"task_concurrency": 2})
    runtime = Runtime(Config(data=tmp_path / "data", storage_root=tmp_path), store)

    def claim(*args, worker_index=0, **kwargs):
        if worker_index == 1:
            raise RuntimeError("second slot unavailable")
        runtime.stop_event.set()
        runtime.wake.set()
        return None

    monkeypatch.setattr(store, "claim_task", claim)
    failing = threading.Thread(target=runtime.work, args=(1,))
    failing.start()
    try:
        wait_until(lambda: runtime.worker_error is not None)
        runtime.work(0)
    finally:
        runtime.stop_event.set()
        runtime.wake.set()
        failing.join(timeout=3)
    assert "second slot unavailable" in runtime.worker_error
