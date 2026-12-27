"""Exercise actual M loading and the resulting review evidence schema."""
import os
from pathlib import Path
import unittest


class ModelChoiceTest(unittest.TestCase):
    def test_requested_m_is_loaded_and_reported(self):
        from cascade_service import CascadeDetector
        previous = os.environ.get('REVIEW_MODEL')
        os.environ['REVIEW_MODEL'] = 'yolox-m'
        try:
            detector = CascadeDetector()
            self.assertEqual(detector.high.model, 'yolox-m')
            self.assertEqual(detector.model, 'yolox-tiny+yolox-m')
            result = detector.analyze(sorted(Path('/input').glob('*.mp4'))[0], 3.)
            self.assertIn('m_review', result)
            self.assertNotIn('s_review', result)
            self.assertEqual(result['cascade']['review_model'], 'yolox-m')
        finally:
            if previous is None:
                os.environ.pop('REVIEW_MODEL', None)
            else:
                os.environ['REVIEW_MODEL'] = previous


if __name__ == '__main__':
    unittest.main()
