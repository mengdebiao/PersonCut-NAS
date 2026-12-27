"""Prove that shared decoding preserves both original model inputs byte for byte."""
from pathlib import Path
import subprocess
import unittest


class PreprocessingTest(unittest.TestCase):
    def test_pair_matches_separate_tiny_and_s_preprocessing(self):
        try:
            from cascade_service import decode_pairs
        except ModuleNotFoundError as error:
            if error.name != 'cascade_service':
                raise
            self.fail('The shared Tiny/S decoder has not been implemented')
        source = sorted(Path('/input').glob('*.mp4'))[0]
        actual = list(decode_pairs(source, 3, {}))
        self.assertEqual(len(actual), 3)
        for position, size in enumerate([416, 640]):
            filters = (f'fps=1,scale={size}:{size}:force_original_aspect_ratio=decrease:flags=bilinear,'
                       f'pad={size}:{size}:0:0:color=0x727272,format=bgr24')
            expected = subprocess.check_output([
                'ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-threads', '1',
                '-i', str(source), '-t', '3', '-an', '-vf', filters, '-filter_threads', '1',
                '-threads', '1', '-f', 'rawvideo', '-pix_fmt', 'bgr24', 'pipe:1'])
            frame_bytes = size * size * 3
            self.assertEqual(len(expected), frame_bytes * len(actual))
            for index, pair in enumerate(actual):
                self.assertEqual(pair[position], expected[index * frame_bytes:(index + 1) * frame_bytes])


if __name__ == '__main__':
    unittest.main()
