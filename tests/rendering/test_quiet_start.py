"""A take's faint first breath doesn't hold its line back."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.rendering import lengths

SR = 24000


def tone(seconds, level):
    """A voiced sound: a 150 Hz pulse train, as a vowel is."""
    t = np.arange(round(seconds * SR)) / SR
    wave = sum(np.sin(2 * np.pi * 150 * k * t) / k for k in range(1, 8))
    return level * wave / np.abs(wave).max()


def breath(seconds, level):
    return level * np.random.default_rng(1).uniform(-1, 1, round(seconds * SR))


def gap(seconds):
    return np.zeros(round(seconds * SR))


class QuietStartTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wav = Path(tmp.name) / "seg.wav"

    def take(self, *pieces):
        audio = np.concatenate(pieces).astype("float32")
        sf.write(self.wav, audio, SR, subtype="PCM_16")
        os.utime(self.wav, (1_000_000, 1_000_000))
        return audio

    def test_a_breath_and_a_pause_are_silenced_and_the_words_stay(self):
        audio = self.take(breath(0.2, 0.02), gap(0.4), tone(1, 0.5), gap(0.2))
        before = lengths.speech_length(self.wav)
        held = lengths.quiet_start(self.wav)
        self.assertAlmostEqual(held, 0.45, delta=0.03)
        self.assertAlmostEqual(before - lengths.speech_length(self.wav), 0.55, delta=0.03)
        after, _ = sf.read(self.wav, dtype="float32")
        self.assertEqual(len(after), len(audio))
        words = round(0.5 * SR)
        np.testing.assert_allclose(after[words:], audio[words:], atol=1e-4)
        self.assertEqual(sf.info(self.wav).subtype, "PCM_16")
        self.assertEqual(self.wav.stat().st_mtime, 1_000_000)
        self.assertEqual(lengths.quiet_start(self.wav), 0)  # once is enough

    def test_a_breath_running_into_the_first_word_is_shortened(self):
        self.take(breath(0.6, 0.03), tone(1, 0.5))
        self.assertAlmostEqual(lengths.quiet_start(self.wav), 0.45, delta=0.03)

    def test_words_are_never_taken_for_a_breath(self):
        for name, pieces in {
            "soft first word": (tone(0.3, 0.05), gap(0.4), tone(1, 0.5)),
            "loud unvoiced start": (breath(0.3, 0.3), gap(0.2), tone(1, 0.5)),
            "short breath": (breath(0.2, 0.02), tone(1, 0.5)),
            "silence only": (gap(1),),
            "too short": (tone(0.05, 0.5),),
        }.items():
            with self.subTest(name):
                audio = self.take(*pieces)
                stored = self.wav.read_bytes()
                self.assertEqual(lengths.quiet_start(self.wav), 0)
                self.assertEqual(self.wav.read_bytes(), stored)
                self.assertEqual(len(sf.read(self.wav)[0]), len(audio))


if __name__ == "__main__":
    unittest.main()
