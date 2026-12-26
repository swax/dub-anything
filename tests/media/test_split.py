"""Cut planning, encoder selection and publication of the split manifest."""

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.media import split
from dubbing import core
from dubbing.media.split_points import plan_cuts
from dubbing.media.video_encoding import video_args


class CutPlanTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.audio = np.ones(20000)

    def test_protected_section_and_end_of_film_are_not_split(self):
        cuts = plan_cuts(self.audio, 1000, [], 0.04, 3, ["5-14", "17-19.98"])
        self.assertEqual(cuts, [0, 3, 5, 14, 17, 20])

    def test_bad_ranges_and_step_are_rejected(self):
        for spec in ("3", "4-1", "1-nan", "0-1-2", "21-22", "0-0.001"):
            with self.subTest(spec=spec), self.assertRaisesRegex(ValueError, "--whole"):
                plan_cuts(self.audio, 1000, [], 0.04, 3, [spec])
        with self.assertRaisesRegex(ValueError, "overlap"):
            plan_cuts(self.audio, 1000, [], 0.04, 3, ["0-10", "8-14"])
        for step in (0.01, float("nan"), float("inf")):
            with self.subTest(step=step), self.assertRaisesRegex(ValueError, "--minutes"):
                plan_cuts(self.audio, 1000, [], 0.04, step)

    def test_pause_cannot_move_a_cut_back_inside_a_protected_section(self):
        with patch("dubbing.media.split_points.choose_pause", return_value=(2, 14, 4, None)):
            cuts = plan_cuts(self.audio, 1000, [(2, 14)], 0.04, 3, ["0-5"])
        self.assertEqual(cuts, [0, 5, 8, 11, 14, 17, 20])

    def test_hardware_fallback_and_stage_specific_quality(self):
        with patch("subprocess.run") as run:
            self.assertEqual(video_args("h264_nvenc"), ["-c:v", "h264_nvenc", "-cq", "19"])
            self.assertEqual(video_args("h264_nvenc", split=True)[2:], ["-preset", "p5", "-cq", "20"])
            run.assert_not_called()
            run.return_value.returncode = 1
            self.assertEqual(video_args("auto"), ["-c:v", "libx264", "-crf", "18"])
            with patch("sys.platform", "darwin"):
                run.return_value.returncode = 0
                self.assertEqual(video_args("auto", split=True), ["-c:v", "h264_videotoolbox", "-q:v", "65"])

    def test_reviewed_cuts_that_cover_the_video_are_not_searched_for_again(self):
        def planned(*whole):
            args = ["media.py split", "sample.mp4", "--dry-run"] + [a for w in whole for a in ("--whole", w)]
            with (
                patch.object(split, "frame_duration", return_value=0.04),
                patch.object(split, "heard", return_value=np.ones(20 * split.SR)),
                patch.object(split, "detect_pauses", return_value=[]) as pauses,
                patch.object(split.shots, "changes", return_value=[]) as changes,
                patch.object(sys, "argv", args),
                contextlib.redirect_stdout(io.StringIO()) as said,
            ):
                split.main()
            self.assertEqual(pauses.called, changes.called)
            return changes.called, said.getvalue().splitlines()[-1]

        self.assertEqual(planned("0-8", "8-19.98"), (False, "2 parts planned, nothing written (--dry-run)"))
        self.assertTrue(planned("0-8", "9-20")[0])  # a second is left to plan
        self.assertTrue(planned("0-8")[0])
        self.assertTrue(planned()[0])

    def test_dry_run_and_failed_encode_never_publish_a_manifest(self):
        out = Path(self.enterContext(tempfile.TemporaryDirectory())) / "split"
        args = ["media.py split", "sample.mp4", "--out", str(out), "--minutes", "0.2"]
        with (
            patch.object(split, "frame_duration", return_value=0.04),
            patch.object(split, "heard", return_value=np.ones(20 * split.SR)),
            patch.object(split, "detect_pauses", return_value=[]),
            patch.object(split.shots, "changes", return_value=[]),
            patch("subprocess.run") as run,
        ):
            with patch.object(sys, "argv", args + ["--dry-run"]):
                split.main()
            run.assert_not_called()
            self.assertFalse(out.exists())
            with patch.object(sys, "argv", args + ["--encoder", "libx264"]):
                run.side_effect = [None, subprocess.CalledProcessError(1, "ffmpeg")]
                with self.assertRaises(subprocess.CalledProcessError):
                    split.main()
                self.assertFalse((out / "parts.json").exists())
                # The part that did encode is offered to the runner meanwhile.
                partial = core.load_json(out / core.PARTIAL_SPLIT)["parts"]
                self.assertEqual([p["name"] for p in partial], ["sample-01"])
                run.side_effect = None
                split.main()
            self.assertFalse((out / core.PARTIAL_SPLIT).exists())
            parts = core.load_json(out / "parts.json")["parts"]
            self.assertEqual(
                [(p["name"], p["start"], p["end"]) for p in parts], [("sample-01", 0, 12), ("sample-02", 12, 20)]
            )
