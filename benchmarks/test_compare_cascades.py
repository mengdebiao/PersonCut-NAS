"""Check that combination comparisons expose gains, losses and changed sampling."""
import copy
import importlib
import unittest


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        try:
            self.compare = importlib.import_module('verify_cascade_m').compare_runs
        except ModuleNotFoundError as error:
            if error.name != 'verify_cascade_m':
                raise
            self.fail('The Tiny+M versus Tiny+S comparison has not been implemented')
        s = {'sample': 'video.mp4', 'frames': 25,
             'tiny': {'frame_counts': [int(i == 10) for i in range(25)], 'frame_scores': [.1] * 25},
             's_review': {'reviewed_indices': list(range(5, 16))},
             'person_times': [9., 10., 14.], 'segments': [[8., 16.]]}
        m = copy.deepcopy(s)
        m['m_review'] = m.pop('s_review')
        m['person_times'] = [8., 9., 10., 14.]
        m['segments'] = [[7., 16.]]
        self.left, self.right = {'samples': [m]}, {'samples': [s]}

    def test_new_m_hit_is_reported(self):
        result = self.compare(self.left, self.right)
        self.assertEqual(result['added_frames'], 1)
        self.assertEqual(result['missing_frames'], 0)
        self.assertEqual(result['samples'][0]['added_vs_tiny_s'], [8.])

    def test_a_hit_lost_by_m_is_not_hidden(self):
        self.left['samples'][0]['person_times'].remove(9.)
        result = self.compare(self.left, self.right)
        self.assertEqual(result['missing_frames'], 1)
        self.assertEqual(result['samples'][0]['missing_vs_tiny_s'], [9.])

    def test_different_tiny_predictions_are_rejected(self):
        self.left['samples'][0]['tiny']['frame_counts'][11] = 1
        with self.assertRaises(AssertionError):
            self.compare(self.left, self.right)

    def test_different_review_window_is_rejected(self):
        self.left['samples'][0]['m_review']['reviewed_indices'].remove(5)
        with self.assertRaises(AssertionError):
            self.compare(self.left, self.right)


if __name__ == '__main__':
    unittest.main()
