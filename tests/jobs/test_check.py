"""qa.py check: one report of a part's pre-render checks, what must be fixed, and the ready mark."""

import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.qa import check
from dubbing import core
from dubbing.casting import references


def row(i, flag="", window=2.0, **extra):
    return {"i": i, "start": i * 3.0, "text": f"Line {i}.", "window": window, "room": window + 0.5, "actor": 1.5,
            "speech": None, "est": 1.0, "flag": flag, **extra}  # fmt: skip


class Part:
    """A part in a temporary work folder, with the analysis tools mocked."""

    def __init__(self, test, lines, job=None, segments=None):
        self.test = test
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.work = self.root / "sample-01"
        self.work.mkdir()
        (self.work / "segments.json").write_text(json.dumps(segments or {"job_id": "job"}), encoding="utf-8")
        self.script = self.work / "script.json"
        self.script.write_text(json.dumps({"lines": lines}), encoding="utf-8")
        (self.root / "voices.json").write_text(json.dumps({"speaker": {"ref_text": "Identity."}}), encoding="utf-8")
        self.job = job
        self.fit_calls = []
        self.edge_calls = []

    def run(self, *args, rows=(), notes=None, reading=(), moves=((), (), ()), heard=(), alone=(), pitch=()):
        def fit_rows(name, predict, short, voice, notes):
            self.fit_calls.append(voice)
            notes.update(notes_by_voice.get(voice, {}))
            return [dict(r) for r in rows]

        notes_by_voice = {"actor": notes or {}}
        output = io.StringIO()
        with (
            patch.object(core, "WORK", self.root),
            patch.object(check, "job_of", return_value=self.job),
            patch.object(check.edges, "analyse", side_effect=lambda n, a: self.edge_calls.append(a) or moves),
            patch.object(check.edges, "left_outside", return_value=(list(heard), list(alone))),
            patch.object(check.tails, "rows", return_value=[]),
            patch.object(check.fit, "pace_warnings", return_value=[]),
            patch.object(check.fit, "pitch_warnings", return_value=list(pitch)),
            patch.object(check.fit, "reading_rows", return_value=list(reading)),
            patch.object(check, "fit_rows", side_effect=fit_rows),
            patch.object(sys, "argv", ["qa.py check", "sample-01", *args]),
            contextlib.redirect_stdout(output),
        ):
            with self.test.assertRaises(SystemExit) as exit_:
                check.main()
        return exit_.exception.code, output.getvalue()

    def ready(self):
        return bool(json.loads(self.script.read_text(encoding="utf-8")).get("ready"))


LINES = [
    {"start": i * 3.0, "end": i * 3.0 + 2, "voice": "speaker", "ja": "Source.", "text": f"Line {i}."} for i in range(3)
]


class MustFixTests(unittest.TestCase):
    def test_overflow_and_risk_on_a_short_window_must_be_fixed(self):
        self.assertTrue(check.fit_must(row(0, "OVER?")))
        self.assertTrue(check.fit_must(row(0, "OVER")))
        self.assertTrue(check.fit_must(row(0, "risk", window=0.8)))
        self.assertFalse(check.fit_must(row(0, "risk", window=1.4)))
        self.assertFalse(check.fit_must(row(0, "SHORT?")))
        self.assertFalse(check.fit_must(row(0, "tight")))


