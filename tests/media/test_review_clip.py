"""Short viewing copies keep the chosen mixes and their order."""

import array
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.media import review_clip


class ReviewClipTests(unittest.TestCase):
    def test_bad_bounds_and_overwrite_rejected_before_encoding(self):
        with tempfile.TemporaryDirectory() as folder:
            movie = Path(folder) / "movie.mp4"
            movie.write_bytes(b"keep")
            with self.assertRaisesRegex(ValueError, "output"):
                review_clip.review(movie, 0, 1, movie)
            for start, end in [(-1, 2), (2, 2), (math.nan, 2), (0, math.inf)]:
                with self.assertRaisesRegex(ValueError, "finite"):
                    review_clip.review(movie, start, end, movie.with_name("review.mp4"))
            self.assertEqual(movie.read_bytes(), b"keep")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
    def test_mix_order_and_truncated_window(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "two tracks.mkv"
            out = Path(folder) / "pair.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=160x90:d=3",
                            "-f", "lavfi", "-i", "sine=f=440:d=3", "-f", "lavfi", "-i", "sine=f=880:d=3",
                            "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "ffv1",
                            "-c:a", "pcm_s16le", str(source)], check=True)  # fmt: skip
            for tracks in [(0, 0), (1, 2), (-1, None)]:
                with self.assertRaisesRegex(ValueError, "distinct"):
                    review_clip.review(source, 1, 2, out, *tracks)
            with self.assertRaisesRegex(ValueError, "incomplete"):
                review_clip.review(source, 2, 4, out)
            self.assertFalse(out.exists())
            review_clip.review(source, 0.5, 1.5, out, 1, 0)
            raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(out),
                                           "-ac", "1", "-ar", "8000", "-f", "s16le", "-"])  # fmt: skip
            samples = array.array("h", raw)
            if sys.byteorder == "big":
                samples.byteswap()
            # Count rising zero crossings over the middle half of each second.
            for index, expected in enumerate([880, 440]):
                start = 8000 * index + 2000
                tone = samples[start : start + 4000]
                self.assertAlmostEqual(2 * sum(a < 0 <= b for a, b in zip(tone, tone[1:])), expected, delta=5)
