"""Visual text can be scanned and previewed without preparing original audio."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.subtitles import signs
from dubbing import core


class OriginalAudioSignsTests(unittest.TestCase):
    def test_standalone_scan_keeps_explicit_languages_for_later_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work/sample-01"
            with (
                patch.object(signs, "ROOT", root),
                patch.object(core, "WORK", root / "work"),
                patch.object(
                    sys,
                    "argv",
                    ["media.py signs", work.name, "--video", "opening.mp4", "--source", "en", "--target", "es"],
                ),
                patch.object(sys, "stdout", Mock()),
                contextlib.redirect_stderr(io.StringIO()),
                patch.object(signs.captions, "size", return_value=(1280, 720)),
                patch.object(signs.shots, "changes", return_value=[]),
                patch.object(signs.captions, "frames", return_value=[]),
                patch.object(signs.captions, "engine", return_value=(object(), False)) as engine,
                patch.object(signs.subprocess, "run", return_value=SimpleNamespace(stdout="10.0")),
                patch.dict(sys.modules, {"cv2": Mock()}),
            ):
                signs.main()
            engine.assert_called_once_with("en")
            doc = json.loads((work / "signs.json").read_text(encoding="utf-8"))
            self.assertEqual(doc["video"], str(root / "opening.mp4"))
            self.assertEqual(signs.pair(work), ("en", "es"))
            self.assertFalse((work / "segments.json").exists())
            with (
                patch.object(signs, "ROOT", root),
                patch.object(core, "WORK", root / "work"),
                patch.object(sys, "argv", ["media.py signs", work.name, "--preview"]),
                patch.object(sys, "stdout", Mock()),
                patch.object(signs.captions, "size", return_value=(1280, 720)),
                patch.object(signs, "preview") as preview,
            ):
                signs.main()
            preview.assert_called_once_with(work, root / "opening.mp4", 1280, 720, set(), target="es")

    def test_unprepared_scan_requires_explicit_languages(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(signs, "ROOT", Path(tmp)),
                patch.object(core, "WORK", Path(tmp) / "work"),
                patch.object(sys, "argv", ["media.py signs", "sample-01", "--video", "opening.mp4"]),
                patch.object(sys, "stdout", Mock()),
                contextlib.redirect_stderr(io.StringIO()),
                patch.object(signs.captions, "engine") as engine,
            ):
                with self.assertRaises(SystemExit) as stopped:
                    signs.main()
                self.assertEqual(stopped.exception.code, 2)
                engine.assert_not_called()

    def test_prepared_metadata_takes_precedence_over_an_older_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "segments.json").write_text('{"source_lang":"ko","target_lang":"en"}', encoding="utf-8")
            (work / "signs.json").write_text('{"source_lang":"en","target_lang":"es"}', encoding="utf-8")
            self.assertEqual(signs.pair(work), ("ko", "en"))


if __name__ == "__main__":
    unittest.main()


class ReviewedWithoutSignsTests(unittest.TestCase):
    def run_none(self, root, *extra):
        argv = ["media.py signs", "sample-11", "--video", "promos.mp4", "--source", "ja", "--target", "en", *extra]
        with (
            patch.object(signs, "ROOT", root),
            patch.object(core, "WORK", root / "work"),
            patch.object(sys, "argv", argv),
            patch.object(sys, "stdout", Mock()),
            contextlib.redirect_stderr(io.StringIO()),
            patch.object(signs.captions, "size", side_effect=AssertionError("the picture was read")),
            patch.object(signs.captions, "engine", side_effect=AssertionError("the reader was loaded")),
        ):
            signs.main()

    def test_none_records_a_reviewed_part_without_reading_its_picture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.run_none(root, "--none", "promos for other shows")
            work = root / "work/sample-11"
            doc = json.loads((work / "signs.json").read_text(encoding="utf-8"))
            self.assertEqual((doc["candidates"], doc["cuts"]), ([], []))
            self.assertEqual(doc["skipped"], "promos for other shows")
            self.assertEqual(doc["video"], str(root / "promos.mp4"))
            self.assertEqual(signs.pair(work), ("ja", "en"))  # assembly still finds the languages

    def test_none_needs_its_reason(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(SystemExit):
            self.run_none(Path(tmp), "--none", "  ")


class SetSignsTests(unittest.TestCase):
    SIGN = {"start": 1.0, "end": 4.0, "text": "Closed today", "box": [0.2, 0.1, 0.6, 0.3]}

    def part(self, root, script=None):
        work = root / "work/sample-03"
        work.mkdir(parents=True)
        if script is not None:
            (work / "script.json").write_text(json.dumps(script), encoding="utf-8")
        return work

    def script_of(self, work):
        return json.loads((work / "script.json").read_text(encoding="utf-8"))

    def test_only_the_signs_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            lines = [{"start": 0, "end": 1, "voice": "speaker_a", "ja": "はい", "text": "Yes."}]
            work = self.part(Path(tmp), {"note": "kept", "lines": lines, "signs": [self.SIGN, self.SIGN]})
            layout = [{"start": 1, "end": 4, "top": 0.2}]
            counts = signs.set_signs(work, {"signs": [self.SIGN], "subtitle_layout": layout, "lines": []})
            self.assertEqual(counts, {"signs": (2, 1), "subtitle_layout": (0, 1)})
            self.assertEqual(
                self.script_of(work), {"note": "kept", "lines": lines, "signs": [self.SIGN], "subtitle_layout": layout}
            )
            signs.set_signs(work, [])  # a bare list is the signs; an empty one takes them out
            self.assertEqual(self.script_of(work), {"note": "kept", "lines": lines, "subtitle_layout": layout})

    def test_a_sign_that_cannot_be_drawn_changes_nothing(self):
        for bad, error in (
            ({**self.SIGN, "box": [200, 100, 600, 300]}, "signs[1].box must be"),
            ({k: v for k, v in self.SIGN.items() if k != "box"}, "signs[1].box must be"),
            ({**self.SIGN, "box_end": [0.6, 0.1, 0.2, 0.3]}, "signs[1].box_end must be"),
            ({**self.SIGN, "place": "beside"}, "signs[1].place must be one of"),
            ({**self.SIGN, "text": " "}, "signs[1].text must be nonblank"),
            ({**self.SIGN, "end": 1.0}, "signs[1] needs 0 <= start < end"),
            ({**self.SIGN, "seen": [3.0, 2.0]}, "signs[1].seen must be"),
            ({**self.SIGN, "width": 0}, "signs[1].width must be"),
        ):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as tmp:
                work = self.part(Path(tmp), {"lines": []})
                with self.assertRaises(ValueError) as refused:
                    signs.set_signs(work, [self.SIGN, bad])
                self.assertIn(error, str(refused.exception))
                self.assertEqual(self.script_of(work), {"lines": []})
        moving = {**self.SIGN, "box_end": [0.3, 0.1, 0.7, 0.3], "seen": [1.5, 3.0], "place": "below", "size": 0.8}
        self.assertEqual(signs.ass.sign_problems([self.SIGN, moving]), [])

    def test_a_part_without_a_script_is_refused_from_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = self.part(root)
            new = root / "new.json"
            new.write_text(json.dumps([self.SIGN]), encoding="utf-8")
            with (
                patch.object(core, "WORK", root / "work"),
                patch.object(sys, "argv", ["media.py signs", work.name, "--set", str(new)]),
                patch.object(sys, "stdout", Mock()),
                patch.object(signs.captions, "size", side_effect=AssertionError("the picture was read")),
                self.assertRaises(SystemExit) as stopped,
            ):
                signs.main()
            self.assertIn("write the part's script first", str(stopped.exception))
            self.assertFalse((work / "script.json").exists())
