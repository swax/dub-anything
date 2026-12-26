import pathlib
import sys
import unittest

import numpy as np

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.audio.energy import levels
from dubbing.audio.onsets import active_frames, stretches


class OnsetTests(unittest.TestCase):
    def test_silent_and_short_recordings_have_no_activity(self):
        self.assertFalse(active_frames(np.zeros(1000), 1000).any())
        self.assertEqual(len(active_frames(np.ones(19), 1000)), 0)

    def test_counts_the_last_complete_frame_and_ignores_a_partial_frame(self):
        samples = np.repeat([0.01, 0.1, 1.0], 20)
        np.testing.assert_array_equal(active_frames(np.r_[samples, 1.0], 1000), [False, True, True])

    def test_lists_where_the_voice_sounds_between_two_times(self):
        mono = np.zeros(4000)
        for start, end, level in ((0.5, 0.7, 0.1), (1.2, 1.5, 0.1), (1.56, 2.0, 0.5), (2.4, 2.6, 0.001)):
            mono[int(start * 1000) : int(end * 1000)] = level
        # A short dip stays inside a stretch, and what only leaks into the vocals isn't one.
        self.assertEqual([(a, b, round(db)) for a, b, db in stretches(mono, 1000, 1.0, 3.0)], [(1.2, 2.0, -6)])
        self.assertEqual([(a, b) for a, b, _ in stretches(mono, 1000, 0.0, 9.0)], [(0.5, 0.7), (1.2, 2.0)])
        self.assertEqual(stretches(mono, 1000, 3.0, 3.5), [])
        self.assertEqual(stretches(mono, 1000, 5.0, 6.0), [])


class LevelsTests(unittest.TestCase):
    def test_fine_steps_show_where_a_sound_starts_and_ends(self):
        sr = 1000
        mono = np.zeros(3 * sr)
        mono[1200:1800] = 0.5  # a shout from 1.2 to 1.8 s
        rows = levels(mono, sr, 1.0, 2.0, 0.1)
        self.assertEqual([round(t, 1) for t, _ in rows], [1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9])
        loud = [round(t, 1) for t, db in rows if db > -10]
        self.assertEqual(loud, [1.2, 1.3, 1.4, 1.5, 1.6, 1.7])
        self.assertLess(rows[0][1], -100)  # silence, not an error

    def test_stops_at_the_end_of_the_audio(self):
        rows = levels(np.ones(1500), 1000, 1.0, 5.0, 0.25)
        self.assertEqual([t for t, _ in rows], [1.0, 1.25])


if __name__ == "__main__":
    unittest.main()
