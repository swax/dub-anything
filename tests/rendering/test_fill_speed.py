"""First-take predictions must not slow unmeasured speech into an overflow."""

import pathlib
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing import core
from dubbing.casting import voicecast
from dubbing.jobs.directed_script import ready_problems
from dubbing.rendering import lengths
from dubbing.rendering.pacing import fill_speed, fitting_published_pace, override_speed, published_remix_paces


class FillSpeedTests(unittest.TestCase):
    def test_final_remix_requires_every_published_take_to_fit(self):
        settings = {"a": {"steps": 32, "speed": 0.8}, "b": {"steps": 32, "speed": 0.8}}
        published = {"a": {"steps": 32}, "b": {"steps": 32}}
        rows = [{"i": 0, "speech": 0.8, "room": 1.3}, {"i": 1, "speech": 0.8, "room": 1.3}]
        self.assertEqual(published_remix_paces(["a", "b"], settings, published, rows), {"a": 1.0, "b": 1.0})
        for bad in (None, 0, float("nan"), 1.29, 1.4):
            with self.subTest(bad=bad):
                self.assertIsNone(
                    published_remix_paces(["a", "b"], settings, published, [rows[0], {**rows[1], "speech": bad}])
                )
        self.assertIsNone(published_remix_paces(["a", "b"], settings, published, rows[:1]))

    def test_final_remix_cannot_reuse_another_lines_old_conditioning_or_quality(self):
        rows = [{"i": 0, "speech": 0.8, "room": 1.3}, {"i": 1, "speech": 0.8, "room": 1.3}]
        for field in ("line_ref", "fallback_sig", "steps", "seed", "effect", "instruct"):
            with self.subTest(field=field):
                settings = {"a": {"steps": 32, "speed": 0.8}, "b": {field: "new", "speed": 0.8}}
                published = {"a": {"steps": 32}, "b": {field: "old"}}
                self.assertIsNone(published_remix_paces(["a", "b"], settings, published, rows))
        self.assertIsNone(published_remix_paces(["a"], {"a": {"steps": 32}}, {}, rows))

    def test_final_remix_respects_directed_pace_and_validates_all_speeds(self):
        rows = [{"i": 0, "speech": 0.8, "room": 1.3}]
        settings, published = {"a": {"speed": 0.8}}, {"a": {"speed": 1.0}}
        self.assertIsNone(published_remix_paces(["a"], settings, published, rows, directed={"a"}))
        for bad in (True, float("nan"), 0.7, 1.3, "fast"):
            with self.subTest(bad=bad):
                self.assertIsNone(published_remix_paces(["a"], {"a": {"speed": bad}}, published, rows))
                self.assertIsNone(published_remix_paces(["a"], settings, {"a": {"speed": bad}}, rows))

    def test_rejected_adjustment_can_reuse_fitting_published_pace(self):
        spec = {"steps": 32, "line_ref": "own"}
        self.assertEqual(fitting_published_pace({**spec, "speed": 0.8}, spec, {"speech": 0.8, "room": 1.3}), 1.0)

    def test_recovery_requires_current_reference_and_other_settings(self):
        for field in ("line_ref", "fallback_ref", "steps", "seed", "effect"):
            with self.subTest(field=field):
                self.assertIsNone(
                    fitting_published_pace({field: "new", "speed": 0.8}, {field: "old"}, {"speech": 0.8, "room": 1.3})
                )

    def test_recovery_requires_a_measured_take_inside_the_current_room(self):
        for speech in (None, 0, float("nan"), 1.29, 1.4):
            with self.subTest(speech=speech):
                self.assertIsNone(
                    fitting_published_pace({"steps": 32, "speed": 0.8}, {"steps": 32}, {"speech": speech, "room": 1.3})
                )

    def test_unchanged_or_invalid_pace_is_not_an_automatic_adjustment(self):
        for old, new in ((1, 1), (True, 0.8), (1, float("nan")), (1.3, 0.8)):
            with self.subTest(old=old, new=new):
                self.assertIsNone(
                    fitting_published_pace(
                        {"steps": 32, "speed": new}, {"steps": 32, "speed": old}, {"speech": 0.8, "room": 1.3}
                    )
                )

    def test_unmeasured_short_prediction_stays_at_natural_pace(self):
        self.assertEqual(fill_speed(1.2, 2.0, power=1 / 0.7, measured=False), 1.0)

    def test_published_short_take_can_still_slow_down(self):
        self.assertEqual(fill_speed(1.2, 2.0, power=1 / 0.7), 0.8)

    def test_unmeasured_long_prediction_can_speed_up(self):
        self.assertEqual(fill_speed(2.5, 1.0, measured=False), 1.25)

    def test_measured_correction_keeps_previous_speed(self):
        self.assertAlmostEqual(fill_speed(1.1, 1.0, previous=1.1), 1.21)

    def test_directed_pace_overrides_automatic_slowdown(self):
        segment, settings = {"speed": 0.8}, {"speed": 0.8, "steps": 32}
        override_speed(segment, settings, 0.95)
        self.assertEqual(segment, {"speed": 0.95})
        self.assertEqual(settings, {"speed": 0.95, "steps": 32})

    def test_natural_pace_matches_published_settings_without_speed(self):
        segment, settings = {"speed": 0.8}, {"speed": 0.8, "steps": 32}
        override_speed(segment, settings, 1.0)
        self.assertEqual(segment, {})
        self.assertEqual(settings, {"steps": 32})

    def test_directed_pace_rejects_invalid_values(self):
        for speed in (True, None, float("nan"), float("inf"), 0.7, 1.3, "fast"):
            with self.subTest(speed=speed), self.assertRaises(ValueError):
                override_speed({}, {}, speed)

    def test_readiness_validates_directed_pace(self):
        for speed in (True, None, float("nan"), 0.7, 1.3):
            with self.subTest(speed=speed):
                self.assertTrue(ready_problems({"lines": [{"start": 0, "end": 1, "text": "Hi.", "speed": speed}]}))
        self.assertFalse(ready_problems({"lines": [{"start": 0, "end": 1, "text": "Hi.", "speed": 1.0}]}))

    def test_fit_does_not_credit_automatic_speed_when_pace_is_directed(self):
        script = {
            "lines": [{"start": 0, "end": 1, "voice": "voice", "text": "Hello.", "speed": 1.0}],
            "render": {"fill": True, "line_ref": False},
        }
        docs = {
            "segments.json": {"job_id": "job"},
            "script.json": script,
            "rendered.json": {},
            "voices.json": {"voice": {"clips": [], "ref_text": "Reference."}},
        }
        with (
            patch.object(core, "load_json", side_effect=lambda path, default=None: docs[path.name]),
            patch.object(core, "langs", return_value=("ja", "en")),
            patch.object(voicecast, "line_id", return_value="line"),
            patch.object(voicecast, "voice_wav", return_value=pathlib.Path("reference.wav")),
            patch.object(core, "take_wav", return_value=SimpleNamespace(exists=lambda: False)),
            patch.object(lengths, "take_length", return_value=1.5),
        ):
            row = lengths.fit_rows("clip", predict=True)[0]
        self.assertEqual(row["flag"], "OVER?")
        self.assertEqual(row["est"], 1.5)


