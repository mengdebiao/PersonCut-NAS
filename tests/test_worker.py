import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


class WorkerTests(unittest.TestCase):
    def test_animal_thumbnail_and_actual_labels_refresh_without_reencoding_on_recheck(self):
        from personcut.config import Config
        from personcut.store import Store
        from personcut.worker import Runtime

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            recordings = root / "recordings"
            recordings.mkdir()
            for color, seconds in [("black", "5"), ("white", "3")]:
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                                f"color=c={color}:size=160x90:rate=10", "-t", seconds,
                                "-c:v", "libx264", str(root / (color + ".mp4"))], check=True)
            inputs = root / "inputs.txt"
            inputs.write_text("file 'black.mp4'\nfile 'white.mp4'\n")
            path = recordings / "00_20261028120000_20261028120008.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(inputs),
                            "-c", "copy", str(path)], check=True)
            store = Store(root / "data/personcut.db")
            source = store.save_source(dict(name="测试", camera="00", path=str(recordings),
                                            output_path=str(root / "out"), enabled=True, recursive=True,
                                            targets=["vehicle", "animal"]))
            stat = path.stat()
            file = store.observe_file(source["id"], path.name, str(path), stat.st_size, stat.st_mtime_ns, 0)
            runtime = Runtime(Config(data=root / "data", storage_root=root, workers=False), store)
            hits = [5, 6, 7]
            vehicle_hits = [6]

            def analyze(*args, targets):
                self.assertEqual(targets, ["vehicle", "animal"])
                return dict(frames=8, reviewed_frames=8, target_frames=len(set(hits + vehicle_hits)),
                            target_times={"animal": hits, "vehicle": vehicle_hits}, segments=[(0, 8)])

            runtime.analyzer = SimpleNamespace(analyze=analyze)

            def recheck():
                store.enqueue(file["id"], force=True, rules=store.settings() | {"before_seconds": 5})
                task = store.claim_task()
                runtime.process(task)
                completed = store.get_task(task["id"])
                self.assertEqual(completed["status"], "completed")
                self.assertGreater(completed["processing_seconds"],
                                   completed["analysis"]["visual_seconds"] + completed["analysis"]["export_seconds"])
                return store.list_clips()["items"][0]

            def brightness(clip):
                result = subprocess.run(["ffmpeg", "-v", "error", "-i",
                                         str(runtime.config.data / clip["thumbnail"]), "-frames:v", "1",
                                         "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
                                        capture_output=True, check=True)
                self.assertTrue(result.stdout)
                return sum(result.stdout) / len(result.stdout)

            first = recheck()
            self.assertGreater(brightness(first), 240, "poster must come from detected frames after 5 seconds")
            self.assertEqual(first["targets"], ["vehicle", "animal"])
            video = root / "out" / first["path"]
            mtime = video.stat().st_mtime_ns
            hits[:] = [0, 1]
            vehicle_hits.clear()
            second = recheck()
            self.assertEqual(first["id"], second["id"])
            self.assertEqual(second["targets"], ["animal"])
            self.assertEqual(store.list_clips(target="vehicle")["total"], 0)
            self.assertEqual(video.stat().st_mtime_ns, mtime)
            self.assertLess(brightness(second), 10, "changed detected frame must refresh the cached poster")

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
            source = store.save_source(dict(name='x', camera='00', path=str(recordings), enabled=True, recursive=True, output_path=str((root / "out").resolve())))
            stat = path.stat()
            file = store.observe_file(source["id"], path.name, str(path), stat.st_size, stat.st_mtime_ns, 0)
            runtime = Runtime(
                Config(data=root / 'data', workers=False, storage_root=root), store
            )
            # Isolate the external ML prediction; SQLite, task lifecycle and FFmpeg exports are real.
            runtime.analyzer = SimpleNamespace(
                analyze=lambda *args, **kwargs: dict(
                    frames=2, reviewed_frames=1, target_frames=1, target_times={"person": [1]}, segments=[(0, 1)]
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
