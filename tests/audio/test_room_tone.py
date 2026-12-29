"""The room is heard under the dubbed lines as it is between them."""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.audio import room_tone

RATE = 44100
LINES = [{"start": 3.0, "end": 5.0, "text": "One."}, {"start": 6.0, "end": 7.0, "text": "Two."}]


def db(x):
    return 10 * np.log10(np.mean(np.square(x)) + 1e-12)


class RoomToneTests(unittest.TestCase):
    def setUp(self):
        t = np.arange(10 * RATE) / RATE
        rng = np.random.default_rng(1)
        # Hiss that falls off towards the top, the same in both channels.
        hiss = np.convolve(rng.standard_normal(len(t)), 0.6 ** np.arange(12), mode="same")
        self.room = np.repeat((hiss / np.std(hiss) * 10 ** (-50 / 20))[:, None], 2, axis=1)
        # Somebody speaks for 0.3 s out of every 0.5, in the lines and between them.
        voice = 0.2 * np.sin(2 * np.pi * 220 * t) * (t % 0.5 < 0.3)
        self.voice = np.repeat(voice[:, None], 2, axis=1)
        self.inside = np.zeros(len(t), bool)
        for line in LINES:
            self.inside |= (t >= line["start"]) & (t < line["end"])
        self.pauses = self.inside & (t % 0.5 > 0.32) & (t % 0.5 < 0.48)
        self.original = self.room + self.voice
        self.script = {"lines": LINES}

    def bed(self, room):
        """The separated background: the room between the lines, `room` of it inside them."""
        return self.room * np.where(self.inside, room, 1)[:, None]

    def found(self, room=0.0, original=None, unsteady=False, **script):
        original = self.original if original is None else original
        return room_tone.missing(original, self.bed(room), {**self.script, **script}, RATE)[unsteady]

    def test_the_pauses_in_a_line_sound_like_the_room_and_the_rest_stays(self):
        mix = np.where(self.inside[:, None], self.bed(0) + self.voice, self.original)
        self.assertLess(db(mix[self.pauses]), -100)
        found = self.found()
        self.assertEqual([(a, b) for a, b, *_ in found], [(3.0, 5.0), (6.0, 7.0)])
        out = room_tone.add(mix, found, LINES, RATE, 7)
        self.assertAlmostEqual(db(out[self.pauses]), db(self.room), delta=2.0)
        np.testing.assert_array_equal(out[~self.inside], mix[~self.inside])
        np.testing.assert_allclose(out[:, 0], out[:, 1], atol=1e-9)  # a mono room stays in the middle
        np.testing.assert_array_equal(out, room_tone.add(mix, found, LINES, RATE, 7))

    def test_the_noise_has_the_spectrum_of_the_room(self):
        tone = room_tone.noise(self.found()[0][4], 5 * RATE, RATE, 3)
        _, wanted, bins = room_tone.spectra(self.room, RATE)
        _, got, _ = room_tone.spectra(tone, RATE)
        off = 10 * np.log10(got[0].mean(axis=1) / wanted[0].mean(axis=1))
        self.assertLess(np.abs(off[bins >= 8]).max(), 2.5)

    def test_only_a_room_that_is_missed_is_put_back(self):
        self.assertEqual(self.found(room=1.0), [])  # the background still has it
        self.assertEqual(self.found(room=0.7), [])  # 3 dB less of it isn't noticed
        self.assertEqual(self.found(original=self.room / 100 + self.voice), [])  # too quiet to miss
        self.assertEqual(self.found(original=self.room * 20 + self.voice), [])  # a crowd isn't noise

    def test_noise_doesnt_stand_in_for_a_sound_that_comes_and_goes(self):
        # A voice hums in a quiet room and stops for 0.2 s to breathe while the first line is spoken.
        t = np.arange(len(self.room)) / RATE
        hum = 0.011 * np.sin(2 * np.pi * 700 * t) * ~((t > 3.32) & (t < 3.52))
        original = self.room / 10 + self.voice + hum[:, None]
        self.assertEqual([w[:2] for w in self.found(original=original)], [(6.0, 7.0)])
        self.assertEqual([w[:2] for w in self.found(original=original, unsteady=True)], [(3.0, 5.0)])
        self.assertEqual(self.found(unsteady=True), [])

    def test_the_directors_own_repairs_come_first(self):
        kept = self.found(voice_free=[{"start": 5.5, "end": 8}])
        self.assertEqual([w[0] for w in kept], [3.0])
        kept = self.found(render={"ambience": [{"start": 3.5, "end": 4}]})
        self.assertEqual([w[0] for w in kept], [6.0])

    def test_a_list_of_copies_is_refused_and_an_empty_one_turns_the_repair_off(self):
        copies = {"room_tone": [{"source_start": 0.1, "start": 6.1, "end": 6.9, "gain_db": 0}]}
        for lines in (LINES, []):
            with self.assertRaisesRegex(SystemExit, r"clip-01: .* can only be \[\]"):
                room_tone.restore(Path("clip-01.en.mp4"), "clip-01", {"lines": lines, **copies})
        self.assertTrue(room_tone.off("clip-01", {"lines": LINES, "room_tone": []}))
        self.assertFalse(room_tone.off("clip-01", {"lines": LINES}))

    def test_a_mix_is_copied_only_when_something_is_added(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as said:
            folder, mix = Path(tmp), Path(tmp) / "clip-01.en.mp4"
            loaded = np.zeros((len(self.room), 2))
            with (
                mock.patch("dubbing.core.vs_job", return_value=folder),
                mock.patch("dubbing.audio.voice_free.decode", return_value=loaded),
            ):
                self.assertEqual(room_tone.restore(mix, "clip-01", self.script), mix)
                self.assertIn("stems are gone", said.getvalue())
                sf.write(folder / "audio_hq.wav", self.original, RATE)
                sf.write(folder / "no_vocals.wav", self.bed(1), RATE)
                self.assertEqual(room_tone.restore(mix, "clip-01", self.script), mix)
                sf.write(folder / "no_vocals.wav", self.bed(0), RATE)
                self.assertEqual(room_tone.restore(mix, "clip-01", {**self.script, "room_tone": []}), mix)
                new = room_tone.restore(mix, "clip-01", self.script)
            self.assertEqual(new.name, "clip-01.en.room.flac")
            self.assertIn("under 2 of 2 windows", said.getvalue())
            audio, rate = sf.read(new)
            self.assertEqual((rate, len(audio)), (48000, len(loaded)))
            self.assertGreater(np.abs(audio).max(), 0)


if __name__ == "__main__":
    unittest.main()
