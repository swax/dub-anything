"""A song's singer stays out of the pauses between dubbed lines."""

import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.audio import voice_free
from dubbing.jobs import directed_script

RATE = 1000


class VoiceFreeTests(unittest.TestCase):
    def setUp(self):
        t = np.arange(4 * RATE) / RATE
        self.voice = np.repeat(0.3 * np.sin(2 * np.pi * 40 * t)[:, None], 2, axis=1)
        self.music = np.repeat(0.1 * np.sin(2 * np.pi * 7 * t)[:, None], 2, axis=1)
        self.lines = [{"start": 1.0, "end": 1.5}, {"start": 2.0, "end": 2.5}]
        inside = np.zeros(len(t))
        for line in self.lines:
            inside = np.maximum(inside, (t >= line["start"]) & (t < line["end"]))
        self.dub = np.repeat((0.2 * inside)[:, None], 2, axis=1)
        # As VoiceStudio mixes: the music throughout, the voice outside the windows, the dub inside them.
        mask = voice_free.dialogue_mask(self.lines, 0, len(t), RATE)
        self.mix = self.music + self.voice * (1 - mask) + self.dub

    def level(self, x, a, b):
        return float(np.abs(x[round(a * RATE) : round(b * RATE)]).max())

    def test_pauses_lose_the_voice_and_lines_and_the_rest_stay(self):
        out, (before, after) = voice_free.remove(
            self.mix, self.voice, self.lines, [{"start": 0.7, "end": 2.8, "fade": 0.2}], RATE
        )
        wanted = self.music + self.dub
        for a, b in ((1.0, 1.5), (1.5, 2.0), (2.0, 2.5)):
            self.assertLess(self.level(out - wanted, a, b), 1e-9)
        for a, b in ((0, 0.7), (2.8, 4)):
            np.testing.assert_array_equal(
                out[round(a * RATE) : round(b * RATE)], self.mix[round(a * RATE) : round(b * RATE)]
            )
        self.assertLess(after, before - 5)
        self.assertLess(np.abs(np.diff(out[700:1000] - self.mix[700:1000], axis=0)).max(), 0.1)  # it fades, not cuts

    def test_refuses_unusable_spans(self):
        good = {"start": 1, "end": 2}
        self.assertEqual(voice_free.problems({"voice_free": [good, {"start": 2, "end": 3, "note": "song"}]}), [])
        for spans in (
            {},
            [{"start": 1}],
            [{"start": 2, "end": 1}],
            [{"start": 1, "end": float("nan")}],
            [{**good, "fade": 0}],
            [{**good, "gain": 1}],
            [good, {"start": 1.5, "end": 3}],
        ):
            with self.subTest(spans=spans):
                self.assertTrue(voice_free.problems({"voice_free": spans}))
        kept = {"voice_free": [good], "captions": [{"start": 1.2, "end": 1.4, "text": "Kept."}]}
        self.assertIn("caption", voice_free.problems(kept)[0])
        self.assertIn("caption", " ".join(directed_script.ready_problems({"lines": [], **kept})))

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_writes_beside_the_mix_and_stops_on_stems_of_another_mix(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            mix, voice = Path(tmp) / "part.en.wav", Path(tmp) / "vocals.wav"
            script = {"lines": self.lines, "voice_free": [{"start": 0.5, "end": 3}]}
            sf.write(mix, np.repeat(self.mix, 48, axis=0), 48000, subtype="FLOAT")
            sf.write(voice, np.repeat(self.voice, 48, axis=0), 48000, subtype="FLOAT")
            before = mix.read_bytes()
            out, rate = sf.read(voice_free.write(mix, voice, script))
            self.assertEqual((rate, len(out)), (48000, 4 * 48000))
            self.assertLess(np.abs(out[round(1.6 * 48000) : round(1.9 * 48000)]).max(), 0.11)
            self.assertEqual(mix.read_bytes(), before)
            sf.write(voice, np.repeat(-self.voice, 48, axis=0), 48000, subtype="FLOAT")
            with self.assertRaisesRegex(SystemExit, "doesn't match"):
                voice_free.write(mix, voice, script)


if __name__ == "__main__":
    unittest.main()