class ReportTests(unittest.TestCase):
    def test_the_original_voice_past_a_window_replaces_the_note_on_that_edge(self):
        part = Part(self, LINES)
        starts = [(1, 3.0, 2.8, "Line 1.", -11.0, False), (2, 6.0, 5.9, "Line 2.", -19.0, False)]
        ends = [(1, 5.0, 5.1, "Line 1.", -18.0, False)]
        code, out = part.run("--ready", moves=(starts, ends, []), heard=[(1, "start", 3.0, 210, False, -1.0)])
        self.assertEqual(code, 0)  # to look at, not to fix
        self.assertTrue(part.ready())
        self.assertIn("LEFT? L01 start    3.00  the original voice sounds 210 ms before, from 2.79", out)
        self.assertNotIn("skip L01", out)
        self.assertIn("skip L02 start", out)
        self.assertIn("note L01 end", out)
        self.assertIn("edges: 0 moved, 2 left alone", out)

    def test_draft_voice_disagreement_is_advisory_only_for_one_known_speaker(self):
        part = Part(self, LINES)
        cast = {"speaker": {}, "other": {}, "register": {"register_of": "speaker"}}
        (part.root / "voices.json").write_text(json.dumps(cast), encoding="utf-8")
        match = {"start": 0.35, "end": 1.8, "voice": "other", "score": 0.62, "alt": "speaker", "alt_score": 0.31}
        phrases = [
            match,
            {**match, "score": 0.39},
            {**match, "alt_score": 0.58},
            {**match, "voice": "speaker"},
            {**match, "voice": "register"},
            {**match, "end": 0.68},
            {**match, "suspect": True},
            {**match, "start": 1, "end": 3.8},
            {"start": 6, "end": 7, "voice": ""},
        ]
        (part.work / "draft.json").write_text(json.dumps({"lines": phrases}), encoding="utf-8")
        code, out = part.run("--all", "--ready")
        self.assertEqual(code, 0)
        self.assertTrue(part.ready())
        self.assertEqual(out.count("CAST?"), 1)
        self.assertIn("CAST? L00 0.35-1.80: directed speaker, draft favored other", out)
        self.assertEqual(part.run()[1].count("CAST?"), 1)  # without --all too
        self.assertEqual(
            list(check.cast_disagreements({"lines": [{**match, "alt": "previous"}]}, {"lines": LINES}, cast)), []
        )

    def test_speech_in_no_line_is_listed_without_blocking_ready(self):
        part = Part(self, LINES)
        alone = [
            {"start": 2.2, "end": 2.6, "db": 1.2, "heard": ["Wait here", "Wait", "Wait here"], "said": True},
            {"start": 5.1, "end": 5.3, "db": -3.0, "heard": ["Mm"], "said": False},
            {"start": 8.2, "end": 8.9, "db": -20.0, "heard": [], "said": False},
        ]
        code, out = part.run("--ready", alone=alone)
        self.assertEqual(code, 0)
        self.assertTrue(part.ready())
        self.assertIn("unscripted: 1 to listen to, 2 short, faint or doubtful\n", out)
        self.assertIn("  SAID?    2.20-   2.60  in no line, +1 dB  Wait here | Wait | Wait here\n", out)
        self.assertIn("  also 5.10 Mm; 8.20 ?\n", out)
        self.assertIn("  hear them again: scripts/audio.py second sample-01 2.20:2.60\n", out)
        self.assertNotIn("unscripted", part.run()[1])

    def test_flags_are_marked_and_unflagged_lines_left_out(self):
        part = Part(self, LINES)
        code, out = part.run(rows=[row(0, "OVER?"), row(1), row(2, "SHORT?")])
        self.assertEqual(code, 2)
        self.assertIn("actor: 1 to fix, 1 to review", out)
        self.assertIn("! L00", out)
        self.assertIn("  L02", out)
        self.assertNotIn("L01", out)
        self.assertIn("next: fix the 1 marked !", out)
        self.assertEqual(part.edge_calls, [True])

    def test_fallback_reasons_print_under_their_line_even_when_it_fits(self):
        part = Part(self, LINES)
        notes = {1: ["line ref skipped: voice nearer someone"]}
        code, out = part.run(rows=[row(0), row(1), row(2)], notes=notes)
        self.assertEqual(code, 0)
        self.assertIn("1 on the character's reference", out)
        self.assertIn("L01", out)
        self.assertIn("      line ref skipped: voice nearer someone", out)
        self.assertIn("qa.py check sample-01 --ready", out)

    def test_every_voice_of_the_job_is_estimated(self):
        part = Part(self, LINES, job={"voices": ["actor", "american"]})
        part.run(rows=[row(0)])
        self.assertEqual(part.fit_calls, ["actor", "american"])

    def test_dry_run_leaves_the_windows(self):
        part = Part(self, LINES)
        part.run("--dry-run", rows=[row(0)])
        self.assertEqual(part.edge_calls, [False])

    def test_structural_problems_stop_the_other_checks(self):
        part = Part(self, [{**LINES[0], "voice": "nobody"}])
        code, out = part.run("--ready", rows=[row(0)])
        self.assertEqual(code, 2)
        self.assertIn("! lines[0].voice must name a key in voices.json", out)
        self.assertEqual(part.edge_calls, [])
        self.assertEqual(part.fit_calls, [])
        self.assertFalse(part.ready())

    def test_original_audio_checks_timed_captions_with_or_without_prep(self):
        for prepped in (True, False):
            with self.subTest(prepped=prepped):
                part = Part(self, [])
                if not prepped:
                    (part.work / "segments.json").unlink()
                script = {"lines": [], "captions": [{"start": 1, "end": 0.5, "text": "Song lyric."}]}
                part.script.write_text(json.dumps(script), encoding="utf-8")
                code, out = part.run("--ready")
                self.assertEqual(code, 2)
                self.assertIn("! captions[0] needs 0 <= start < end", out)
                self.assertFalse(part.ready())

                script["captions"][0]["end"] = 2
                part.script.write_text(json.dumps(script), encoding="utf-8")
                code, out = part.run("--ready")
                self.assertEqual(code, 0)
                self.assertIn("original audio", out)
                self.assertNotIn("it renders", out)
                self.assertFalse(part.ready())
                self.assertEqual(part.edge_calls, [])
                self.assertEqual(part.fit_calls, [])

    def test_spoken_lines_still_need_prep(self):
        part = Part(self, LINES)
        (part.work / "segments.json").unlink()
        code, out = part.run("--ready")
        self.assertEqual(code, 2)
        self.assertIn("not prepped", out)
        self.assertFalse(part.ready())

    def test_subtitles_check_reading_speed_only(self):
        part = Part(self, LINES, segments={"job_id": "job", "subtitles_only": True})
        reading = [{"i": 0, "tag": "L00", "start": 0, "end": 2, "shown": 2, "cps": 30, "flag": "FAST", "text": "x"},
                   {"i": 1, "tag": "L01", "start": 3, "end": 5, "shown": 5, "cps": 10, "flag": "SPLIT?", "text": "y"}]  # fmt: skip
        code, out = part.run(reading=reading)
        self.assertEqual(code, 2)
        self.assertIn("reading: 2 to fix, 0 to review", out)
        self.assertEqual(part.edge_calls, [])
        self.assertEqual(part.fit_calls, [])


