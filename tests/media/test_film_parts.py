"""Where a finished film's parts and lines lie, and what counts as a flaw where two parts meet."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.media import film_parts

RATE = film_parts.RATE


def noise(seconds):
    return 0.05 * np.random.default_rng(1).standard_normal(round(seconds * RATE)).clip(-3, 3)


class PlaceTests(unittest.TestCase):
    def test_split_offsets_and_original_only_parts(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            (job / "job.json").write_text('{"slug":"sample"}')
            manifest = job / "offsets.json"
            parts = [{"name": "sample-01", "start": 0}, {"name": "sample-02", "start": 7.333}]
            manifest.write_text(json.dumps({"parts": parts}))
            for i in ("01", "02"):
                (job / "parts" / i).mkdir(parents=True)
            (job / "parts/01/script.json").write_text('{"lines": [], "captions": [{"start": 0}]}')
            script = job / "parts/02/script.json"
            line = dict(start=1, end=2, voice="s1", attenuate_db=3)
            script.write_text(json.dumps({"lines": [line]}))
            (cue,) = film_parts.windows(job, manifest)
            self.assertAlmostEqual(cue.start, 8.333)
            self.assertEqual(cue.attenuation, 3)
            self.assertEqual(film_parts.windows(script)[0].start, 1)
            parts[1]["name"] = "other-02"
            manifest.write_text(json.dumps({"parts": parts}))
            with self.assertRaisesRegex(ValueError, "split entry"):
                film_parts.windows(job, manifest)
            for start, end in [(-1, 1), (1, 1.02), (1, 0), (0, float("inf"))]:
                script.write_text(json.dumps({"lines": [dict(line, start=start, end=end)]}))
                with self.assertRaisesRegex(ValueError, "finite dialogue"):
                    film_parts.windows(script)


class JoinTests(unittest.TestCase):
    def test_a_click_is_sharper_than_the_sound_beside_it(self):
        t = np.arange(RATE) / RATE
        for sound, step in ((noise(1), 0.8), (0.3 * np.sin(2 * np.pi * 200 * t), 0.05)):
            self.assertLess(film_parts.sharpness(sound), film_parts.SHARP)
            self.assertGreater(film_parts.sharpness(sound + step * (t > 0.5)), film_parts.SHARP)

    def test_a_dropout_counts_where_the_original_plays_on(self):
        original = noise(0.2)
        dub = original.copy()
        self.assertIsNone(film_parts.dropout(dub, original))
        dub[4800:4896] = 0
        self.assertIsNone(film_parts.dropout(dub, original))  # 2 ms
        dub[4800:5280] = dub[7200:7392] = 0
        self.assertEqual(film_parts.dropout(dub, original), (4800, 5280))
        self.assertIsNone(film_parts.dropout(dub, dub))
        self.assertIsNone(film_parts.dropout(dub / 100, original / 100))  # nobody hears it there
        self.assertEqual(film_parts.dropout(dub / 100, original / 100, floor=0), (4800, 5280))
        clear = np.ones(len(original), bool)
        clear[4700:5400] = False  # a line plays
        self.assertEqual(film_parts.dropout(dub * clear, original * clear), (7200, 7392))

    def test_the_time_around_a_line_is_not_compared(self):
        clear = film_parts.outside([SimpleNamespace(start=10.5, end=11)], 10 * RATE, 2 * RATE, 0.25, 0.5)
        self.assertEqual(np.flatnonzero(~clear)[[0, -1]].tolist(), [RATE // 4, 3 * RATE // 2 - 1])


if __name__ == "__main__":
    unittest.main()
