"""Mutation checks ensure independent validation rejects corrupted evidence."""
import copy
import importlib
import unittest


def evidence():
    frames = 25
    low = [int(i in {10, 13}) for i in range(frames)]
    selected = list(range(5, 19))
    high = [int(i in {9, 14}) for i in range(frames)]
    low_scores = [.9 if n else .1 for n in low]
    high_scores = [(.8 if high[i] else .2) if i in selected else None for i in range(frames)]
    counts = [max(a, b) for a, b in zip(low, high)]
    return {'frames': frames, 'frame_counts': counts,
            'frame_scores': [max(low_scores[i], high_scores[i] or 0) for i in range(frames)],
            'person_times': [9., 10., 13., 14.], 'person_frames': 4,
            'segments': [[8., 16.]], 'decode_passes': 1,
            'tiny': {'frame_counts': low, 'frame_scores': low_scores,
                     'person_times': [10., 13.], 'person_frames': 2},
            's_review': {'frame_counts': high, 'frame_scores': high_scores,
                         'reviewed_indices': selected, 'reviewed_frames': len(selected)},
            'cascade': {'radius_seconds': 5, 'fusion': 'presence union',
                        'max_buffered_frames': 6, 'buffer_frame_bytes': 1228800}}


class VerificationTests(unittest.TestCase):
    def setUp(self):
        try:
            self.verify = importlib.import_module('verify_cascade').validate_predictions
        except ModuleNotFoundError as error:
            if error.name != 'verify_cascade':
                raise
            self.fail('Independent cascade verification has not been implemented')
        self.sample = copy.deepcopy(evidence())

    def test_valid_temporal_review_and_union(self):
        self.verify(self.sample, 25.)

    def test_valid_m_review_evidence(self):
        self.sample['m_review'] = self.sample.pop('s_review')
        self.sample['cascade']['review_model'] = 'yolox-m'
        try:
            self.verify(self.sample, 25.)
        except KeyError:
            self.fail('The verifier cannot read M review evidence yet')

    def test_missing_lookback_frame_is_rejected(self):
        self.sample['s_review']['reviewed_indices'].remove(5)
        self.sample['s_review']['reviewed_frames'] -= 1
        with self.assertRaises(AssertionError):
            self.verify(self.sample, 25.)

    def test_review_outside_candidate_window_is_rejected(self):
        self.sample['s_review']['reviewed_indices'].append(19)
        self.sample['s_review']['reviewed_frames'] += 1
        with self.assertRaises(AssertionError):
            self.verify(self.sample, 25.)

    def test_lost_tiny_hit_is_rejected(self):
        self.sample['frame_counts'][10] = 0
        with self.assertRaises(AssertionError):
            self.verify(self.sample, 25.)

    def test_inference_on_unreviewed_frame_is_rejected(self):
        self.sample['s_review']['frame_scores'][0] = .2
        with self.assertRaises(AssertionError):
            self.verify(self.sample, 25.)

    def test_export_gap_instead_of_union_is_rejected(self):
        self.sample['segments'] = [[8., 12.], [12., 16.]]
        with self.assertRaises(AssertionError):
            self.verify(self.sample, 25.)


if __name__ == '__main__':
    unittest.main()
