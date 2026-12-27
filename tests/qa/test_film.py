"""What is wrong with a finished film is found: out of step, a gap or a click at a join, silence, clipping."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import soundfile as sf

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.qa import film

RATE = film.RATE


def noise(seconds, seed=1):
    return 0.05 * np.random.default_rng(seed).standard_normal(round(seconds * RATE)).clip(-3, 3)


class SoundTests(unittest.TestCase):
    def test_how_late_a_dub_is_shows_where_no_line_plays(self):
        original, other = noise(6), noise(6, 2)
        late = np.concatenate([np.zeros(1008), original])[: len(original)]
        clear = np.ones(len(original), bool)
        for dub, ms in ((late, 21), (original, 0), (original[1008:], -21)):
            found, alike = film.place(dub, original, clear)
            self.assertAlmostEqual(found, ms, delta=0.03)
            self.assertGreater(alike, 0.9)
        clear[: 3 * RATE] = False
        mixed = np.concatenate([other[: 3 * RATE], late[3 * RATE :]])  # somebody else speaks there
        self.assertAlmostEqual(film.place(mixed, original, clear)[0], 21, delta=0.03)
        self.assertLess(film.place(other, original, clear)[1], film.ALIKE)
        self.assertIsNone(film.place(late, original, clear & False))
        self.assertIsNone(film.place(late / 1000, original / 1000, clear))  # too quiet to tell

    def test_a_click_is_sharper_than_the_sound_beside_it(self):
        t = np.arange(RATE) / RATE
        for sound, step in ((noise(1), 0.8), (0.3 * np.sin(2 * np.pi * 200 * t), 0.05)):
            self.assertLess(film.sharpness(sound), film.SHARP)
            self.assertGreater(film.sharpness(sound + step * (t > 0.5)), film.SHARP)

    def test_a_dropout_counts_where_the_original_plays_on(self):
        original = noise(0.2)
        dub = original.copy()
        self.assertIsNone(film.dropout(dub, original))
        dub[4800:4896] = 0
        self.assertIsNone(film.dropout(dub, original))  # 2 ms
        dub[4800:5280] = dub[7200:7392] = 0
        self.assertEqual(film.dropout(dub, original), (4800, 5280))
        self.assertIsNone(film.dropout(dub, dub))
        self.assertIsNone(film.dropout(dub / 100, original / 100))  # nobody hears it there
        self.assertEqual(film.dropout(dub / 100, original / 100, floor=0), (4800, 5280))
        clear = np.ones(len(original), bool)
        clear[4700:5400] = False  # a line plays
        self.assertEqual(film.dropout(dub * clear, original * clear), (7200, 7392))

    def test_the_time_around_a_line_is_not_compared(self):
        clear = film.outside([SimpleNamespace(start=10.5, end=11)], 10 * RATE, 2 * RATE, 0.25, 0.5)
        self.assertEqual(np.flatnonzero(~clear)[[0, -1]].tolist(), [RATE // 4, 3 * RATE // 2 - 1])

    def test_a_silent_dub_is_found_and_a_silent_place_is_not(self):
        original = noise(3)
        dub = original.copy()
        dub[RATE : 2 * RATE] = 0
        ((start, end),) = film.silences(dub, original)
        self.assertAlmostEqual(start, 1.0)
        self.assertAlmostEqual(end, 2.0)
        self.assertEqual(film.silences(dub, dub), [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class FilmTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        line = {"start": 1.0, "end": 2.0, "voice": "ann", "text": "Hello."}
        parts = [{"name": f"sample-0{i + 1}", "start": 5.0 * i, "end": 5.0 * (i + 1)} for i in range(3)]
        files = {"job.json": {"slug": "sample"}, "bulk/split/parts.json": {"parts": parts}}
        files |= {f"parts/0{i}/script.json": {"lines": [line]} for i in (1, 2, 3)}
        for name, content in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(json.dumps(content), encoding="utf-8")
        self.original = noise(15)
        self.dub = self.original.copy()
        for start in (1, 6, 11):  # the lines, in another voice
            self.dub[start * RATE : (start + 1) * RATE] = noise(1, 3)

    def found(self, dub):
        """The messages about a film with this dub, and the line on the rest."""
        for name, sound in (("dub", dub), ("original", self.original)):
            sf.write(self.root / f"{name}.wav", sound, RATE, subtype="FLOAT")
        path = self.root / "Sample (dubbed).mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(self.root / "dub.wav"),
                        "-i", str(self.root / "original.wav"), "-map", "0", "-map", "1", "-c", "copy",
                        "-metadata", "DUB_VOICE_MODES=actor", str(path)], check=True)  # fmt: skip
        (dub,), beside, names = film.choose(path)
        self.assertEqual((dub, beside, len(names)), (0, 1, 2))
        return film.check(path, self.root)

    def test_a_good_dub_passes(self):
        found, rest = self.found(self.dub)
        self.assertEqual(found, [])
        self.assertIn("within 0.0 ms of the original in 3 parts; 2 clean joins", rest)

    def test_a_dub_out_of_step_is_reported_for_each_part(self):
        found, _ = self.found(np.concatenate([self.dub[1008:], np.zeros(1008)]))
        self.assertEqual(found, [f"sample-0{i}: the dub is 21.0 ms early" for i in (1, 2, 3)])

    def test_flaws_at_the_joins_and_inside_a_part_are_told_apart(self):
        dub = self.dub.copy()
        dub[5 * RATE - 576 : 5 * RATE] = 0  # the end of the first part is lost
        dub[10 * RATE] = 0.9
        dub[13 * RATE : 14 * RATE] = 0
        dub[8 * RATE] = 1.4
        found, rest = self.found(dub)
        self.assertEqual(found[:3], [
            "0:00:05.0: 12 ms of silence where sample-01 meets sample-02",
            "0:00:13.0-0:00:14.0: the dub is silent, the original isn't",
            "0:00:10.0: a click where sample-02 meets sample-03",
        ])  # fmt: skip
        self.assertRegex(found[3], r"^the dub clips: it reaches \+2\.9 dBFS, the original -\d+\.\d$")
        self.assertIn("0 clean joins", rest)

    def test_a_join_lies_where_the_empty_start_of_the_dub_puts_it(self):
        self.dub[10 * RATE - 2 : 10 * RATE + 2] = 0.9
        for name, sound in (("dub", self.dub), ("original", self.original)):
            sf.write(self.root / f"{name}.wav", sound, RATE, subtype="FLOAT")
        path, dub = self.root / "film.mkv", self.root / "dub.aac"
        # As older versions of ffmpeg write it: the dub's 1024 empty samples play, the rest of the film starts later.
        for args in (["-i", self.root / "dub.wav", "-b:a", "256k", dub],
                     ["-i", dub, "-itsoffset", 1024 / RATE, "-i", self.root / "original.wav",
                      "-map", "0", "-map", "1", "-c", "copy", path]):  # fmt: skip
            subprocess.run(["ffmpeg", "-v", "error", *map(str, args)], check=True)
        self.assertEqual([film.delay(path, index) for index in (0, 1)], [1024, 0])
        found, rest = film.check(path, self.root)
        self.assertEqual(found, ["0:00:10.0: a click where sample-02 meets sample-03"])
        self.assertRegex(rest, r"within 0\.\d ms of the original in 3 parts; 1 clean joins")

    def test_a_film_without_the_tags_needs_its_tracks_named(self):
        sf.write(self.root / "a.wav", self.dub, RATE)
        with self.assertRaisesRegex(ValueError, "--dub and --original"):
            film.choose(self.root / "a.wav")


if __name__ == "__main__":
    unittest.main()
