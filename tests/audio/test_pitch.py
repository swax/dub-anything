"""The NumPy pitch tracker, on sounds whose pitch is known."""

import pathlib
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.audio import contour, pitch

SR = 24000


def voice(hz, seconds=1.0, sr=SR, strength=lambda k: 1 / k):
    """A steady sound with a voice's harmonics and a little hiss."""
    t = np.arange(int(seconds * sr)) / sr
    tone = sum(strength(k) * np.sin(2 * np.pi * hz * k * t) for k in range(1, 9) if hz * k < sr / 2)
    return 0.1 * tone + np.random.default_rng(1).normal(0, 0.003, len(t))


class PitchTests(unittest.TestCase):
    def test_finds_the_pitch_of_low_and_high_voices_at_any_rate(self):
        for sr in (16000, 24000, 44100):
            for hz in (80, 120, 210, 330, 470):
                with self.subTest(sr=sr, hz=hz):
                    self.assertAlmostEqual(pitch.median(voice(hz, sr=sr), sr) / hz, 1, delta=0.02)

    def test_a_weak_fundamental_is_not_taken_for_its_octave(self):
        weak = voice(150, strength=lambda k: {1: 0.25, 2: 1.0, 3: 0.7}.get(k, 0.2))
        self.assertAlmostEqual(pitch.median(weak, SR), 150, delta=3)

    def test_the_median_covers_the_voiced_part_only(self):
        rest = np.zeros(SR)
        self.assertAlmostEqual(pitch.median(np.concatenate([rest, voice(200, 0.5), rest]), SR), 200, delta=4)
        found = pitch.pitches(np.concatenate([voice(120, 0.3), rest, voice(240, 0.6)]), SR)
        self.assertAlmostEqual(np.median(found), 240, delta=5)

    def test_silence_noise_and_a_click_have_no_pitch(self):
        self.assertIsNone(pitch.median(np.zeros(SR), SR))
        self.assertIsNone(pitch.median(np.random.default_rng(2).normal(0, 0.1, SR), SR))
        self.assertIsNone(pitch.median(voice(200, 0.06), SR))
        self.assertIsNone(pitch.median(np.empty(0), SR))

    def test_several_clips_have_one_median(self):
        both = pitch.median((voice(100, 0.4), SR), (voice(200, 1.0, 16000), 16000))
        self.assertAlmostEqual(both, 200, delta=4)

    def test_a_contour_shows_a_rise_and_a_pause(self):
        mono = np.concatenate([voice(120, 0.4), np.zeros(int(0.4 * SR)), voice(240, 0.45) * 2])
        steps = list(contour.rows(mono, SR))
        self.assertEqual([round(t, 1) for t, _, _ in steps], [0.0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2][: len(steps)])
        self.assertAlmostEqual(steps[0][2], 120, delta=3)
        self.assertIsNone(steps[2][2])
        self.assertAlmostEqual(steps[4][2], 240, delta=5)
        self.assertGreater(steps[4][1], steps[0][1] + 5)

    def test_reads_a_stretch_of_a_stereo_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "vocals.wav"
            mono = np.concatenate([voice(110), voice(220)])
            sf.write(path, np.stack([mono, mono], axis=1), SR)
            self.assertAlmostEqual(pitch.median(*pitch.read(path, 0, 1)), 110, delta=2)
            self.assertAlmostEqual(pitch.median(*pitch.read(path, 1.05, 2)), 220, delta=4)
            self.assertIsNone(pitch.median(*pitch.read(path, 5, 6)))


if __name__ == "__main__":
    unittest.main()
