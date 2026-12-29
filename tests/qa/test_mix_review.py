"""Paired-mix measurements are review prompts, independent of language and the backend."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import numpy as np

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.media.film_parts import Window
from dubbing.qa import mix_review as mix


class MixReviewTests(unittest.TestCase):
    def test_measurement_and_prompts(self):
        a = np.full(mix.RATE, 0.1)
        np.testing.assert_allclose(mix.levels(a), [-20, -20], atol=0.001)
        b = a.copy()
        b[: mix.RATE // 2] *= 1e-3
        self.assertEqual(mix.reasons(mix.levels(a), mix.levels(b)), ["quieter gaps"])
        self.assertEqual(mix.reasons(mix.levels(a), mix.levels(a * 3)), ["louder"])
        self.assertEqual(mix.reasons(mix.levels(a), mix.levels(a / 3)), ["softer"])
        self.assertEqual(mix.reasons(mix.levels(a), mix.levels(a * 0.8)), [])
        # A low percentile already in near silence doesn't establish a new hole.
        self.assertEqual(mix.reasons(np.array([-30, -90]), np.array([-30, -120])), [])
        with self.assertRaisesRegex(ValueError, "non-finite"):
            mix.levels(a * np.nan)

    def test_the_typical_line_shows_a_level_that_is_off_everywhere(self):
        actors = np.array([[-20, -50], [-14, -40], [-30, -60]])
        self.assertEqual(mix.typical(actors, actors + [-2.2, 0]), "typical line -2.2 dB")
        self.assertEqual(mix.typical(actors, actors + [[-9, 0], [0.1, 0], [3, 0]]), "typical line +0.1 dB")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
    def test_timeline_gaps_overlaps_track_order_and_truncated_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.mkv"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=400:r=16000:d=4",
                            "-f", "lavfi", "-i", "sine=f=400:r=16000:d=4",
                            "-filter_complex", "[1:a]volume=0.2:enable='between(t,1,2)'[b]",
                            "-map", "0:a", "-map", "[b]", "-c:a", "pcm_s16le", str(path)], check=True)  # fmt: skip
            cues = [
                Window(0, 0.9, "start", "s1", 0),
                Window(1.1, 1.9, "first", "s1", 0),
                Window(1.3, 1.7, "inside", "s2", 3),
                Window(1.6, 2.6, "crossing", "s3", 0),
                Window(3.2, 3.5, "after", "s1", 0),
            ]
            with redirect_stdout(StringIO()) as output:
                mix.review(path, cues[::-1], 0, 1)
            self.assertIn("2 of 5", output.getvalue())
            self.assertIn("first s1", output.getvalue())
            self.assertIn("softer  directed attenuation 3 dB", output.getvalue())
            with self.assertRaisesRegex(ValueError, "ends during"):
                mix.measure(path, 0, [Window(3, 5, "long", "s1", 0)])
            # A few milliseconds short of the picture is how encoded audio ends.
            to_the_end, past_it = (mix.measure(path, 0, [Window(3, t, "last", "s1", 0)]) for t in (4, 4.01))
            np.testing.assert_allclose(past_it, to_the_end, atol=0.01)
            for a, b in [(0, 0), (-1, 1), (0, 2)]:
                with self.assertRaisesRegex(ValueError, "distinct"):
                    mix.review(path, cues, a, b)
