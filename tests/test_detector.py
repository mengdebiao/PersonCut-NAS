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
            smart = analyzer.analyze(path, 4, DEFAULTS, lambda: None, lambda *v: progress.append(v))
            fine = analyzer.analyze(
                path, 4, DEFAULTS | {"mode": "fine"}, lambda: None, lambda *v: progress.append(v)
            )
            self.assertEqual(smart["frames"], 4)
            self.assertEqual(smart["reviewed_frames"], 1)
            self.assertEqual(smart["person_frames"], 0)
            self.assertEqual(fine["frames"], 4)
            self.assertEqual(fine["reviewed_frames"], 4)
            self.assertEqual(fine["person_frames"], 0)
            self.assertEqual(progress[-1], (4, 4, 0))
