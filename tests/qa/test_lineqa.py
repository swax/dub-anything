"""Kept takes must be scored using the current language QA rules, and the CPU hears in int8."""

import contextlib
import hashlib
import io
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing import core
from dubbing.qa import lineqa


class KeptTakeTests(unittest.TestCase):
    def check_kept(self, want, current, earlier, stale_notes, stale_ratio, *, lang="yue", reroll=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            work = root / "clip"
            (work / "takes").mkdir(parents=True)
            (work / "segments.json").write_text(json.dumps({"job_id": "job"}), encoding="utf-8")
            (work / "script.json").write_text(
                json.dumps({"lines": [{"voice": "speaker_a", "text": want, "start": 0.0, "end": 1.0}]}),
                encoding="utf-8",
            )
            wav = root / "current.wav"
            wav.write_bytes(b"current")
            (work / "takes" / "earlier.wav").write_bytes(b"earlier")
            kept = {
                "line": [
                    {
                        "got": earlier,
                        "notes": stale_notes,
                        "ratio": stale_ratio,
                        "sha": "old",
                        "settings": {},
                        "file": "earlier.wav",
                    }
                ]
            }
            (work / "takes" / "kept.json").write_text(json.dumps(kept), encoding="utf-8")
            output = io.StringIO()
            with (
                patch.object(core, "WORK", root),
                patch.object(lineqa, "langs", return_value=("en", lang)),
                patch.object(lineqa, "line_id", return_value="line"),
                patch.object(lineqa, "take_wav", return_value=wav),
                patch.object(lineqa.sf, "info", return_value=types.SimpleNamespace(duration=1.0)),
                contextlib.redirect_stdout(output),
            ):
                # check() hears each new take through the ear it is given (lineqa.Ear).
                self.last_summary = lineqa.check("clip", lambda wav, lang: current, False, reroll)
            self.last_output = output.getvalue()
            reroll_path = work / "reroll.json"
            self.last_reroll = json.loads(reroll_path.read_text(encoding="utf-8")) if reroll_path.exists() else []
            return wav.read_bytes()

    def test_recognized_written_variant_can_restore_an_earlier_take(self):
        result = self.check_kept("而家我哋出發。", "而家我哋出門。", "依家我地出發。", ["match 0.10"], 0.1)
        self.assertEqual(result, b"earlier")

    def test_stale_passing_score_cannot_restore_a_wrong_number(self):
        result = self.check_kept("我哋有三本書。", "我哋有三本新書。", "我哋有四本書。", [], 1.0)
        self.assertEqual(result, b"current")
        self.assertEqual(self.last_summary["restored"], 0)

    def test_old_passing_score_does_not_restore_an_extra_word_after_the_line(self):
        want = "Have you seen the package?"
        result = self.check_kept(want, want, want + " Uh.", [], 1.0, lang="en", reroll=True)
        self.assertEqual(result, b"current")
        result = self.check_kept(want, want + " Uh.", want, ["match 0.50"], 0.5, lang="en", reroll=True)
        self.assertEqual(result, b"earlier")
        self.assertFalse(self.last_reroll)

    def test_restoration_message_and_reroll_describe_the_restored_take(self):
        earlier = "Please deliver four small boxes to this door."
        current = "Take two big crates somewhere else."
        result = self.check_kept(
            "Please deliver three small boxes to this door.",
            current,
            earlier,
            [],
            1.0,
            lang="en",
            reroll=True,
        )
        self.assertEqual(result, b"earlier")
        message = next(line for line in self.last_output.splitlines() if "put back an earlier take" in line)
        self.assertIn(repr(earlier), message)
        self.assertNotIn(repr(current), message)
        self.assertEqual(self.last_reroll[0]["got"], earlier)
        # The runner re-mixes on this count, not on the message's wording.
        self.assertEqual(self.last_summary, {"flagged": 1, "restored": 1})


class RankTests(unittest.TestCase):
    def take(self, notes=(), ratio=1.0, off=0):
        return {"notes": list(notes), "ratio": ratio, "off": off}

    def test_words_outrank_pitch_and_pitch_outranks_a_closer_match(self):
        right_far, right_near = self.take(off=9), self.take(ratio=0.95)
        self.assertGreater(lineqa.rank(right_near), lineqa.rank(right_far))
        self.assertGreater(lineqa.rank(right_far), lineqa.rank(self.take(["match 0.50"], 0.5)))
        self.assertGreater(lineqa.rank(self.take(off=7)), lineqa.rank(right_far))
        self.assertGreater(
            lineqa.rank(self.take(["match 0.70"], 0.7, off=9)), lineqa.rank(self.take(["match 0.50"], 0.5))
        )


class PitchTests(unittest.TestCase):
    """A take that says its line right, in somebody else's pitch."""

    LINE = {"voice": "speaker_a", "text": "Hello there.", "start": 0.0, "end": 1.0}

    def check(self, work, wav, off, heard="Hello there."):
        """qa.py lines --reroll with each file's distance from the actor given by its bytes."""

        class Actors:
            def __init__(self, name, lines):
                pass

            def off(self, i, path):
                away = off.get(path.read_bytes(), 0)
                return away, f"{away} semitones above the actor" if away else None

        output = io.StringIO()
        with (
            patch.object(core, "WORK", work.parent),
            patch.object(lineqa, "langs", return_value=("ja", "en")),
            patch.object(lineqa, "line_id", return_value="line"),
            patch.object(lineqa, "take_wav", return_value=wav),
            patch.object(lineqa.take_pitch, "Actors", Actors),
            patch.object(lineqa.sf, "info", return_value=types.SimpleNamespace(duration=1.0)),
            contextlib.redirect_stdout(output),
        ):
            summary = lineqa.check("clip", lambda wav, lang: heard, False, True)
        flagged = json.loads((work / "reroll.json").read_text(encoding="utf-8")) if summary["flagged"] else []
        return summary, flagged, output.getvalue()

    def test_gets_two_fresh_takes_and_the_nearest_one_is_kept(self):
        off = {b"first": 8, b"near": 0, b"further": 11, b"still": 9}
        for fresh, kept, left in (
            ([b"near"], b"near", 0),
            ([b"further", b"near"], b"near", 0),
            ([b"further", b"still"], b"first", 1),
        ):
            with self.subTest(fresh=fresh), tempfile.TemporaryDirectory() as tmp:
                work = pathlib.Path(tmp) / "clip"
                work.mkdir()
                (work / "segments.json").write_text('{"job_id": "job"}', encoding="utf-8")
                (work / "script.json").write_text(json.dumps({"lines": [self.LINE]}), encoding="utf-8")
                wav = pathlib.Path(tmp) / "take.wav"
                wav.write_bytes(b"first")
                summary, flagged, printed = self.check(work, wav, off)
                self.assertEqual(summary, {"flagged": 1, "restored": 0})
                self.assertEqual(flagged[0]["pitch"], "8 semitones above the actor")
                self.assertNotIn("settled", flagged[0])
                self.assertIn("pitch: 8 semitones above the actor", printed)
                for n, take in enumerate(fresh, 1):
                    wav.write_bytes(take)
                    summary, flagged, printed = self.check(work, wav, off)
                    if n < len(fresh):
                        self.assertNotIn("settled", flagged[0])
                self.assertEqual(wav.read_bytes(), kept)
                self.assertEqual(summary["flagged"], left)
                if left:
                    self.assertTrue(flagged[0]["settled"])
                    self.assertIn("look at its reference", printed)

    def test_after_two_takes_from_the_actor_s_line_the_next_is_from_the_voice_s_clips(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp) / "clip"
            work.mkdir()
            (work / "segments.json").write_text('{"job_id": "job"}', encoding="utf-8")
            (work / "script.json").write_text(json.dumps({"lines": [self.LINE]}), encoding="utf-8")
            (work / "rendered.json").write_text('{"line": {"line_ref": "0.00-1.00_own1"}}', encoding="utf-8")
            wav = pathlib.Path(tmp) / "take.wav"
            off = {b"first": 8, b"further": 11}
            given_up = lineqa.off_pitch_file(work)
            for take, noted in ((b"first", False), (b"further", True)):
                wav.write_bytes(take)
                with (
                    patch.object(core, "WORK", work.parent),
                    patch.object(lineqa.lengths, "clips_overflow", return_value=False),
                ):
                    _, flagged, printed = self.check(work, wav, off)
                self.assertNotIn("settled", flagged[0])
                self.assertEqual(given_up.exists(), noted)
            self.assertEqual(list(json.loads(given_up.read_text(encoding="utf-8"))), ["0.00-1.00_own1"])
            self.assertIn("the next is from the voice's clips", printed)

    def test_a_line_that_cannot_fit_at_the_clips_pace_keeps_the_actor_s_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp) / "clip"
            work.mkdir()
            (work / "segments.json").write_text('{"job_id": "job"}', encoding="utf-8")
            script = {"lines": [self.LINE], "render": {"line_ref": True}}
            (work / "script.json").write_text(json.dumps(script), encoding="utf-8")
            (work / "rendered.json").write_text('{"line": {"line_ref": "0.00-1.00_own1"}}', encoding="utf-8")
            wav = pathlib.Path(tmp) / "take.wav"
            for take in (b"first", b"further"):
                wav.write_bytes(take)
                with patch.object(lineqa.lengths, "clips_overflow", return_value=True) as overflow:
                    _, flagged, printed = self.check(work, wav, {b"first": 8, b"further": 11})
            self.assertEqual(overflow.call_args.args[1:3], (0, script["render"]))
            self.assertTrue(flagged[0]["settled"])
            self.assertIn("would run past its room", printed)
            with patch.object(core, "WORK", work.parent):
                self.assertFalse(lineqa.off_pitch_file(work).exists())
            self.assertEqual(wav.read_bytes(), b"first")

    def test_wrong_words_still_say_so_beside_the_pitch(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp) / "clip"
            work.mkdir()
            (work / "segments.json").write_text('{"job_id": "job"}', encoding="utf-8")
            (work / "script.json").write_text(json.dumps({"lines": [self.LINE]}), encoding="utf-8")
            wav = pathlib.Path(tmp) / "take.wav"
            wav.write_bytes(b"first")
            _, flagged, printed = self.check(work, wav, {b"first": 8}, heard="Yellow bear.")
            self.assertEqual(flagged[0]["got"], "Yellow bear.")
            self.assertIn("match", printed)
            self.assertIn("pitch: 8 semitones", printed)


