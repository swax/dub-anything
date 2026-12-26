"""media.py cuts: the level chart and the verdicts on a proposed cut."""

import argparse
import pathlib
import sys
import unittest
from types import SimpleNamespace

import numpy as np

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.media import cuts


def tone(seconds, amplitude):
    return np.full(int(seconds * cuts.RATE), amplitude, dtype=np.float32)


class CutSeconds(unittest.TestCase):
    def test_accepts_numeric_and_split_report_times(self):
        for token in ("0", "0s", "12.50", "12.50s"):
            with self.subTest(token=token):
                self.assertEqual(cuts.cut_seconds(token), 0.0 if token.startswith("0") else 12.5)

    def test_rejects_invalid_cut_times_before_starting_whisper(self):
        for token in ("s", "3ss", "3ms", "-1", "nan", "infs"):
            with self.subTest(token=token), self.assertRaises(argparse.ArgumentTypeError):
                cuts.cut_seconds(token)


class Levels(unittest.TestCase):
    def test_a_reading_per_step_in_decibels(self):
        db = cuts.levels(np.concatenate([tone(0.5, 0.1), tone(0.5, 0.001)]))
        self.assertEqual(len(db), 10)
        self.assertAlmostEqual(db[0], -20, places=3)
        self.assertAlmostEqual(db[9], -60, places=3)

    def test_digital_silence_has_a_floor(self):
        self.assertAlmostEqual(cuts.levels(tone(0.2, 0.0))[0], -90, places=3)


class Quietest(unittest.TestCase):
    def test_finds_the_silence_beside_a_cut_in_speech(self):
        # Speech to 9.0 s, a pause to 9.6 s, speech again: a cut at 8.5 s belongs in the pause.
        audio = np.concatenate([tone(9.0, 0.1), tone(0.6, 0.0005), tone(2.4, 0.1)])
        where, level = cuts.quietest(cuts.levels(audio), 0.0, 8.5)
        self.assertTrue(9.0 < where < 9.6, where)
        self.assertLess(level, -60)

    def test_looks_no_further_than_its_reach(self):
        audio = np.concatenate([tone(5.0, 0.1), tone(0.6, 0.0005), tone(6.4, 0.1)])
        where, level = cuts.quietest(cuts.levels(audio), 0.0, 9.0)
        self.assertGreater(level, -25)  # the pause at 5 s is 4 s away
        self.assertTrue(7.0 <= where <= 11.0, where)

    def test_times_count_from_the_extract_start(self):
        audio = np.concatenate([tone(3.0, 0.1), tone(0.6, 0.0005), tone(2.4, 0.1)])
        where, _ = cuts.quietest(cuts.levels(audio), 100.0, 103.5)
        self.assertTrue(103.0 < where < 103.6, where)


class Straddles(unittest.TestCase):
    WORDS = [(10.0, 10.4, "one"), (10.4, 11.0, "two"), (12.5, 13.0, "three")]

    def test_a_word_sounding_at_the_cut_is_named(self):
        # Word times run early: "two", written 10.4-11.0, sounds at about 10.75-11.35.
        self.assertEqual([w[2] for w in cuts.straddles(self.WORDS, 11.2)], ["two"])

    def test_a_cut_in_the_gap_between_words_is_clear(self):
        self.assertEqual(cuts.straddles(self.WORDS, 12.2), [])


class Heard(unittest.TestCase):
    def test_an_invented_phrase_is_shown_but_puts_no_word_at_the_cut(self):
        word = lambda start, end, text: SimpleNamespace(start=start, end=end, word=text)  # noqa: E731
        segments = [
            SimpleNamespace(start=0.5, end=1.0, text=" Hello.", words=[word(0.5, 1.0, " Hello.")]),
            SimpleNamespace(start=2.0, end=9.0, text=" Thanks for watching!", words=[word(2.0, 9.0, " Thanks")]),
            SimpleNamespace(start=9.5, end=9.9, text=" Bye.", words=None),
        ]
        rows, words = cuts.heard(segments, 100.0, lambda text: "watching" in text)
        self.assertEqual(words, [(100.5, 101.0, "Hello.")])
        self.assertEqual(len(rows), 3)
        self.assertIn("Thanks for watching!  (invented", rows[1])
        self.assertNotIn("invented", rows[0] + rows[2])


class Chart(unittest.TestCase):
    def test_marks_the_cut_and_labels_each_row_with_its_time(self):
        rows = cuts.chart(cuts.levels(tone(8.0, 0.1)), 50.0, 54.0)
        self.assertEqual(len(rows), 6)
        self.assertTrue(rows[0].lstrip().startswith("51.0:"))
        self.assertEqual(sum("|" in row for row in rows), 1)
        self.assertIn("|", rows[3])
        self.assertTrue(rows[3].lstrip().startswith("54.0:|"))


if __name__ == "__main__":
    unittest.main()
