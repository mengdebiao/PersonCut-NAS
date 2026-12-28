import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class DetectorTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("RUN_MODEL_TESTS") == "1", "Set RUN_MODEL_TESTS=1 for real ONNX inference")
    def test_both_modes_decode_complete_video_and_report_m_work(self):
        from personcut.config import DEFAULTS
        from personcut.detector import Analyzer

        root = Path(os.getenv("MODEL_DIR", "models"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "empty.mp4"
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
                    "4",
                    "-c:v",
                    "libx264",
                    str(path),
                ],
                check=True,
            )
            analyzer = Analyzer(root, 1)
            progress = []
            smart = analyzer.analyze(path, 4, DEFAULTS, lambda: None, lambda *v: progress.append(v), targets=["person"])
            fine = analyzer.analyze(
                path, 4, DEFAULTS | {"mode": "fine"}, lambda: None, lambda *v: progress.append(v), targets=["person"]
            )
            self.assertEqual(smart["frames"], 4)
            self.assertEqual(smart["reviewed_frames"], 1)
            self.assertEqual(smart["target_frames"], 0)
            self.assertEqual(fine["frames"], 4)
            self.assertEqual(fine["reviewed_frames"], 4)
            self.assertEqual(fine["target_frames"], 0)
            self.assertEqual(progress[-1], (4, 4, 0))

    @unittest.skipUnless(os.getenv("RUN_MODEL_TESTS") == "1" and os.getenv("MODEL_TARGET_FIXTURE"),
                         "Set RUN_MODEL_TESTS=1 and MODEL_TARGET_FIXTURE to a dog/bicycle/car image")
    def test_real_models_keep_selected_vehicles_and_animals_and_exclude_them_by_default(self):
        from personcut.config import DEFAULTS
        from personcut.detector import Analyzer

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "targets.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-loop", "1", "-i", os.environ["MODEL_TARGET_FIXTURE"],
                            "-t", "4", "-r", "10", "-pix_fmt", "yuv420p", "-c:v", "libx264", str(path)], check=True)
            analyzer = Analyzer(Path(os.getenv("MODEL_DIR", "models")), 1)
            for mode in ("smart", "fine"):
                for targets, expected in [(["person"], set()), (["person", "vehicle", "animal"], {"vehicle", "animal"})]:
                    with self.subTest(mode=mode, targets=targets):
                        result = analyzer.analyze(path, 4, DEFAULTS | {"mode": mode}, lambda: None,
                                                  lambda *args: None, targets=targets)
                        self.assertEqual({target for target, times in result["target_times"].items() if times}, expected)
                        self.assertEqual(result["segments"], [(0, 4)] if expected else [])
                        self.assertEqual(result["target_frames"], 4 if expected else 0)