class NextStepTests(unittest.TestCase):
    """What a flagged line gets next, decided from the takes it has had."""

    def step(self, said, failed, own=None, engine_got=None, overflows=False):
        step, note = lineqa.next_step(said, own, failed, engine_got, lambda: overflows)
        self.assertEqual(note is None, step == "fresh")
        return step

    def test_wrong_words_settle_on_the_second_failed_take(self):
        self.assertEqual([self.step(False, n) for n in (1, 2, 3)], ["fresh", "settled", "settled"])
        self.assertEqual(self.step(False, 2, own="0.00-1.00"), "settled")

    def test_a_wrong_pitch_gets_one_more_take(self):
        self.assertEqual([self.step(True, n) for n in (1, 2, 3)], ["fresh", "fresh", "settled"])

    def test_after_two_takes_from_the_actor_s_line_the_next_is_from_the_clips_if_it_fits(self):
        self.assertEqual([self.step(True, n, own="0.00-1.00") for n in (1, 2)], ["fresh", "clips"])
        self.assertEqual(self.step(True, 2, own="0.00-1.00", overflows=True), "settled")

    def test_a_right_engine_take_is_converted_again_however_many_takes_failed(self):
        self.assertEqual([self.step(False, n, engine_got="Hello.") for n in (1, 5)], ["reconvert"] * 2)

    def test_the_clips_are_measured_only_when_they_are_next(self):
        def measured():
            raise AssertionError("measured")

        for said, own, failed in ((True, None, 2), (False, "0.00-1.00", 2), (True, "0.00-1.00", 1)):
            lineqa.next_step(said, own, failed, None, measured)

    def test_settling_can_be_turned_off_for_wrong_words(self):
        with patch.object(lineqa, "SETTLE_TAKES", 0):
            self.assertEqual(self.step(False, 9), "fresh")


