"""Window corrections preserve speech that the director kept original."""

import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing import core
from dubbing.audio import edges


class OriginalSpeechEdgesTests(unittest.TestCase):
    def apply(self, audio, lines, captions=()):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            part = root / "sample"
            part.mkdir()
            script = {"lines": lines, "captions": list(captions)}
            (part / "script.json").write_text(json.dumps(script), encoding="utf-8")
            (part / "segments.json").write_text('{"job_id": "sample"}', encoding="utf-8")
            with (
                patch.object(core, "WORK", root),
                patch.object(edges, "JOBS", root),
                patch.object(edges, "decode_audio", return_value=audio),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                edges.check("sample", apply=True)
            return json.loads((part / "script.json").read_text(encoding="utf-8"))

    def test_soft_attack_moves_earlier_without_original_speech(self):
        audio = np.zeros(3 * edges.SR, dtype=np.float32)
        audio[int(1.05 * edges.SR) : int(1.8 * edges.SR)] = 0.1
        result = self.apply(audio, [{"start": 1.2, "end": 2.0, "text": "One moment."}])
        self.assertLess(result["lines"][0]["start"], 1.1)

    def test_soft_attack_stops_at_an_original_reply_even_with_empty_text(self):
        audio = np.zeros(3 * edges.SR, dtype=np.float32)
        audio[int(1.05 * edges.SR) : int(1.8 * edges.SR)] = 0.1
        original = {"start": 0.8, "end": 1.15, "text": ""}
        result = self.apply(audio, [{"start": 1.2, "end": 2.0, "text": "One moment."}], [original])
        self.assertEqual(result["lines"][0]["start"], 1.15)
        self.assertEqual(result["captions"], [original])

    def test_existing_overlap_does_not_grow(self):
        audio = np.zeros(3 * edges.SR, dtype=np.float32)
        audio[int(1.05 * edges.SR) : int(1.8 * edges.SR)] = 0.1
        result = self.apply(
            audio,
            [{"start": 1.2, "end": 2.0, "text": "One moment."}],
            [{"start": 1.1, "end": 1.4, "text": "Yes?"}],
        )
        self.assertEqual(result["lines"][0]["start"], 1.2)

    def test_release_extension_does_not_swallow_the_next_original_reply(self):
        audio = np.zeros(3 * edges.SR, dtype=np.float32)
        audio[int(0.5 * edges.SR) : int(1.7 * edges.SR)] = 0.1
        line = {"start": 0.5, "end": 1.5, "text": "Over there."}
        without_reply = self.apply(audio, [dict(line)])
        self.assertGreater(without_reply["lines"][0]["end"], 1.7)
        with_reply = self.apply(audio, [dict(line)], [{"start": 1.6, "end": 2.0, "text": "Thank you."}])
        self.assertEqual(with_reply["lines"][0]["end"], 1.5)

    def test_shared_boundary_does_not_move_through_original_speech(self):
        audio = np.zeros(3 * edges.SR, dtype=np.float32)
        audio[int(0.5 * edges.SR) : int(2.5 * edges.SR)] = 0.1
        audio[int(1.58 * edges.SR) : int(1.62 * edges.SR)] = 0
        lines = [
            {"start": 0.5, "end": 1.5, "text": "This way."},
            {"start": 1.5, "end": 2.5, "text": "All right."},
        ]
        without_reply = self.apply(audio, [dict(line) for line in lines])
        self.assertGreater(without_reply["lines"][0]["end"], 1.55)
        with_reply = self.apply(audio, [dict(line) for line in lines], [{"start": 1.55, "end": 1.65, "text": "Oh!"}])
        self.assertEqual(with_reply["lines"][0]["end"], 1.5)
        self.assertEqual(with_reply["lines"][1]["start"], 1.5)

    def test_lines_spoken_at_once_keep_their_overlap(self):
        audio = np.zeros(6 * edges.SR, dtype=np.float32)
        audio[int(0.5 * edges.SR) : int(5.5 * edges.SR)] = 0.1
        audio[int(3.38 * edges.SR) : int(3.44 * edges.SR)] = 0
        lines = [
            {"start": 0.5, "end": 3.5, "text": "Over here!"},
            {"start": 2.5, "end": 5.5, "text": "No, this way!"},
        ]
        self.assertEqual(self.apply(audio, [dict(line) for line in lines])["lines"], lines)

    def test_shared_boundary_in_quiet_tail_does_not_chase_deeper_noise(self):
        audio = np.zeros(3 * edges.SR, dtype=np.float32)
        audio[int(0.5 * edges.SR) : int(1.4 * edges.SR)] = 0.1
        first, last = int(1.4 * edges.SR), int(1.9 * edges.SR)
        audio[first:last] = 0.01 * np.exp(-10 * np.arange(last - first) / edges.SR)
        audio[int(2.1 * edges.SR) : int(2.5 * edges.SR)] = 0.1
        lines = [
            {"start": 0.5, "end": 1.55, "text": "This way."},
            {"start": 1.55, "end": 2.5, "text": "All right."},
        ]
        result = self.apply(audio, lines)
        self.assertEqual(result["lines"][0]["end"], 1.55)
        self.assertEqual(result["lines"][1]["start"], 1.55)

    def test_shared_boundary_settles_after_one_move_into_a_quiet_tail(self):
        audio = np.zeros(3 * edges.SR, dtype=np.float32)
        audio[int(0.5 * edges.SR) : int(1.4 * edges.SR)] = 0.1
        first, last = int(1.4 * edges.SR), int(1.9 * edges.SR)
        audio[first:last] = 0.05 * np.exp(-20 * np.arange(last - first) / edges.SR)
        audio[int(2.1 * edges.SR) : int(2.5 * edges.SR)] = 0.1
        lines = [
            {"start": 0.5, "end": 1.4, "text": "This way."},
            {"start": 1.4, "end": 2.5, "text": "All right."},
        ]
        first_result = self.apply(audio, lines)
        self.assertGreater(first_result["lines"][0]["end"], 1.4)
        second_result = self.apply(audio, first_result["lines"])
        self.assertEqual(second_result["lines"], first_result["lines"])


class EarlyWindowTests(unittest.TestCase):
    """A take starts with its window, so one that opens in silence is ahead of the lips."""

    def later(self, *sounds, window=(1.0, 3.0)):
        audio = np.zeros(4 * edges.SR, dtype=np.float32)
        for start, end, level in sounds:
            audio[int(start * edges.SR) : int(end * edges.SR)] = level
        db = edges.frames_db(audio)
        return edges.later_start(db, *window, edges.line_level(db, *window))

    def test_a_window_that_opens_in_silence_gets_the_time_the_voice_starts(self):
        self.assertAlmostEqual(self.later((1.7, 2.6, 0.1)), 1.68, delta=0.02)

    def test_a_voice_that_starts_with_its_window_is_left_alone(self):
        self.assertIsNone(self.later((1.15, 2.6, 0.1)))
        self.assertIsNone(self.later())

    def test_a_soft_first_word_counts_and_a_click_does_not(self):
        self.assertIsNone(self.later((1.02, 1.14, 0.012), (1.8, 2.6, 0.1)))
        self.assertAlmostEqual(self.later((1.02, 1.05, 0.1), (1.8, 2.6, 0.1)), 1.78, delta=0.02)
        # ... unless the line carries on from it.
        self.assertIsNone(self.later((1.02, 1.05, 0.1), (1.12, 2.6, 0.1)))

    def test_the_check_notes_it_and_moves_nothing(self):
        audio = np.zeros(4 * edges.SR, dtype=np.float32)
        audio[int(1.7 * edges.SR) : int(2.6 * edges.SR)] = 0.1
        line = {"start": 1.0, "end": 2.7, "text": "What was it?"}
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "sample").mkdir()
            (root / "sample" / "script.json").write_text(json.dumps({"lines": [line]}), encoding="utf-8")
            (root / "sample" / "segments.json").write_text('{"job_id": "sample"}', encoding="utf-8")
            with (
                patch.object(core, "WORK", root),
                patch.object(edges, "JOBS", root),
                patch.object(edges, "decode_audio", return_value=audio),
            ):
                moved, ends, joins = edges.analyse("sample", apply=True)
            kept = json.loads((root / "sample" / "script.json").read_text(encoding="utf-8"))
        self.assertEqual(kept["lines"], [line])
        ((fix, text),) = edges.messages(moved, ends, joins)
        self.assertFalse(fix)
        self.assertRegex(
            text, r"EARLY\? L00 start +1\.00 +the voice starts 6[789]0 ms later, at 1\.6[789]  What was it"
        )


