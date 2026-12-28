"""Mount-relative paths, durable destinations and historical media access."""

import subprocess
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from personcut.app import create_app
from personcut.config import Config


@pytest.fixture
def storage(tmp_path):
    root = tmp_path / "storage"
    (root / "camera").mkdir(parents=True)
    (root / "test").mkdir()
    config = Config(data=tmp_path / 'data', storage_root=root, storage_host_path='/volume1/videos', workers=False)
    with TestClient(create_app(config)) as client:
        yield root, client, client.app.state.store, client.app.state.runtime


def add(client, **changes):
    return client.post("/api/sources", json=dict(name="门口", camera="00", path="/camera",
                                                output_path="/test") | changes)


def test_mount_root_and_browsing(storage):
    root, client, _, _ = storage
    assert client.get("/api/status").json()["storage"]["host_path"] == "/volume1/videos"
    response = add(client)
    assert response.status_code == 201, response.text
    assert response.json()["path"] == "/camera"
    assert response.json()["output_path"] == "/test"
    listing = client.get("/api/browse", params={"path": "/"}).json()
    assert listing["path"] == "/" and listing["parent"] is None
    assert {x["path"] for x in listing["items"]} == {"/camera", "/test"}
    assert client.get("/api/browse", params={"path": "/camera"}).json()["parent"] == "/"
    assert add(client, path="/", output_path="/test").status_code == 422
    assert root.is_dir()


@pytest.mark.parametrize("path", ["/../outside", "/camera/../../outside", "//etc", "relative", "/camera/../test"])
def test_rejects_ambiguous_and_traversal_paths(storage, path):
    _, client, _, _ = storage
    assert add(client, path=path).status_code == 422
    assert client.get("/api/browse", params={"path": path}).status_code == 422


def test_output_validation_and_symlink_escape(storage):
    root, client, _, _ = storage
    (root / "escape").symlink_to(root.parent, target_is_directory=True)
    for output in ["/", "/camera", "/camera/clips", "/escape/clips", "/../outside"]:
        response = add(client, output_path=output)
        assert response.status_code == 422, (output, response.text)
    assert add(client, path="/escape", output_path="/test").status_code == 422
    (root / "other").mkdir()
    assert add(client, output_path="/new/clips").status_code == 201
    assert (root / "new/clips").is_dir()
    assert add(client, name="第二台", path="/other", output_path="/camera/export").status_code == 422


def test_unmounted_clip_directory_cannot_be_served(storage):
    root, client, store, _ = storage
    source = add(client).json()
    file = store.observe_file(source["id"], "sample.mp4", root / "camera/sample.mp4", 10, 1, 0)
    task = store.enqueue(file["id"])
    outside = root.parent / "unmounted"
    outside.mkdir(exist_ok=True)
    (outside / "clip.mp4").write_bytes(b"outside mounted storage")
    clip = dict(id="outside", path="clip.mp4", thumbnail="clip.jpg", name="clip.mp4", camera="00",
                start_at="2026-12-27T12:00:00.000", end_at="2026-12-27T12:00:01.000",
                start=0, end=1, duration=1, size=10, audio=False, targets=["person"])
    store.finish_task(task["id"], [clip])
    with store.db() as db:
        db.execute("UPDATE clips SET output_root=? WHERE id=?", (str(outside), clip["id"]))
    assert client.get("/api/clips/outside/video").status_code == 404


def test_thumbnail_cannot_escape_application_thumbnail_directory(storage):
    root, client, store, runtime = storage
    source = add(client).json()
    file = store.observe_file(source["id"], "sample.mp4", root / "camera/sample.mp4", 10, 1, 0)
    task = store.enqueue(file["id"])
    data = runtime.config.data
    (data / "thumbnails").mkdir()
    (data / "private.jpg").write_bytes(b"private application data")
    (data / "thumbnails/escape.jpg").symlink_to(data / "private.jpg")
    clip = dict(id="escape", path="clip.mp4", thumbnail="thumbnails/escape.jpg", name="clip.mp4", camera="00",
                start_at="2026-12-27T12:00:00.000", end_at="2026-12-27T12:00:01.000",
                start=0, end=1, duration=1, size=10, audio=False, targets=["person"])
    store.finish_task(task["id"], [clip])
    for value in ["thumbnails/escape.jpg", "thumbnails/../private.jpg", "private.jpg", str(data / "private.jpg")]:
        with store.db() as db:
            db.execute("UPDATE clips SET thumbnail=? WHERE id=?", (value, clip["id"]))
        assert client.get("/api/clips/escape/thumbnail").status_code == 404


def test_source_outside_current_mount_can_be_reconfigured(storage):
    root, client, store, _ = storage
    source = store.save_source(dict(name="门口", camera="00", path=str(root.parent / "unmounted"),
                                   output_path=str(root / "test"), enabled=True, recursive=True))
    shown = client.get("/api/status").json()["sources"][0]
    assert shown["path"] == "" and "挂载范围" in shown["error"]
    response = client.put("/api/sources/" + source["id"], json=dict(
        name="门口", camera="00", path="/camera", output_path="/test"))
    assert response.status_code == 200
    assert response.json()["path"] == "/camera"


