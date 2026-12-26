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

    def test_a_shot_change_stands_out_from_the_frames_beside_it(self):
        def times(*scores):
            return split.standing_out(list(enumerate(scores)))

        self.assertEqual(times(0.0, 0.01, 0.24, 0.02, 0.01), [2])  # a soft picture's cut
        self.assertEqual(times(0.0, 0.01, 0.5, 0.45, 0.01), [])  # a flash: on, then off
        self.assertEqual(times(0.2, 0.22, 0.25, 0.21), [])  # a pan
        self.assertEqual(times(0.001, 0.06, 0.001), [])  # grain, or a small movement
        self.assertEqual(times(), [])

    def test_shot_changes_are_read_in_overlapping_slices_in_film_time(self):
        cuts = (9.8, 10.2, 15.0)  # one in the second the two slices of a 20-second film share

        def run(command, **_):
            if command[0] == "ffprobe":
                return subprocess.CompletedProcess(command, 0, "20.0\n")
            start, length = (float(command[command.index(flag) + 1]) for flag in ("-ss", "-t"))
            frames = [i / 5 for i in range(101) if start <= i / 5 < start + length]
            return subprocess.CompletedProcess(command, 0, "".join(
                f"frame:{n}    pts:{n}       pts_time:{t - start:g}\n"
                f"lavfi.scene_score={0.31 if n and any(abs(t - c) < 0.01 for c in cuts) else 0.004:.6f}\n"
                for n, t in enumerate(frames)
            ))  # fmt: skip

        with patch("subprocess.run", side_effect=run), patch("os.cpu_count", return_value=4):
            self.assertEqual(split.shot_changes("film.mp4"), list(cuts))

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

    def test_dry_run_and_failed_encode_never_publish_a_manifest(self):
        out = Path(self.enterContext(tempfile.TemporaryDirectory())) / "split"
        args = ["media.py split", "sample.mp4", "--out", str(out), "--minutes", "0.2"]
        with (
            patch.object(split, "frame_duration", return_value=0.04),
            patch.object(split, "detect_pauses", return_value=(np.ones(20 * split.SR), [])),
            patch.object(split, "shot_changes", return_value=[]),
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