class OutsideTests(unittest.TestCase):
    """The original voice going on past a window, which stays audible beside the dub."""

    def rows(self, spans, lines, captions=()):
        audio = np.zeros(6 * edges.SR, dtype=np.float32)
        for start, end, level in spans:
            audio[int(start * edges.SR) : int(end * edges.SR)] = level
        script = {"lines": [{"start": a, "end": b, "text": "One."} for a, b in lines], "captions": list(captions)}
        return edges.outside(script, audio)

    def test_voice_past_either_edge(self):
        ((i, edge, at, ms, going, db),) = self.rows([(1, 2.3, 0.1)], [(1, 2)])
        self.assertEqual((i, edge, at, going), (0, "end", 2, False))
        self.assertAlmostEqual(ms, 300, delta=10)
        self.assertAlmostEqual(db, 0, delta=0.5)
        ((_, edge, at, ms, _, db),) = self.rows([(0.8, 1, 0.03), (1, 2, 0.1)], [(1, 2)])
        self.assertEqual((edge, at), ("start", 1))
        self.assertAlmostEqual(ms, 200, delta=10)
        self.assertAlmostEqual(db, -10.5, delta=0.5)

    def test_says_where_the_voice_begins_or_stops(self):
        script = {"lines": [{"start": 60.57, "end": 62.45, "text": "I have good news!"}]}
        self.assertEqual(
            edges.outside_text(script, (0, "start", 60.57, 200, False, -1.2)),
            "L00 start   60.57  the original voice sounds 200 ms before, from 60.37, up to -1 dB  I have good news!",
        )
        self.assertIn("sounds 800+ ms on, to 63.25,", edges.outside_text(script, (0, "end", 62.45, 800, True, 0.0)))

    def test_a_voice_that_pauses_at_the_edge_and_one_that_never_stops(self):
        ((_, _, _, ms, going, _),) = self.rows([(1, 1.98, 0.1), (2.03, 2.4, 0.1)], [(1, 2)])
        self.assertAlmostEqual(ms, 400, delta=10)
        self.assertFalse(going)
        ((_, _, _, ms, going, _),) = self.rows([(1, 4, 0.1)], [(1, 2)])
        self.assertEqual((ms, going), (800, True))

    def test_nothing_for_a_short_faint_or_later_sound(self):
        for span in ((2, 2.08, 0.1), (2, 2.5, 0.002), (2.1, 2.5, 0.1)):
            self.assertEqual(self.rows([(1, 2, 0.1), span], [(1, 2)]), [])

    def test_stops_at_a_neighbouring_window_or_a_kept_line(self):
        voice = [(1, 4, 0.1)]
        self.assertEqual(self.rows(voice, [(1, 2), (2.05, 4)]), [])
        self.assertEqual(self.rows(voice, [(1, 2)], [{"start": 2, "end": 4}]), [])
        self.assertEqual(self.rows(voice, [(1, 2.5), (2, 4)]), [])
        ((_, _, _, ms, going, _),) = self.rows(voice, [(1, 2)], [{"start": 2.3, "end": 4}])
        self.assertEqual((ms, going), (300, True))


