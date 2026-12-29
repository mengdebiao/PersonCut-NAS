"""Cry bouts retain short cries and bounded pauses without accumulating noise."""

import unittest

from personcut.audio import CryEvents, cry_events
from personcut.config import DEFAULTS


class CryEventTests(unittest.TestCase):
    def assert_event(self, result, start, end, score):
        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(result[0]['start'], start)
        self.assertAlmostEqual(result[0]['end'], end)
        self.assertEqual(result[0]['score'], score)

    def test_overlapping_windows_count_their_union_once(self):
        # Four overlapping .975s windows cover 1.695s, not four full windows
        # and not just four .24s hops. Three windows cover only 1.455s.
        scores = [(i * .24, .8) for i in range(4)]
        result = cry_events(scores, 4, .5, 1.5, .975)
        self.assert_event(result, 0, 1.695, .8)
        self.assertEqual(cry_events(scores[:3], 4, .5, 1.5, .975), [])

    def test_short_cry_can_fit_one_window_but_needs_enough_real_audio(self):
        scores = [(0, .7)]
        self.assert_event(cry_events(scores, 3, .5, .5, .975), 0, .975, .7)
        self.assertEqual(cry_events(scores, .3, .5, .5, .975), [])

    def test_support_resets_after_silence_and_repeated_finish_does_not_duplicate(self):
        events = CryEvents(8, .3, 1.5, .975)
        for i in range(24):
            events.push(i * .24, .8 if i in (0, 10) or i >= 20 else 0)
        result = events.finish()
        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(result[0]['start'], 4.8)
        self.assertEqual(events.finish(), result)

    def test_brief_dropouts_do_not_split_a_supported_cry_bout(self):
        scores = [(i * .24, .8 if i in (0, 1, 6) else .01) for i in range(7)]
        result = cry_events(scores, 4, .5, 1.5, .975)
        self.assertEqual(result, [{'start': 0, 'end': 2.415, 'score': .8}])

    def test_unmatched_pause_does_not_count_toward_the_duration(self):
        scores = [(i * .24, .8 if i in (0, 1, 6) else .01) for i in range(7)]
        self.assertEqual(cry_events(scores, 4, .5, 2.3, .975), [])

    def test_lower_scores_continue_a_bout_but_cannot_qualify_alone(self):
        scores = [(0, .3), (.24, .8), (.48, .3), (.72, .8), (.96, .3)]
        self.assertEqual(cry_events(scores, 4, .5, 1.5, .975),
                         [{'start': 0, 'end': 1.935, 'score': .8}])
        self.assertEqual(cry_events([(i * .24, .3) for i in range(30)], 20, .5, .5, .975), [])

    def test_long_silence_and_missing_windows_cannot_join_isolated_spikes(self):
        scores = [(i * .24, .8 if i in (0, 10) else 0) for i in range(11)]
        self.assertEqual(cry_events(scores, 4, .5, 1.5, .975), [])
        self.assertEqual(cry_events([(0, .8), (.96, .8)], 4, .5, 1.5, .975), [])

    def test_pause_and_end_of_audio_do_not_extend_the_last_positive_window(self):
        events = CryEvents(10, .5, .5, .975)
        for t, score in [(0, .8), (.24, .8), (.48, 0), (.72, 0), (.96, 0), (1.2, 0)]:
            events.push(t, score)
        result = events.finish()
        self.assert_event(result, 0, 1.215, .8)
        self.assertEqual(events.finish(), result)

    def test_defaults_keep_confirmed_short_camera_cry_patterns(self):
        # Anonymized score patterns from user-confirmed short cries, without media.
        patterns = [
            [(.0, .33203125), (.24, .2), (.48, .5), (.72, .4140625)],
            [(.0, .5), (.24, .5), (.48, .33203125), (.72, .1)],
            [(.0, .2), (.24, .33203125), (.48, .2), (.72, .4140625), (.96, .4140625)],
        ]
        for scores in patterns:
            with self.subTest(scores=scores):
                result = cry_events(scores, 4, DEFAULTS['cry_confidence'],
                                    DEFAULTS['cry_min_seconds'], .975)
                self.assertTrue(result, 'short confirmed cries must not disappear at defaults')


if __name__ == '__main__':
    unittest.main()
