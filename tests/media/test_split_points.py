import contextlib
import io
import pathlib
import sys
import unittest

import numpy as np

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.media.split_points import choose_pause, pause_cut, plan_cuts, quiet_cut, shot_cut


def scene(seconds, level, rate=1000):
    """Steady sound at a level (a tone, so its power is the same in every window)."""
    t = np.arange(int(seconds * rate)) / rate
    return (level * np.sin(2 * np.pi * 50 * t)).astype(np.float32)


class PauseCutTests(unittest.TestCase):
    def test_cut_moves_off_a_shout_hidden_in_the_pause(self):
        # Speech, a real silence, then a shout the detector missed, then speech: the "pause" is 2-8 s.
        audio = np.concatenate([scene(2, 0.3), scene(1, 0.002), scene(4, 0.6), scene(1, 0.01), scene(2, 0.3)])
        cut, loud = pause_cut(audio, 1000, 2, 8)
        self.assertTrue(2.15 <= cut <= 2.85, cut)  # in the silence, not at the middle (5 s) of the shout
        self.assertGreater(loud, 0)

    def test_quiet_pause_keeps_its_middle_and_is_not_loud(self):
        audio = np.concatenate([scene(2, 0.3), scene(4, 0.01), scene(2, 0.3)])
        cut, loud = pause_cut(audio, 1000, 2, 6)
        self.assertEqual(cut, 4)
        self.assertLess(loud, -20)

    def test_pause_too_short_to_measure_keeps_its_middle(self):
        audio = scene(4, 0.3)
        self.assertEqual(pause_cut(audio, 1000, 2, 2.2), (2.1, None))

    def test_calm_pause_beats_a_longer_loud_one(self):
        audio = np.concatenate(
            [scene(2, 0.3), scene(2, 0.01), scene(2, 0.3), scene(5, 0.6), scene(2, 0.3), scene(1, 0.01), scene(2, 0.3)]
        )
        gaps = [(2, 4), (6, 11), (13, 14)]  # calm 2 s, loud 5 s, calm but only 1 s
        start, end, cut, loud = choose_pause(audio, 1000, gaps)
        self.assertEqual((start, end, cut), (2, 4, 3))
        self.assertLess(loud, 0)

    def test_longest_pause_wins_when_none_is_calm_enough(self):
        audio = np.concatenate([scene(2, 0.3), scene(5, 0.6), scene(2, 0.3), scene(1, 0.01), scene(2, 0.3)])
        start, end, _, loud = choose_pause(audio, 1000, [(2, 7), (9, 10)])
        self.assertEqual((start, end), (2, 7))
        self.assertGreaterEqual(loud, 0)  # the caller marks it for review


class ShotCutTests(unittest.TestCase):
    def setUp(self):
        # Speech 0-2 s, a pause to 8 s with a shout the detector missed at 4-5 s, then speech.
        self.audio = np.concatenate(
            [scene(2, 0.3), scene(2, 0.01), scene(1, 0.6), scene(1.5, 0.005), scene(1.5, 0.01), scene(2, 0.3)]
        )

    def test_quietest_shot_change_wins_and_one_under_a_shout_is_refused(self):
        self.assertEqual(shot_cut(self.audio, 1000, 2, 8, [3, 4.5, 6]), 6)
        self.assertEqual(shot_cut(self.audio, 1000, 2, 8, [3, 4.5]), 3)
        self.assertIsNone(shot_cut(self.audio, 1000, 2, 8, [4.5]))

    def test_shot_change_beside_the_speech_or_outside_the_pause_is_refused(self):
        self.assertIsNone(shot_cut(self.audio, 1000, 2, 8, [1, 2.05, 7.95, 9]))
        self.assertIsNone(shot_cut(self.audio, 1000, 2, 8, []))

    def test_nothing_to_compare_with_keeps_the_audio_choice(self):
        self.assertIsNone(shot_cut(np.zeros(9000), 1000, 2, 8, [5]))

    def test_plan_cuts_on_the_shot_change(self):
        audio = np.concatenate([scene(8, 0.3), scene(4, 0.01), scene(8, 0.3)])
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            cuts = plan_cuts(audio, 1000, [(8, 12)], 0.04, 10, shots=[3, 11.0, 15])
        self.assertEqual(cuts, [0, 11.0, 20])
        self.assertIn("on a shot change", printed.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(plan_cuts(audio, 1000, [(8, 12)], 0.04, 10), [0, 10, 20])

    def test_a_scene_break_beats_a_somewhat_longer_pause_in_one_shot(self):
        audio = np.concatenate([scene(2, 0.3), scene(3, 0.01), scene(2, 0.3), scene(5, 0.01), scene(2, 0.3)])
        gaps = [(2, 5), (7, 12)]
        self.assertEqual(choose_pause(audio, 1000, gaps)[:3], (7, 12, 9.5))
        self.assertEqual(choose_pause(audio, 1000, gaps, shots=[3.0])[:3], (2, 5, 3.0))
        self.assertEqual(choose_pause(audio, 1000, gaps, shots=[3.0, 10.0])[:3], (7, 12, 10.0))


class QuietCutTests(unittest.TestCase):
    def test_prefers_a_sustained_dip_over_a_sample_dropout(self):
        audio = np.ones(6000, dtype=np.float32)
        audio[3000] = 0
        audio[1750:2250] = 0.02
        self.assertTrue(1.9 <= quiet_cut(audio, 1000, 3, 30) <= 2.1)

    def test_flat_bed_or_distant_dip_keeps_requested_time(self):
        audio = np.ones(6000, dtype=np.float32)
        audio[:500] = 0
        self.assertEqual(quiet_cut(audio, 1000, 3, 30), 3)
        audio[2900:3450] = 0.8
        self.assertEqual(quiet_cut(audio, 1000, 3, 30), 3)