class UnscriptedTests(unittest.TestCase):
    """Speech that no line and no caption covers, which plays in the original language."""

    LINE = {"start": 1.0, "end": 2.0, "voice": "a", "ja": "おはようございます", "text": "Good morning."}

    def rows(self, spans, phrases=(), captions=(), beside=(), faint=(), flag=False):
        """What is left of `spans` beside the one line. `phrases` are (start, end, Whisper's text, the other
        texts with how far each is from it, more fields); `flag`: the others agree against Whisper."""
        audio = np.zeros(10 * edges.SR, dtype=np.float32)
        for start, end in [(1.0, 2.0), *spans]:
            audio[int(start * edges.SR) : int(end * edges.SR)] = 0.002 if (start, end) in faint else 0.1
        draft, second = [], []
        for start, end, text, others, more in phrases:
            draft.append({"start": start, "end": end, "ja": text, **more})
            if others:
                heard = {f"r{i}": list(o) for i, o in enumerate(others)}
                second.append({"start": start, "end": end, "ja": text, "flag": flag, "heard": heard})
        script = {"lines": [self.LINE], "captions": list(captions)}
        speech = sorted([(1.0, 2.0), *spans])
        return edges.unscripted(script, audio, speech, {"lines": draft}, {"lines": second}, beside=beside)

    def test_speech_the_draft_has_no_phrase_for(self):
        (row,) = self.rows([(4.0, 4.6), (6.0, 6.3)])  # the second is too short to be a word
        self.assertEqual((row["start"], row["end"], row["heard"], row["said"]), (4.0, 4.6, [], True))
        self.assertAlmostEqual(row["db"], 0, delta=0.5)
        self.assertEqual(edges.unscripted_text(row), "   4.00-   4.60  in no line, +0 dB  not in the draft")

    def test_words_two_recognizers_agree_on_are_marked(self):
        others = [("待って", 0.0), ("まって", 0.4)]
        (row,) = self.rows([(4.0, 4.3)], [(4.0, 4.4, "待って", others, {})])
        self.assertEqual((row["heard"], row["said"]), (["待って", "待って", "まって"], True))
        # Nobody agrees, a hum everybody hears, and a voice far down in the background.
        apart = [("さあ", 1.0), ("だって", 0.8)]
        self.assertFalse(self.rows([(4.0, 4.3)], [(4.0, 4.4, "待って", apart, {})])[0]["said"])
        self.assertFalse(self.rows([(4.0, 4.3)], [(4.0, 4.4, "うん", [("うん", 0.0)], {})])[0]["said"])
        self.assertFalse(self.rows([(4.0, 4.6)], [(4.0, 4.6, "待って", others, {})], faint=[(4.0, 4.6)])[0]["said"])

    def test_the_other_two_outvote_whisper(self):
        both = [("待って", 1.0), ("まって", 1.0)]
        self.assertTrue(self.rows([(4.0, 4.3)], [(4.0, 4.4, "が", both, {})], flag=True)[0]["said"])
        hums = [("うん", 1.0), ("ん", 1.0)]
        self.assertFalse(self.rows([(4.0, 4.3)], [(4.0, 4.4, "ご視聴ありがとう", hums, {})], flag=True)[0]["said"])

    def test_a_word_too_soft_for_the_detector_is_still_found(self):
        (row,) = self.rows([], [(4.0, 4.4, "時間", [("時間", 0.0)], {})])
        self.assertEqual((row["start"], row["end"], row["heard"]), (4.0, 4.4, ["時間", "時間"]))

    def test_without_second_opinions_the_draft_s_words_count(self):
        self.assertTrue(self.rows([(4.0, 4.3)], [(4.0, 4.4, "待って", (), {})])[0]["said"])
        self.assertFalse(self.rows([(4.0, 4.3)], [(4.0, 4.4, "待って", (), {"suspect": True})])[0]["said"])

    def test_nothing_where_a_line_or_a_caption_has_it(self):
        self.assertEqual(self.rows([]), [])
        self.assertEqual(self.rows([(4.0, 4.6)], captions=[{"start": 3.9, "end": 4.7, "text": "Wait!"}]), [])
        # Mostly inside the line: its edges are outside()'s to judge, and so is a voice that runs on from it.
        self.assertEqual(self.rows([], [(0.8, 2.0, "おはようございます", (), {})]), [])
        self.assertEqual(self.rows([(2.0, 2.6)], beside=[(0, "end", 2.0, 600, False, 0.0)]), [])
        # Already in the language of the dub.
        self.assertEqual(self.rows([(4.0, 4.6)], [(4.0, 4.6, "Thank you", (), {"lang": "en"})]), [])

    def test_a_phrase_drafted_across_a_pause_keeps_its_words_in_the_line(self):
        (row,) = self.rows([(4.0, 7.0)], [(1.0, 7.0, "おはようございます", (), {})])
        self.assertEqual((row["start"], row["end"], row["heard"]), (4.0, 7.0, []))

    def test_a_kanji_counts_for_two_letters(self):
        for text in ("時間", "寒い", "どうも", "엄마", "wait"):
            self.assertTrue(edges.is_word(text), text)
        for text in ("うん", "はい", "ハハハ", "嗯", "네", "oh", "", "?"):
            self.assertFalse(edges.is_word(text), text)

    def test_the_list_over_a_film_ends_with_how_to_hear_them(self):
        (row,) = self.rows([(4.0, 4.6)])
        found = {"film-01": ([], [row]), "film-02": ([(0, "end", 2.0, 300, False, 0.0)], [{**row, "said": False}])}
        printed = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(edges, "part_dir", lambda name: pathlib.Path(tmp) / name),
            patch.object(edges, "left_outside", lambda name, script: found[name]),
            contextlib.redirect_stdout(printed),
        ):
            for name in ("film-00", *found):
                (pathlib.Path(tmp) / name).mkdir()
                lines = [] if name == "film-00" else [self.LINE]  # kept in the original altogether
                (pathlib.Path(tmp) / name / "script.json").write_text(json.dumps({"lines": lines}), encoding="utf-8")
            edges.print_outside(["film-00", *found])
        said = printed.getvalue()
        self.assertIn("  film-01 SAID?    4.00-   4.60  in no line, +0 dB  not in the draft\n", said)
        self.assertIn("  film-02 L00 end      2.00  the original voice sounds 300 ms on", said)
        self.assertIn("hear those again: scripts/audio.py second film-01 4.00:4.60\n1 places where", said)
        self.assertIn("past a window, 1 where it speaks in no line or caption", said)

    def test_a_part_without_a_script_is_named_before_any_work(self):
        said = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(edges, "part_dir", lambda name: pathlib.Path(tmp) / name),
            patch.object(edges, "print_outside", side_effect=AssertionError("it should stop first")),
            patch.object(sys, "argv", ["edges", "film-01", "film-02", "--outside"]),
            contextlib.redirect_stderr(said),
        ):
            (pathlib.Path(tmp) / "film-01").mkdir()
            (pathlib.Path(tmp) / "film-01" / "script.json").write_text('{"lines": []}', encoding="utf-8")
            self.assertRaises(SystemExit, edges.main)
        self.assertIn("no script for film-02\n", said.getvalue())


if __name__ == "__main__":
    unittest.main()