class ReadyTests(unittest.TestCase):
    def test_ready_marks_a_part_with_nothing_to_fix(self):
        part = Part(self, LINES)
        code, out = part.run("--ready", rows=[row(0, "SHORT?")])
        self.assertEqual(code, 0)
        self.assertTrue(part.ready())
        self.assertIn("ready:", out)

    def test_changed_rows_are_written_first(self):
        part = Part(self, LINES)
        part.script.unlink()
        rows = part.work / "script.txt"
        rows.write_text("1 2 speaker | Source. | Hello!\n", encoding="utf-8")
        code, output = part.run("--ready")
        self.assertEqual(code, 0)
        self.assertIn("rows: script.json written, 1 lines", output)
        self.assertTrue(part.ready())
        code, output = part.run()
        self.assertNotIn("rows:", output)  # nothing changed since
        self.assertTrue(part.ready())

        rows.write_text("1 2 speaker | Source. | Good morning!\n", encoding="utf-8")
        code, output = part.run("--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("! script.txt has changed since script.json was written", output)
        part.run()
        self.assertIn("Good morning!", part.script.read_text(encoding="utf-8"))
        self.assertFalse(part.ready())

    def test_rows_that_cannot_be_read_stop_the_check(self):
        part = Part(self, LINES)
        part.script.unlink()
        rows = part.work / "script.txt"
        rows.write_text("1 2 speaker | Source. | Hello!\n", encoding="utf-8")
        part.run("--ready")
        was = part.script.read_text(encoding="utf-8")
        rows.write_text("1 2 speaker | Source. | Hello! | sped=1\n3 4 nobody | Source. | Hi!\n", encoding="utf-8")
        code, output = part.run("--ready")
        self.assertEqual(code, 2)
        self.assertIn("rows: 2 to fix\n! row 1: unknown field 'sped'", output)
        self.assertIn("! row 2: no voice 'nobody' in the cast", output)
        self.assertEqual(part.script.read_text(encoding="utf-8"), was)
        self.assertEqual(len(part.fit_calls), 1)  # the first run's

    def test_a_window_past_the_part_s_end_must_be_fixed(self):
        part = Part(self, LINES)
        with patch.object(check, "part_length", return_value=7.5):
            code, printed = part.run("--ready")
        self.assertEqual(code, 2)
        self.assertIn("! L02 ends at 8.00, after the part does (7.50)", printed)
        self.assertNotIn("L01 ends", printed)
        self.assertFalse(part.ready())

    def test_ready_waits_for_the_fixes(self):
        part = Part(self, LINES)
        code, _ = part.run("--ready", rows=[row(0, "OVER?")])
        self.assertEqual(code, 2)
        self.assertFalse(part.ready())


class LineRefNotesTests(unittest.TestCase):
    def test_a_reference_in_another_voice_keeps_a_part_from_ready(self):
        part = Part(self, LINES)
        code, out = part.run("--ready", pitch=[(True, "pitch: speaker_fb's reference is at 212 Hz")])
        self.assertEqual((code, part.ready()), (2, False))
        self.assertIn("! pitch: speaker_fb's", out)
        self.assertIn("fix the 1 marked !", out)
        code, out = part.run("--ready", pitch=[(False, "pitch: speaker_fb's reference is at 185 Hz")])
        self.assertEqual((code, part.ready()), (0, True))
        self.assertIn("  pitch: speaker_fb's", out)

    def test_notes_collect_by_line_instead_of_printing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            part = root / "part"
            (part / "refs").mkdir(parents=True)
            (root / "jobs" / "job").mkdir(parents=True)
            sf.write(root / "jobs" / "job" / "vocals.wav", np.full(8 * 16000, 0.2, dtype="float32"), 16000)
            (root / "voices.json").write_text(json.dumps({"speaker": {"ref_text": "Identity."}}), encoding="utf-8")
            lines = [{"start": 0.0, "end": 2.0, "voice": "speaker", "ja": "One."},
                     {"start": 3.0, "end": 5.0, "voice": "speaker", "ja": "Two."}]  # fmt: skip
            notes, output = {}, io.StringIO()
            with (
                patch.object(core, "WORK", root),
                patch.object(core, "JOBS", root / "jobs"),
                patch.object(core, "langs", return_value=("ja", "en")),
                patch.object(references, "unclean_windows", return_value=[(None, None), ("voice nearer other", None)]),
                contextlib.redirect_stdout(output),
            ):
                refs = references.line_refs(part, "job", lines, ["L0", "L1"], prefix=False, notes=notes)
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(notes, {1: ["line ref skipped: voice nearer other"]})
            self.assertEqual(set(refs), {"L0"})


if __name__ == "__main__":
    unittest.main()
