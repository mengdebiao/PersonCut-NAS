import json
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path


class MediaTests(unittest.TestCase):
    def test_export_directory_symlink_cannot_write_outside_output(self):
        from datetime import datetime

        from personcut.media import Exporter

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "out").mkdir()
            (root / "external").mkdir()
            (root / "out" / "00").symlink_to(root / "external", target_is_directory=True)
            with self.assertRaises(ValueError):
                Exporter(root / "out", root / "data").export(
                    root / "source.mp4", "00", datetime(2026, 10, 28), (0, 1), "id", lambda: None,
                    thumbnail_time=0
                )
            self.assertEqual(list((root / "external").iterdir()), [])

    def test_exact_export_audio_naming_and_crash_reuse(self):
        from personcut.media import Exporter, export_record_path, probe

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "00_20261028235930_20261029000030.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=160x90:rate=10",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440",
                    "-t",
                    "4",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    str(source),
                ],
                check=True,
            )
            exporter = Exporter(root / "out", root / "data")
            clip = exporter.export(
                source, "00", datetime(2026, 10, 28, 23, 59, 58), (1.1, 3.2), "identity", lambda: None,
                thumbnail_time=1
            )
            self.assertEqual(clip["name"], "00_20261028235959_20261029000002.mp4")
            self.assertTrue(clip["audio"])
            self.assertAlmostEqual(probe(root / "out" / clip["path"])["duration"], 2.1, delta=0.15)
            mtime = (root / "out" / clip["path"]).stat().st_mtime_ns
            manifest = export_record_path(root / "data", root / "out" / clip["path"])
            manifest.write_text(json.dumps({"id": clip["id"], "state": "reserved"}))
            reused = Exporter(root / "out", root / "data").export(
                source, "00", datetime(2026, 10, 28, 23, 59, 58), (1.1, 3.2), "identity", lambda: None,
                thumbnail_time=1
            )
            self.assertEqual(clip["id"], reused["id"])
            self.assertEqual((root / "out" / clip["path"]).stat().st_mtime_ns, mtime)
            self.assertEqual(len(list((root / "out").rglob("*.mp4"))), 1)
            self.assertTrue((root / "data" / clip["thumbnail"]).exists())
            self.assertEqual([path for path in (root / "out").rglob("*") if path.is_file()],
                             [root / "out" / clip["path"]])

    def test_no_audio_and_collision_does_not_overwrite_unowned_file(self):
        from personcut.media import Exporter

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.mp4"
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
                    str(source),
                ],
                check=True,
            )
            output = root / "out" / "00" / "2026-10-28"
            output.mkdir(parents=True)
            original = output / "00_20261028120000_20261028120001.mp4"
            original.write_bytes(b"external file")
            clip = Exporter(root / "out", root / "data").export(
                source, "00", datetime(2026, 10, 28, 12), (0, 1), "x", lambda: None, thumbnail_time=0
            )
            self.assertFalse(clip["audio"])
            self.assertEqual(original.read_bytes(), b"external file")
            self.assertNotEqual(clip["name"], original.name)


if __name__ == "__main__":
    unittest.main()
