"""Degenerate Whisper windows must never reach native alignment unguarded."""

import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.core import whisper_setup

whisper_setup()
from dubbing.audio.whisper_safe import BaseWhisperModel, WhisperModel, _cgroup_cpu_limit, whisper_cpu_threads  # noqa: E402


class CpuPoolTests(unittest.TestCase):
    def test_v1_cpu_limit_on_separate_and_combined_controller_mounts(self):
        for controller in ("cpu", "cpu,cpuacct"):
            with self.subTest(controller=controller), tempfile.TemporaryDirectory() as folder:
                root = pathlib.Path(folder)
                cpu = root / controller
                cpu.mkdir()
                (cpu / "cpu.cfs_period_us").write_text("100000\n")
                for quota, expected in (("860000", 8), ("50000", 1), ("-1", None)):
                    (cpu / "cpu.cfs_quota_us").write_text(quota + "\n")
                    self.assertEqual(_cgroup_cpu_limit(root), expected)

    def test_cpu_pool_respects_affinity_quota_and_openmp(self):
        with (
            patch("dubbing.audio.whisper_safe.sys.platform", "linux"),
            patch("dubbing.audio.whisper_safe.os.cpu_count", return_value=64),
            patch("dubbing.audio.whisper_safe.os.sched_getaffinity", return_value=set(range(24)), create=True),
            patch("dubbing.audio.whisper_safe.Path.read_text") as quota,
            patch.dict(os.environ, {"OMP_NUM_THREADS": ""}),
        ):
            for value, expected in (("max 100000", 12), ("1536000 100000", 7), ("50000 100000", 1)):
                quota.return_value = value
                with self.subTest(quota=value):
                    self.assertEqual(whisper_cpu_threads(), expected)
            quota.side_effect = FileNotFoundError
            self.assertEqual(whisper_cpu_threads(), 12)
            os.environ["OMP_NUM_THREADS"] = "2,1"
            self.assertEqual(whisper_cpu_threads(), 2)

    def test_cpu_pool_applies_to_cpu_devices_and_honors_explicit_threads(self):
        with (
            patch.object(BaseWhisperModel, "__init__", return_value=None) as native,
            patch("dubbing.audio.whisper_safe.whisper_on_gpu", return_value=True),
            patch("dubbing.audio.whisper_safe.whisper_cpu_threads", return_value=2),
        ):
            for device, requested, expected in (("cpu", 0, 2), ("cpu", 3, 3), ("auto", 0, 0), ("cuda", 0, 0)):
                with self.subTest(device=device, requested=requested):
                    WhisperModel("unused", device, cpu_threads=requested)
                    self.assertEqual(native.call_args.kwargs["cpu_threads"], expected)


class AlignmentTests(unittest.TestCase):
    def setUp(self):
        # No model download or GPU is needed to exercise the alignment boundary.
        self.model = object.__new__(WhisperModel)
        self.tokenizer = object()
        self.encoder = object()

    def align(self, tokens, frames):
        return self.model.find_alignment(self.tokenizer, tokens, self.encoder, frames)

    def test_short_scalar_windows_never_call_native_alignment(self):
        with patch.object(BaseWhisperModel, "find_alignment") as native:
            for frames in (0, 1):
                with self.subTest(frames=frames):
                    self.assertEqual(self.align([[42]], frames), [[]])
            native.assert_not_called()

    def test_valid_window_preserves_tokens_frames_and_timings(self):
        tokens, result = [[42]], [[{"word": "Example", "start": 0.1, "end": 0.3}]]
        with patch.object(BaseWhisperModel, "find_alignment", return_value=result) as native:
            self.assertIs(self.align(tokens, 2), result)
            native.assert_called_once_with(self.tokenizer, tokens, self.encoder, 2, 7)

    def test_short_batch_preserves_result_count_without_native_call(self):
        with patch.object(BaseWhisperModel, "find_alignment") as native:
            self.assertEqual(self.align([[42], [43]], [0, 1]), [[], []])
            self.assertEqual(self.align([], []), [])
            native.assert_not_called()

    def test_mixed_batch_keeps_valid_rows_and_removes_short_rows_text(self):
        with patch.object(BaseWhisperModel, "find_alignment", return_value=[[], ["valid"]]) as native:
            self.assertEqual(self.align([[42], [43]], [1, 30]), [[], ["valid"]])
            native.assert_called_once_with(self.tokenizer, [[], [43]], self.encoder, [2, 30], 7)

    def test_empty_text_has_no_word_timings(self):
        with patch.object(BaseWhisperModel, "find_alignment") as native:
            self.assertEqual(self.align([[]], 100), [[]])
            native.assert_not_called()

    def test_mismatched_batch_fails_before_native_code(self):
        with patch.object(BaseWhisperModel, "find_alignment") as native:
            with self.assertRaisesRegex(ValueError, "frame counts"):
                self.align([[42], [43]], [100])
            native.assert_not_called()


if __name__ == "__main__":
    unittest.main()
