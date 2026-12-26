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
        self.assertRegex(text, r"note L00 start +1\.00 +the voice starts 6[789]0 ms later, at 1\.6[789]  What was it")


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


if __name__ == "__main__":
    unittest.main()