def test_output_symlink_replacement_keeps_original_and_rejects_playback(storage):
    root, client, store, runtime = storage
    source = add(client).json()
    path = root / "camera/00_20261028120000_20261028120002.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=10",
                    "-t", "2", "-c:v", "libx264", str(path)], check=True)
    stat = path.stat()
    file = store.observe_file(source["id"], path.name, str(path), stat.st_size, stat.st_mtime_ns, 0)
    store.enqueue(file["id"])
    runtime.analyzer = SimpleNamespace(analyze=lambda *args, **kwargs: dict(
        frames=2, reviewed_frames=1, target_frames=1, target_times={"person": [0]}, segments=[(0, 1)]))
    runtime.process(store.claim_task())
    clip = store.list_clips()["items"][0]
    (root / "test").rename(root / "previous-test")
    outside = root.parent / "outside"
    outside.mkdir()
    (root / "test").symlink_to(outside, target_is_directory=True)
    assert client.get(f"/api/clips/{clip['id']}/video").status_code == 404
    assert path.exists() and list(outside.iterdir()) == []
    store.enqueue(file["id"], force=True)
    runtime.process(store.claim_task())
    assert store.list_tasks()["items"][0]["status"] == "retrying"
    assert path.exists() and list(outside.iterdir()) == []


def test_output_root_slash_is_allowed_for_disjoint_mapped_source(tmp_path):
    from personcut.paths import StoragePaths

    root = tmp_path / "storage"
    root.mkdir()
    paths = StoragePaths(root)
    assert paths.resolve("/") == root
    assert paths.display(root) == "/"


def test_output_snapshot_playback_and_cleanup_survive_destination_change(storage):
    root, client, store, runtime = storage
    source = add(client).json()
    path = root / "camera/00_20261028120000_20261028120002.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10",
                    "-t", "2", "-c:v", "libx264", str(path)], check=True)
    stat = path.stat()
    file = store.observe_file(source["id"], path.name, str(path), stat.st_size, stat.st_mtime_ns, 0)
    store.set_settings(store.settings() | {"delete_originals": True})
    queued = store.enqueue(file["id"])
    assert queued["snapshot"]["output_path"] == str(root / "test")
    response = client.put("/api/sources/" + source["id"], json=dict(name="门口", camera="00", path="/camera",
                                                                  output_path="/new"))
    assert response.status_code == 200, response.text
    runtime.analyzer = SimpleNamespace(analyze=lambda *args, **kwargs: dict(
        frames=2, reviewed_frames=1, target_frames=1, target_times={"person": [0]}, segments=[(0, 1)]))
    runtime.process(store.claim_task())
    assert store.get_task(queued["id"])["status"] == "completed"
    old = store.list_clips()["items"][0]
    assert old["output_root"] == str(root / "test")
    assert client.get(f"/api/clips/{old['id']}/video").status_code == 200
    assert client.get(f"/api/clips/{old['id']}/thumbnail").status_code == 200
    assert client.get(f"/api/clips/{old['id']}/download").status_code == 200
    assert all(path.suffix == ".mp4" for path in (root / "test").rglob("*") if path.is_file())
    # A changed destination generates its own identity instead of repointing the old clip.
    store.set_settings(store.settings() | {"delete_originals": False})
    store.enqueue(file["id"], force=True)
    runtime.process(store.claim_task())
    new = store.list_clips()["items"][0]
    assert new["id"] != old["id"] and new["output_root"] == str(root / "new")
    assert client.get(f"/api/clips/{old['id']}/video").status_code == 200
    # Reopen the durable database and serve the previous destination after a restart.
    # A new application reads the same persisted state; do not acquire a second worker lock.
    restarted = TestClient(create_app(runtime.config))
    try:
        assert restarted.get(f"/api/clips/{old['id']}/video").status_code == 200
        assert restarted.get(f"/api/clips/{old['id']}/thumbnail").status_code == 200
    finally:
        restarted.close()
    # The first cleanup is superseded by reprocessing: it cannot delete the source.
    runtime.cleanup_originals(now=time.time() + 3700)
    assert path.exists()


def test_cleanup_uses_snapshotted_output_not_current_source(storage):
    root, client, store, runtime = storage
    source = add(client).json()
    path = root / "camera/00_20261028120000_20261028120002.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=10",
                    "-t", "2", "-c:v", "libx264", str(path)], check=True)
    stat = path.stat()
    file = store.observe_file(source["id"], path.name, str(path), stat.st_size, stat.st_mtime_ns, 0)
    store.set_settings(store.settings() | {"delete_originals": True})
    store.enqueue(file["id"])
    runtime.analyzer = SimpleNamespace(analyze=lambda *args, **kwargs: dict(
        frames=2, reviewed_frames=1, target_frames=1, target_times={"person": [0]}, segments=[(0, 1)]))
    runtime.process(store.claim_task())
    assert client.put("/api/sources/" + source["id"], json=dict(name="门口", camera="00", path="/camera",
                                                             output_path="/new")).status_code == 200
    runtime.cleanup_originals(now=time.time() + 3700)
    assert not path.exists()
    assert store.list_files()["items"][0]["cleanup_status"] == "deleted"
    clip = store.list_clips()["items"][0]
    assert client.get(f"/api/clips/{clip['id']}/video").status_code == 200
