import hashlib
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from personcut.config import Config
from personcut.store import Store
from personcut.worker import Runtime


class CleanupSchedulerTests(unittest.TestCase):
    def test_due_cleanup_runs_while_another_video_is_being_analyzed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recordings = root / "camera"
            recordings.mkdir()
            original = recordings / "completed.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=10",
                "-t", "1", "-c:v", "libx264", str(original),
            ], check=True)
            os.utime(original, (time.time() - 120, time.time() - 120))
            active = recordings / "active.mp4"
            active.write_bytes(original.read_bytes())
            store = Store(root / "data" / "personcut.db")
            store.set_settings(store.settings() | {
                "auto_scan": False, "delete_originals": True, "cleanup_delay_minutes": 1,
            })
            source = store.save_source(dict(name="测试", camera="TEST", path=str(recordings),
                                             output_path=str(root / "out"), enabled=True, recursive=True))
            files = []
            for path in [original, active]:
                stat = path.stat()
                files.append(store.observe_file(source["id"], path.name, str(path), stat.st_size,
                                                stat.st_mtime_ns, 0))
            store.enqueue(files[0]["id"])
            completed = store.claim_task()
            store.update_task(completed["id"], analysis=dict(frames=1, target_frames=0, target_times={"person": []}, segments=[]))
            stat = original.stat()
            store.finish_task(completed["id"], [], cleanup=dict(
                digest=hashlib.sha256(original.read_bytes()).hexdigest(), device=stat.st_dev, inode=stat.st_ino,
            ))
            queued = store.enqueue(files[1]["id"])
            runtime = Runtime(Config(data=root / "data", storage_root=root, workers=False), store)
            entered, release = threading.Event(), threading.Event()

            def analyze(*args, **kwargs):
                entered.set()
                if not release.wait(8):
                    raise RuntimeError("test did not release analysis")
                return dict(frames=1, reviewed_frames=0, target_frames=0, target_times={"person": []}, segments=[])

            runtime.analyzer = SimpleNamespace(analyze=analyze)
            runtime.start()
            try:
                self.assertTrue(entered.wait(3))
                with store.db() as db:
                    db.execute("UPDATE original_cleanup SET ready_at=?", (time.time() - 1,))
                deadline = time.monotonic() + 3
                while store.stats()["cleanup"]["deleted"] != 1 and time.monotonic() < deadline:
                    threading.Event().wait(0.05)
                self.assertFalse(original.exists(), "analysis must not block due cleanup")
                self.assertTrue(active.exists())
                self.assertEqual(store.get_task(queued["id"])["status"], "running")
                self.assertEqual(store.stats()["cleanup"]["deleted"], 1)
            finally:
                release.set()
                runtime.stop()


if __name__ == "__main__":
    unittest.main()