class RollsKeyTests(unittest.TestCase):
    def test_a_seed_and_its_profile_are_the_same_way_of_making_a_take(self):
        settings = {"steps": 32, "effect": "broadcast"}
        old = json.dumps({**settings, "speed": None, "seed": None}, sort_keys=True)
        expected = "L0:" + hashlib.sha1(old.encode()).hexdigest()[:8]
        self.assertEqual(lineqa.rolls_key("L0", settings), expected)
        self.assertEqual(lineqa.rolls_key("L0", {**settings, "seed": 42, "seed_profile": "private-a"}), expected)
        self.assertEqual(
            lineqa.comparable_settings({**settings, "seed_profile": "private-a"}),
            lineqa.comparable_settings({**settings, "seed_profile": "private-b"}),
        )


class EarTests(unittest.TestCase):
    """Whisper on the CPU (an AMD GPU, a Mac) hears in int8; on the GPU as before."""

    def ear(self, on_gpu):
        with patch("dubbing.audio.whisper_safe.whisper_on_gpu", return_value=on_gpu):
            return lineqa.Ear()

    def test_cpu_hears_in_int8_and_gpu_as_before(self):
        for on_gpu, compute_type, tag in ((False, "int8", "v3-int8"), (True, "default", "v3")):
            with self.subTest(on_gpu=on_gpu):
                ear = self.ear(on_gpu)
                with (
                    patch.object(lineqa, "WhisperModel") as model,
                    patch.object(lineqa, "hold_gpu_for_whisper"),
                    patch.object(lineqa, "hear", return_value="Hello."),
                ):
                    self.assertEqual(ear("take.wav", "en"), "Hello.")
                self.assertEqual(model.call_args.kwargs["compute_type"], compute_type)
                self.assertEqual(ear.tag, tag)

    def test_a_take_heard_in_float32_is_heard_again_in_int8(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            work = root / "clip"
            work.mkdir()
            (work / "segments.json").write_text(json.dumps({"job_id": "job"}), encoding="utf-8")
            line = {"voice": "speaker_a", "text": "Hello.", "start": 0.0, "end": 1.0}
            (work / "script.json").write_text(json.dumps({"lines": [line]}), encoding="utf-8")
            wav = root / "take.wav"
            wav.write_bytes(b"take")
            # Heard before as GPU and float32 ears key it.
            heard = {f"v3:en:{lineqa.file_sha(wav)}": "Hello."}
            for on_gpu, hears in ((True, 0), (False, 1)):
                with self.subTest(on_gpu=on_gpu):
                    (work / "heard.json").write_text(json.dumps(heard), encoding="utf-8")
                    ear = self.ear(on_gpu)
                    with (
                        patch.object(core, "WORK", root),
                        patch.object(lineqa, "langs", return_value=("ja", "en")),
                        patch.object(lineqa, "line_id", return_value="line"),
                        patch.object(lineqa, "take_wav", return_value=wav),
                        patch.object(lineqa, "WhisperModel"),
                        patch.object(lineqa, "hold_gpu_for_whisper"),
                        patch.object(lineqa, "hear", return_value="Hello.") as hear,
                        patch.object(lineqa.sf, "info", return_value=types.SimpleNamespace(duration=1.0)),
                        contextlib.redirect_stdout(io.StringIO()),
                    ):
                        lineqa.check("clip", ear, False, False)
                    self.assertEqual(hear.call_count, hears)
                    self.assertIn(f"{ear.tag}:en:{lineqa.file_sha(wav)}", json.loads((work / "heard.json").read_text()))
