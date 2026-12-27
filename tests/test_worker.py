import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


class WorkerTests(unittest.TestCase):
    def test_identical_intervals_reuse_exports_across_detection_modes(self):
        from personcut.config import Config
        from personcut.store import Store
        from personcut.worker import Runtime

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            recordings = root / "recordings"
            recordings.mkdir()
            path = recordings / "00_20261028120000_20261028120002.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=size=160x90:rate=10",
                    "-t",
                    "2",
                    "-c:v",
                    "libx264",
                    str(path),
                ],
                check=True,
            )
            store = Store(root / "data" / "state.db")
            source = store.save_source(
                dict(name="x", camera="00", path=str(recordings), enabled=True, recursive=True)
            )
            stat = path.stat()
            file = store.observe_file(source["id"], path.name, str(path), stat.st_size, stat.st_mtime_ns, 0)
            runtime = Runtime(
                Config(data=root / "data", output=root / "out", roots=[recordings], workers=False), store
            )
            # Isolate the external ML prediction; SQLite, task lifecycle and FFmpeg exports are real.
            runtime.analyzer = SimpleNamespace(
                analyze=lambda *args: dict(
                    frames=2, reviewed_frames=1, person_frames=1, person_times=[1], segments=[(0, 1)]
                )
            )
            store.enqueue(file["id"])
            runtime.process(store.claim_task())
            first = store.list_clips()["items"][0]
            mtime = (root / "out" / first["path"]).stat().st_mtime_ns
            store.enqueue(file["id"], force=True, rules=store.settings() | {"mode": "fine"})
            runtime.process(store.claim_task())
            second = store.list_clips()["items"][0]
            self.assertEqual(first["id"], second["id"])
            self.assertEqual((root / "out" / second["path"]).stat().st_mtime_ns, mtime)
            self.assertEqual(len(list((root / "out").rglob("*.mp4"))), 1)
            self.assertEqual(second["rules"]["mode"], "fine")
