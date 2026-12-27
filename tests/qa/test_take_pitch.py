"""Takes held against their actors' pitch, and the clips they are made from."""

import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing import core
from dubbing.audio import pitch
from dubbing.qa import fit, take_pitch

SR = 16000


def tone(hz, seconds=1.0):
    t = np.arange(int(seconds * SR)) / SR
    return sum(np.sin(2 * np.pi * hz * k * t) / k for k in range(1, 6)) * 0.1


class TakePitchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        for target, value in (("WORK", self.root / "work"), ("JOBS", self.root / "jobs")):
            patcher = patch.object(core, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def part(self, name, *spoken, voice="speaker_a", render=None):
        """A part whose actor speaks one second at each of these pitches."""
        work = core.part_dir(name)
        work.mkdir(parents=True)
        (core.JOBS / name).mkdir(parents=True)
        lines = [{"start": float(i), "end": i + 1.0, "voice": voice, "text": "Hello."} for i in range(len(spoken))]
        core.save_json(work / "segments.json", {"job_id": name, "source_lang": "ja", "target_lang": "en"})
        core.save_json(work / "script.json", {"lines": lines, "render": render or {}})
        sf.write(core.JOBS / name / "vocals.wav", np.concatenate([tone(hz) for hz in spoken]), SR)
        return lines

    def take(self, hz):
        path = self.root / f"take{hz}.wav"
        sf.write(path, tone(hz), SR)
        return path

    def test_a_take_must_be_far_from_both_the_line_and_the_usual_pitch(self):
        lines = self.part("clip", 120, 120, 120, 240)
        actors = take_pitch.Actors("clip", lines)
        off, note = actors.off(0, self.take(230))
        self.assertAlmostEqual(off, 11.3, delta=0.4)
        self.assertIn("above the actor (120 Hz here and 120 Hz usually)", note)
        self.assertIn("below", actors.off(0, self.take(75))[1])
        self.assertEqual(actors.off(0, self.take(150)), (0, None))
        # The actor is excited in the last line: a take as high, or as calm as usual, is his.
        self.assertEqual(actors.off(3, self.take(230)), (0, None))
        self.assertEqual(actors.off(3, self.take(120)), (0, None))

    def test_a_voice_needs_a_few_lines_before_it_has_a_usual_pitch(self):
        lines = self.part("clip", 120, 120)
        self.assertEqual(take_pitch.Actors("clip", lines).off(0, self.take(300)), (0, None))

    def test_the_job_s_other_parts_count_toward_the_usual_pitch(self):
        core.job_dir("sample").mkdir(parents=True)
        core.save_json(core.job_dir("sample") / "job.json", {"slug": "sample"})
        self.addCleanup(core.use_job, core.active_job())
        first, second = self.part("sample-01", 120, 120), self.part("sample-02", 125)
        take_pitch.Actors("sample-01", first)
        actors = take_pitch.Actors("sample-02", second)
        self.assertAlmostEqual(actors.usual["speaker_a"], 120, delta=2)
        self.assertGreater(actors.off(0, self.take(240))[0], take_pitch.OFF)

    def test_only_new_windows_are_measured_again(self):
        lines = self.part("clip", 120, 120, 120)
        first = take_pitch.measure("clip", lines)
        lines[1]["end"] = 1.9
        with patch.object(pitch, "read", wraps=pitch.read) as read:
            again = take_pitch.measure("clip", lines)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(again[0], first[0])
        core.save_json(core.part_dir("clip") / "segments.json", {"job_id": "other"})
        self.assertIsNone(take_pitch.measure("clip", lines))  # split again: what was measured is another cut's

    def test_nothing_is_held_against_a_part_without_separated_voices(self):
        lines = self.part("clip", 120, 120, 120)
        (core.JOBS / "clip" / "vocals.wav").unlink()
        actors = take_pitch.Actors("clip", lines)
        self.assertEqual(actors.off(0, self.root / "no such take.wav"), (0, None))

    def warnings(self, clip, *pitches, render=None):
        self.part(
            "clip",
            *(pitches or (120, 120, 120, 200)),
            render=render or {"fallback_voices": {"speaker_a": "speaker_a_fb"}},
        )
        voices = {
            "speaker_a": {"ref_text": "x", "from": "clip", "clips": [[0, 2]]},
            "speaker_a_fb": {"ref_text": "x", "from": "clip", "clips": [clip], "fallback_of": "speaker_a"},
        }
        with (
            patch.object(fit, "load_voices", return_value=voices),
            patch.object(
                fit, "fallback_voice", side_effect=lambda line, mode, voices: mode["fallback_voices"]["speaker_a"]
            ),
        ):
            return fit.pitch_warnings("clip")

    def test_warns_about_a_fallback_clip_in_an_unusual_pitch(self):
        ((must, warning),) = self.warnings([3, 4], 120, 120, 120, 160)
        self.assertIn("speaker_a_fb's reference is at 160 Hz, speaker_a usually at 120 (+5 semitones)", warning)
        self.assertIn("come out high", warning)
        self.assertFalse(must)

    def test_a_fallback_clip_in_another_voice_must_be_replaced(self):
        ((must, warning),) = self.warnings([3, 4])
        self.assertIn("(+9 semitones)", warning)
        self.assertIn("Somebody else may be talking in speaker_a_fb's clips", warning)
        self.assertTrue(must)

    def test_a_shout_may_serve_shouted_lines(self):
        with patch.object(take_pitch, "usual", return_value={"speaker_a": 120}):
            ((must, _),) = self.warnings([3, 4], 200, 200, 120, 200)
        self.assertFalse(must)

    def test_an_ordinary_fallback_clip_passes(self):
        self.assertEqual(self.warnings([1, 2]), [])


if __name__ == "__main__":
    unittest.main()
