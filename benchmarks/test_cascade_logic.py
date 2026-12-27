"""Check streaming review decisions against an independent temporal oracle."""
import importlib
import random
import unittest


class ReviewTests(unittest.TestCase):
    def setUp(self):
        try:
            self.logic = importlib.import_module('cascade_logic')
        except ModuleNotFoundError as error:
            if error.name != 'cascade_logic':
                raise
            self.fail('The streaming review window has not been implemented')

    def check_window(self, frames, hits, radius):
        queue = self.logic.ReviewQueue(radius)
        emitted = []
        for index in range(frames):
            emitted.extend(queue.push(index, index in hits, str(index)))
            self.assertLessEqual(len(queue.pending), radius)
        emitted.extend(queue.finish())
        self.assertEqual([j['index'] for j in emitted], list(range(frames)))
        self.assertEqual([j['payload'] for j in emitted], [str(i) for i in range(frames)])
        expected = {i for i in range(frames) if any(abs(i - hit) <= radius for hit in hits)}
        self.assertEqual({j['index'] for j in emitted if j['selected']}, expected)
        self.assertLessEqual(queue.peak_pending, radius + 1)

    def test_hits_at_both_file_boundaries(self):
        self.check_window(15, {0, 14}, 5)

    def test_future_hit_recovers_frames_before_the_hit(self):
        self.check_window(20, {10}, 5)

    def test_adjacent_windows_fill_a_short_detection_gap(self):
        self.check_window(25, {5, 13}, 5)

    def test_no_hits_do_not_trigger_review(self):
        self.check_window(40, set(), 5)

    def test_zero_radius_reviews_only_hits(self):
        self.check_window(20, {3, 10, 19}, 0)

    def test_random_sequences_match_distance_based_oracle(self):
        randomizer = random.Random(42)
        for _ in range(100):
            frames = randomizer.randint(1, 80)
            hits = {i for i in range(frames) if randomizer.random() < .15}
            self.check_window(frames, hits, randomizer.randint(0, 8))

    def test_export_intervals_preserve_padding_and_file_boundaries(self):
        self.assertEqual(self.logic.segments_from_hits([0, 1, 8, 9], 9.3),
                         [[0, 3], [7, 9.3]])


if __name__ == '__main__':
    unittest.main()