class ClipsPaceTests(unittest.TestCase):
    def test_a_take_from_the_clips_is_measured_against_the_line_s_room(self):
        lines = [{"voice": "a", "text": "Hello.", "start": 1.0, "end": 3.0}, {"voice": "a", "start": 3.0, "end": 4.0}]
        voices = {"a": {"clips": [[0, 4]], "ref_text": "Hi."}, "calm": {"wav": "calm.wav"}}

        def overflows(length, mode=None, **line):
            with (
                patch.object(lengths, "take_length", return_value=length),
                patch.object(lengths.voicecast, "voice_wav", side_effect=str),
                patch.object(lengths.references, "fallback_voice", return_value=line.pop("fallback", "a")),
                patch.object(lengths, "part_length", return_value=60.0),
            ):
                return lengths.clips_overflow([{**lines[0], **line}, lines[1]], 0, mode or {}, voices, "job")

        self.assertFalse(overflows(2.6))  # 2.3 s of room, at fill's fastest
        self.assertTrue(overflows(2.8))
        self.assertTrue(overflows(2.6, {"fill": False}))
        self.assertTrue(overflows(2.6, speed=1.0))
        self.assertFalse(overflows(9.0, fallback="calm"))  # nothing to estimate it from


class FirstTakeGuardTests(unittest.TestCase):
    def test_room_is_the_window_a_borrowed_gap_and_the_overflow_budget(self):
        lines = [{"start": 1.0, "end": 2.0}, {"start": 2.1, "end": 3.0}, {"start": 4.0, "end": 5.0}]
        self.assertAlmostEqual(lengths.room(lines, 0), 1.0 + 0.05 + 0.3)  # a 0.1 s gap, less its buffer
        self.assertAlmostEqual(lengths.room(lines, 1), 0.9 + 0.25 + 0.3)  # at most 0.25 s of a long gap
        self.assertAlmostEqual(lengths.room(lines, 2, overflow=0.0), 1.0)  # the last line borrows nothing
        self.assertAlmostEqual(lengths.room(lines, 2, length=5.1), 1.1)  # and nothing past the part's end

    def test_a_short_estimate_is_trusted_least(self):
        self.assertAlmostEqual(lengths.first_take_bound(1.1), 1.65)  # half again: 1.1 s came out at 1.63 s
        self.assertAlmostEqual(lengths.first_take_bound(0.6), 1.0)  # never less than 0.4 s
        self.assertAlmostEqual(lengths.first_take_bound(2.4), 2.8)  # a longer line: nine in ten within 0.4 s

    def test_guard_speed_keeps_a_long_first_take_inside_its_room(self):
        # The line that blocked a part: estimated 1.1 s in 1.48 s of room, said in 1.63 s.
        speed = lengths.guard_speed(1.1, 1.48)
        self.assertGreater(speed, 1.1)
        self.assertLessEqual(lengths.at_speed(1.63, speed), 1.48)
        self.assertIsNone(lengths.guard_speed(1.1, 2.0))  # room to spare: natural pace
        self.assertEqual(lengths.guard_speed(1.2, 1.0), lengths.FILL_SPEED[1])  # never past fill's fastest
        self.assertIsNone(lengths.guard_speed(1.0, 0.0))

    def test_a_quiet_reference_raises_the_bound(self):
        self.assertAlmostEqual(lengths.first_take_bound(2.93, quiet=4.39), 4.39 + lengths.QUIET_MARGIN)
        self.assertAlmostEqual(lengths.first_take_bound(2.4, quiet=2.4), 2.8)  # never lowers it
        self.assertAlmostEqual(lengths.first_take_bound(2.4, quiet=None), 2.8)

    def test_guard_speed_keeps_a_quiet_references_first_take_inside_its_room(self):
        # Lines that blocked a part: (estimate, with the gain, room, said in).
        for plain, quiet, room, said in ((2.93, 4.39, 3.63, 4.10), (3.24, 4.09, 3.79, 4.14), (2.74, 3.43, 3.06, 3.36)):
            with self.subTest(said=said):
                before = lengths.guard_speed(plain, room)
                self.assertGreater(lengths.at_speed(said, before or 1.0), room)
                speed = lengths.guard_speed(plain, room, quiet=quiet)
                self.assertLessEqual(lengths.at_speed(said, speed), room)
        self.assertIsNone(lengths.guard_speed(2.0, 3.63, quiet=2.2))  # little gain: room to spare as before

    def test_reference_frames_with_omnivoices_gain_on_a_quiet_clip(self):
        import numpy as np
        import soundfile as sf

        # One second of quiet speech, then a second just under the trim's -50 dBFS until raised.
        clip = np.concatenate([np.full(24000, 0.05), np.full(24000, 0.002)]).astype("float32")

        def trim(wav, sr, **kw):
            return wav[:, wav[0].abs() > 10 ** (-50 / 20)]

        fake_audio = SimpleNamespace(functional=SimpleNamespace(resample=lambda wav, sr, to: wav))
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(sys.modules, {"torchaudio": fake_audio}),
            patch.object(lengths, "_omnivoice", return_value=(None, None, trim, None)),
        ):
            path = str(pathlib.Path(tmp) / "quiet.wav")
            sf.write(path, clip, 24000)
            self.assertEqual(lengths._ref_frames(path, 1.0), 25)  # the quiet second is trimmed away
            self.assertEqual(lengths._ref_frames(path, 1.0, True), 50)  # raised to RMS 0.1, it stays
            sf.write(path, clip * 4, 24000)  # loud enough already: no gain, the same either way
            self.assertEqual(lengths._ref_frames(path, 2.0, True), lengths._ref_frames(path, 2.0))

    def test_the_longest_estimate_passes_and_a_little_more_is_flagged(self):
        for available in (0.7, 1.0, 1.3, 1.55, 2.5, 6.0):
            with self.subTest(available=available):
                longest = lengths.longest(available)
                self.assertEqual(lengths.crowding(longest, available), "")
                self.assertEqual(lengths.crowding(longest + 0.03, available), "risk")
                self.assertEqual(lengths.crowding(available * 1.2, available), "OVER?")
        self.assertEqual(lengths.longest(0.3), 0.0)  # nothing fits
        self.assertEqual(lengths.crowding(1.2, 1.5), "risk")  # such a line can run half again as long
        self.assertEqual(lengths.crowding(1.2, 1.51, sure=True), "")

    def test_a_budget_is_the_length_rule_turned_round(self):
        import numpy as np
        import soundfile as sf

        # OmniVoice's rule with every character weighing 1: length by weight, short ones stretched.
        def estimate(text, ref_text, frames, low_threshold=50):
            plain = frames * len(text) / len(ref_text)
            short = low_threshold and plain < low_threshold
            return low_threshold * (plain / low_threshold) ** (1 / 3) if short else plain

        rule = SimpleNamespace(estimate_duration=estimate, calculate_total_weight=len)
        engine = (rule, lambda text: text, None, lambda text, lang: text)
        lines = [
            {"start": 0.0, "end": 1.0, "ja": "x" * 40},  # said fast, to its end
            {"start": 1.1, "end": 5.1, "ja": "x" * 40},  # said slowly, with a pause after it
            {"start": 6.0, "end": 7.0, "ja": ""},
            {"start": 7.0, "end": 8.0, "ja": "x"},  # nothing heard there
        ]
        spans = [(0.0, 1.0), (1.1, 4.1)]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(lengths, "_omnivoice", return_value=engine),
            patch.object(lengths, "clip_frames", lambda audio, sr, gain=False: len(audio) * 25 // sr),
            patch.object(lengths.LANGUAGES["en"], "CHARACTER_WEIGHT", 1),
        ):
            wav = pathlib.Path(tmp) / "vocals.wav"
            sf.write(wav, np.zeros(16000 * 9, dtype="float32"), 16000)
            found = lengths.budgets(wav, lines, spans, "ja", "en")
            for i, line in enumerate(lines[:2]):
                own = pathlib.Path(tmp) / f"{i}.wav"
                sf.write(own, np.zeros(round(16000 * (line["end"] - line["start"])), dtype="float32"), 16000)
                letters, most = (lengths.take_length(own, line["ja"], "y" * size) for size in found[i])
                self.assertAlmostEqual(letters, spans[i][1] - spans[i][0], delta=0.06)
                self.assertAlmostEqual(most, lengths.longest(lengths.room(lines, i)), delta=0.06)
            self.assertEqual(found[2:], [None, None])
            self.assertEqual(lengths.budgets(wav, lines, spans, "ja", "ja"), [None] * 4)  # no weight known

    def test_a_draft_line_that_starts_and_ends_at_one_time_has_no_clip(self):
        import numpy as np

        self.assertEqual(lengths.clip_frames(np.zeros(0, dtype="float32"), 16000), 0)

    def test_fit_flags_a_short_estimate_that_fill_could_not_rescue(self):
        def flag(estimate, window):
            lines = [{"start": 0.0, "end": window, "voice": "v", "ja": "は", "text": "Hi there."}]
            script = {"lines": lines, "render": {"fill": True, "line_ref": False, "voice": "actor"}}
            with (
                patch.object(
                    core,
                    "load_json",
                    side_effect=lambda path, default=None: (
                        {"job_id": "j"}
                        if str(path).endswith("segments.json")
                        else script
                        if str(path).endswith("script.json")
                        else {}
                    ),
                ),
                patch.object(core, "langs", return_value=("ja", "en")),
                patch.object(core, "take_wav", return_value=pathlib.Path("missing.wav")),
                patch.object(voicecast, "line_id", return_value="L1"),
                patch.object(voicecast, "load_voices", return_value={"v": {"clips": [[0, 1]], "ref_text": "は"}}),
                patch.object(voicecast, "voice_wav", return_value="v.wav"),
                patch.object(lengths, "take_length", return_value=estimate),
            ):
                return lengths.fit_rows("part", predict=True)[0]["flag"]

        self.assertEqual(flag(1.0, 1.6), "")  # 1.5 s at worst, 1.9 s of room
        self.assertEqual(flag(1.0, 0.75), "risk")  # 1.5 s at worst is 1.28 s at fill's fastest: over 1.05 s
        self.assertEqual(flag(1.4, 0.8), "OVER?")  # the estimate itself doesn't fit
