"""Shot changes in the picture, and media.py frames --shots, on a small video made here."""

import contextlib
import io
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.media import frames, shots
from dubbing.subtitles import captions


class DetectorTests(unittest.TestCase):
    def test_a_shot_change_stands_out_from_the_frames_beside_it(self):
        def times(*scores):
            return shots.standing_out(list(enumerate(scores)))

        self.assertEqual(times(0.0, 0.01, 0.24, 0.02, 0.01), [2])  # a soft picture's cut
        self.assertEqual(times(0.0, 0.01, 0.5, 0.45, 0.01), [])  # a flash: on, then off
        self.assertEqual(times(0.2, 0.22, 0.25, 0.21), [])  # a pan
        self.assertEqual(times(0.001, 0.06, 0.001), [])  # grain, or a small movement
        self.assertEqual(times(), [])

    def test_the_jerks_of_a_converted_frame_rate_are_not_cuts(self):
        def times(fps, scores):
            return [round(t * fps) for t in shots.standing_out([(n / fps, score) for n, score in enumerate(scores)])]

        pan = [0.13, 0.01, 0.005, 0.02, 0.01] * 4  # 24 frames a second made into 30: it jumps every fifth
        self.assertEqual(times(30, pan), [])
        self.assertEqual(times(30, [0.0] * 5 + [0.45] + [0.0] * 4 + pan), [5])  # a cut to such a pan
        self.assertEqual(times(60, [0.12, 0, 0, 0.14, 0] * 6), [])  # each frame shown two or three times
        self.assertEqual(times(30, [0.0] * 9 + [0.3] + [0.0] * 9 + [0.12] + [0.0] * 9), [9, 19])

    def test_slices_overlap_and_a_shared_cut_counts_once(self):
        cuts = (3.0, 9.8, 10.2, 15.0)  # two in the second the slices of a 20-second film share

        def run(command, **_):
            if command[0] == "ffprobe":
                return subprocess.CompletedProcess(command, 0, "20.0\n")
            start, length = (float(command[command.index(flag) + 1]) for flag in ("-ss", "-t"))
            times = [i / 5 for i in range(101) if start <= i / 5 < start + length]
            return subprocess.CompletedProcess(command, 0, "".join(
                f"frame:{n}    pts:{n}       pts_time:{t - start:g}\n"
                f"lavfi.scene_score={0.31 if n and any(abs(t - c) < 0.01 for c in cuts) else 0.004:.6f}\n"
                for n, t in enumerate(times)
            ))  # fmt: skip

        with patch("subprocess.run", side_effect=run), patch("os.cpu_count", return_value=4):
            self.assertEqual(shots.changes("film.mp4"), list(cuts))
            self.assertEqual(shots.changes("film.mp4", 9.0, 14.0), [9.8, 10.2])

    def test_a_slice_that_cannot_be_read_is_not_a_stretch_without_cuts(self):
        failed = subprocess.CompletedProcess([], 1, "", "can't start new thread\n")
        with patch("subprocess.run", return_value=failed):
            with self.assertRaisesRegex(RuntimeError, "couldn't read film.mp4 from 0.0 s: can't start new thread"):
                shots.changes("film.mp4", 0.0, 5.0)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class VideoTests(unittest.TestCase):
    """Three seconds in three shots, a softer change first."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = pathlib.Path(folder.name)
        cls.video = cls.folder / "film.mp4"
        looks = ("0x505050", "0xa0a0a0", "0x0000ff")
        inputs = [a for c in looks for a in ("-f", "lavfi", "-i", f"color={c}:s=160x120:r=25:d=1")]
        subprocess.run(["ffmpeg", "-v", "error", *inputs, "-filter_complex", "concat=n=3",
                        "-pix_fmt", "yuv420p", str(cls.video)], check=True)  # fmt: skip

    def test_frames_for_signs_come_scaled_down_to_a_height(self):
        for options, shape in (
            ({}, (120, 160, 3)),
            ({"rows": 60}, (60, 80, 3)),
            ({"rows": 240}, (120, 160, 3)),  # never up
            ({"top": 40, "rows": 40}, (40, 80, 3)),
        ):
            got = list(captions.frames(self.video, 2, 0, None, 160, 120, **options))
            self.assertEqual({img.shape for _, img in got}, {shape}, options)
            self.assertEqual([t for t, _ in got], [n / 2 for n in range(6)])

    def test_cuts_are_the_first_frames_of_the_shots(self):
        self.assertEqual(shots.changes(self.video), [1.0, 2.0])
        self.assertAlmostEqual(shots.length(self.video), 3.0, places=1)
        self.assertEqual(shots.length(self.folder / "absent.mp4"), 0.0)

    def run_frames(self, *args):
        with patch.object(sys, "argv", ["media.py frames", *map(str, args)]):
            with contextlib.redirect_stdout(io.StringIO()) as printed:
                frames.main()
        return [pathlib.Path(line) for line in printed.getvalue().splitlines()]

    def size(self, image):
        probe = ["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(image)]
        return subprocess.run(probe, capture_output=True, text=True).stdout.strip()

    def test_a_frame_of_every_shot_on_one_sheet_or_several(self):
        self.assertEqual(self.run_frames(self.folder / "all.jpg", self.video, "--shots"), [self.folder / "all.jpg"])
        self.assertEqual(self.size(self.folder / "all.jpg"), "1540,166")  # one row of 7, four of them blank
        sheets = self.run_frames(self.folder / "one.jpg", self.video, "--shots", "--cols", 1, "--width", 80)
        self.assertEqual(sheets, [self.folder / "one.jpg"])
        self.assertEqual(self.size(sheets[0]), "80,180")
        with patch.object(shots, "changes", return_value=[k / 10 for k in range(1, 9)]):
            sheets = self.run_frames(self.folder / "many.jpg", self.video, "--shots", "--cols", 1, "--width", 80)
        self.assertEqual([s.name for s in sheets], ["many-1.jpg", "many-2.jpg"])

    def test_given_times_keep_working_and_neither_or_both_is_refused(self):
        sheet = self.run_frames(self.folder / "some.jpg", self.video, "0.5:Anna", "2.5", "--width", 100)
        self.assertEqual(self.size(sheet[0]), "500,76")
        self.run_frames(self.folder / "part.jpg", self.video, "0.5", "--crop", "0.25,0,0.75,0.5", "--cols", 1)
        self.assertEqual(self.size(self.folder / "part.jpg"), "400,300")
        for args in ([], ["0.5", "--shots"], ["0.5", "--crop", "0.5,0,0.2,1"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_frames(self.folder / "no.jpg", self.video, *args)


if __name__ == "__main__":
    unittest.main()
