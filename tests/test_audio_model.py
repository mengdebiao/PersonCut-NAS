import os
import tempfile
import unittest
from pathlib import Path

import numpy as np

from personcut.audio import AudioAnalyzer, Yamnet
from personcut.config import DEFAULTS


class RealAudioModelTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv('RUN_MODEL_TESTS') == '1', 'Set RUN_MODEL_TESTS=1 for real YAMNet')
    def test_silence_is_not_crying_and_the_pinned_model_loads(self):
        model = Yamnet(Path(os.getenv('MODEL_DIR', 'models')) / 'yamnet.tflite')
        self.assertLess(model.score(np.zeros(15600, np.float32)), .05)

    @unittest.skipUnless(os.getenv('RUN_MODEL_TESTS') == '1' and os.getenv('AUDIO_CRY_FIXTURE'),
                         'Set AUDIO_CRY_FIXTURE to a licensed positive MP4')
    def test_real_crying_audio_is_detected_and_the_last_window_is_clipped(self):
        analyzer = AudioAnalyzer(Path(os.getenv('MODEL_DIR', 'models')))
        result = analyzer.analyze(Path(os.environ['AUDIO_CRY_FIXTURE']), 5, DEFAULTS, lambda: None, lambda *a: None)
        self.assertEqual(result['status'], 'completed')
        self.assertGreaterEqual(result['windows'], 10)
        self.assertTrue(result['events'])
        self.assertLessEqual(result['events'][-1]['end'], 5)
        self.assertGreater(result['peak_score'], .8)

    def test_modified_model_is_rejected_before_inference(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'yamnet.tflite'
            path.write_bytes(b'wrong-model')
            with self.assertRaisesRegex(RuntimeError, '校验失败'):
                Yamnet(path)
