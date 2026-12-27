"""A part whose export lost its last frame still sounds until the next one starts."""

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.audio import part_end, voice_free
from dubbing.media import assemble

RATE = 48000
LINES = [{"start": 0.2, "end": 0.8, "text": "One."}]


def noise(seconds, seed=1):
    return 0.05 * np.random.default_rng(seed).standard_normal((round(seconds * RATE), 2)).clip(-3, 3)


class PartEndTests(unittest.TestCase):
    def test_the_lost_end_is_the_parts_own_sound(self):
        own = noise(2)
        out = part_end.fill(own[:-600], own, LINES, RATE)
        np.testing.assert_allclose(out, own, atol=1e-12)
        mix = own.copy()
        mix[: RATE // 2] = 0  # the dub's side of the part, which has to stay
        out = part_end.fill(mix[:-600], own, LINES, RATE)
        np.testing.assert_allclose(out, mix, atol=1e-12)

    def test_the_original_takes_over_smoothly(self):
        own, mix = np.full((RATE, 2), 0.5), np.full((RATE - 480, 2), 0.3)
        out = part_end.fill(mix, own, [], RATE)[:, 0]
        self.assertEqual(out[RATE - 480 - 241], 0.3)
        self.assertAlmostEqual(out[RATE - 480 - 120], 0.4, delta=0.001)
        self.assertEqual(out[RATE - 480], 0.5)
        self.assertLess(np.abs(np.diff(out)).max(), 0.001)

    def test_a_line_that_runs_on_keeps_the_actor_out(self):
        own = noise(2)
        out = part_end.fill(own[:-600], own, [{"start": 1, "end": 2.5}], RATE)
        self.assertEqual(np.abs(out[-600:]).max(), 0)
        np.testing.assert_array_equal(out[:-600], own[:-600])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
    def test_two_parts_meet_without_a_gap(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as said:
            t = np.arange(4 * RATE) / RATE  # a chord, which the encoder keeps better than noise
            film = np.repeat(
                sum(0.05 * np.sin(2 * np.pi * hz * t) for hz in (310, 740, 1130, 2370))[:, None], 2, axis=1
            )
            root, dubs, chain = Path(tmp), [], ""
            for i in (0, 1):
                sound = film[2 * RATE * i : 2 * RATE * (i + 1)]
                own, mix = root / f"sample-0{i + 1}.mp4", root / f"sample-0{i + 1}.en.mp4"
                for path, end in ((own, 2 * RATE), (mix, 2 * RATE - 700)):
                    sf.write(root / "sound.wav", sound[:end], RATE, subtype="FLOAT")
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(root / "sound.wav"),
                                    "-c:a", "aac", "-b:a", "256k", str(path)], check=True)  # fmt: skip
                script = {"lines": LINES, "room_tone": []}
                self.assertAlmostEqual(part_end.length(mix), 2 - 700 / RATE, delta=0.0001)
                dubs.append(assemble.repaired(mix.stem, mix, script, 2.0, own))
                chain += assemble.part_audio_chain(i, 2.0, script)
                self.assertEqual(part_end.restore(own, own, script, 2.0), own)  # nothing is missing
                self.assertEqual(part_end.restore(mix, own, script, 1.9854), mix)  # or no more than rounding
                self.assertEqual(part_end.restore(mix, root / "gone.mp4", script, 2.0), mix)
            self.assertEqual([p.name for p in dubs], ["sample-01.en.whole.flac", "sample-02.en.whole.flac"])
            self.assertEqual(said.getvalue().count("the last 15 ms, lost in the export, put back"), 2)
            self.assertIn("its last 15 ms are silent, and the part's own file is gone", said.getvalue())
            joined = root / "joined.wav"
            inputs = [x for path in (dubs[0], *dubs) for x in ("-i", str(path))]  # the picture is input 0
            subprocess.run(["ffmpeg", "-v", "error", *inputs, "-filter_complex",
                            chain + "[a0][a1]concat=n=2:v=0:a=1[out]", "-map", "[out]", "-c:a", "pcm_f32le",
                            str(joined)], check=True)  # fmt: skip
            out = voice_free.decode(joined)
            self.assertEqual(len(out), len(film))
            near = slice(2 * RATE - 960, 2 * RATE + 960)
            level = np.sqrt(np.square(out[near]).reshape(-1, 96).mean(axis=1))  # 1 ms at a time
            self.assertGreater(level.min(), 0.02)
            self.assertLess(np.abs(out[near] - film[near]).max(), 0.02)


if __name__ == "__main__":
    unittest.main()
