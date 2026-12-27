"""Visual text can be scanned and previewed without preparing original audio."""

import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.jobs import job_state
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
            engine.assert_called_once_with("en", gpu=False)  # renders keep the GPU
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


class JobSignsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        job = self.root / "work/jobs/sample"
        parts = [{"name": f"sample-0{n}", "file": f"split/sample-0{n}.mp4"} for n in (1, 2, 3)]
        for path, value in (
            (job / "job.json", {"slug": "sample", "langs": ["ja", "en"]}),
            (job / "bulk/split/parts.json", {"parts": parts}),
            (job / "parts/02/signs.json", {"candidates": []}),
        ):
            core.save_json(path, value)
        self.job = job

    def run_signs(self, *argv, scan=None):
        """The parts read, with the video and languages each was read with."""
        with (
            patch.object(signs, "ROOT", self.root),
            patch.object(core, "WORK", self.root / "work"),
            patch.dict(core._job, {"slug": None}),
            patch.dict(job_state.job_tools.ENV),
            patch.object(sys, "argv", ["media.py signs", *argv]),
            patch.object(sys, "stdout", Mock()),
            contextlib.redirect_stderr(io.StringIO()) as self.errors,
            patch.object(signs.captions, "size", return_value=(1280, 720)),
            patch.object(signs, "scan", side_effect=scan) as read,
        ):
            signs.main()
        return [(c.args[0].name, c.args[1].relative_to(self.root).as_posix(), *c.args[2:4]) for c in read.mock_calls]

    def test_a_job_reads_only_its_unread_parts(self):
        want = [("01", "split/sample-01.mp4", "ja", "en"), ("03", "split/sample-03.mp4", "ja", "en")]
        self.assertEqual(self.run_signs("sample"), want)

    def test_a_part_that_fails_does_not_keep_the_others_from_being_read(self):
        read = []

        def scan(work, *_):
            read.append(work.name)
            if work.name == "01":
                raise SystemExit("no such video")

        with self.assertRaises(SystemExit) as stopped:
            self.run_signs("sample", scan=scan)
        self.assertEqual(read, ["01", "03"])
        self.assertEqual(stopped.exception.code, "not read: sample-01")
        self.assertIn("no such video", self.errors.getvalue())

    def test_a_part_without_audio_prep_finds_its_video_in_the_split(self):
        self.assertEqual(self.run_signs("sample-01"), [("01", "split/sample-01.mp4", "ja", "en")])

    def test_an_option_for_one_part_is_refused_for_a_job(self):
        with self.assertRaises(SystemExit) as stopped:
            self.run_signs("sample", "--none", "promos")
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("--none needs one of its parts", self.errors.getvalue())


class LeftTests(unittest.TestCase):
    """--left: a scan's large text that no sign covers."""

    def setUp(self):
        big, small = [0.1, 0.1, 0.5, 0.5], [0.1, 0.1, 0.12, 0.12]
        rows = [
            (0, 5, "駅", [0.1, 0.1, 0.2, 0.3]),
            (0, 5, "出口", big),  # larger, in the same shot
            (5, 9, "切符", big),  # has a sign
            (9, 9.5, "北", big),  # gone in half a second
            (9, 12, "EXIT", big),
            (12, 15, "足元注意", small),
        ]
        self.doc = {
            "video": "sample.mp4",
            "source_lang": "ja",
            "target_lang": "en",
            "cuts": [5.0, 9.0, 12.0],
            "candidates": [
                {"id": n, "start": a, "end": b, "text": text, "box": box, "seen": [a, b]}
                for n, (a, b, text, box) in enumerate(rows, 1)
            ],
        }
        self.signs = [{"start": 6, "end": 8, "text": "ticket"}]

    def ids(self):
        return [c["id"] for c, _ in signs.left(self.doc, self.signs, 1920, 1080)]

    def test_names_the_largest_text_of_each_shot_that_has_no_sign(self):
        self.assertEqual(self.ids(), [2])
        self.signs = []
        self.assertEqual(self.ids(), [2, 3])

    def test_latin_letters_count_in_a_language_written_with_them(self):
        self.doc["source_lang"] = "es"
        self.assertEqual(self.ids(), [2, 5])

    def test_a_job_lists_its_parts_and_tiles_the_frames(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(core, "WORK", Path(tmp)),
            patch.object(signs.captions, "size", return_value=(1920, 1080)),
            patch.object(signs.subprocess, "run", return_value=Mock(stdout=bytes(480 * 270 * 3))) as ffmpeg,
            patch.dict(sys.modules, {"cv2": Mock()}),  # not installed here
            patch.object(signs, "tile", return_value=["left-1.jpg"]) as tile,
            contextlib.redirect_stdout(io.StringIO()) as log,
        ):
            works = [core.part_dir(f"sample-0{n}") for n in (1, 2)]
            core.save_json(works[0] / "signs.json", self.doc)
            core.save_json(works[0] / "script.json", {"lines": [], "signs": self.signs})
            signs.show_left(works, Path(tmp) / "sheets")
        self.assertEqual([label for label, _ in tile.call_args.args[0]], ["sample-01 #02 0.0"])
        self.assertIn("2.500", ffmpeg.call_args.args[0])  # the middle of what was seen
        self.assertIn("sample-01 #02    0.00-   5.00", log.getvalue())
        self.assertIn("sample-02: its picture hasn't been read yet", log.getvalue())
        self.assertIn("1 shots with large text and no sign", log.getvalue())


class ReadFramesTests(unittest.TestCase):
    def test_frames_come_back_in_order_and_a_still_picture_is_read_once(self):
        pictures = [np.full((60, 60, 3), value, np.uint8) for value in (0, 0, 90, 90, 200, 0)]

        def read(ocr, img):
            value = int(img[0, 0, 0])
            time.sleep(0.02 if value == 0 else 0)  # the first one finishes last
            return [value]

        with patch.object(signs.sign_tracking, "read_text", side_effect=read):
            got = list(signs.read_frames(None, ((t, img) for t, img in enumerate(pictures)), 3))
        self.assertEqual([(t, pieces) for t, _, pieces in got],
                         [(0, [0]), (1, None), (2, [90]), (3, None), (4, [200]), (5, [0])])  # fmt: skip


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
