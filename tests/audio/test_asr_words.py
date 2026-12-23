"""Several stretches are re-listened to in one turn on the GPU."""

import contextlib
import io
import pathlib
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.audio import asr_words


class StretchTests(unittest.TestCase):
    def test_pairs_of_times_and_more_clips(self):
        self.assertEqual(asr_words.stretches("show-01", ["1", "2.5"]), [("show-01", 1.0, 2.5)])
        self.assertEqual(
            asr_words.stretches("show-01", ["1", "2", "5", "7.5", "show-03", "0", "4"]),
            [("show-01", 1.0, 2.0), ("show-01", 5.0, 7.5), ("show-03", 0.0, 4.0)],
        )

    def test_a_time_without_its_pair_or_a_clip_without_times_is_refused(self):
        for tokens in (["1"], ["1", "2", "3"], [], ["show-02"], ["1", "2", "show-02"], ["1", "show-02", "2", "3"]):
            with self.subTest(tokens=tokens), self.assertRaises(SystemExit):
                asr_words.stretches("show-01", tokens)
        with self.assertRaises(SystemExit):
            asr_words.stretches("show-01", ["4", "2"])


class Out(io.StringIO):
    def reconfigure(self, **_):
        pass


class OneTurnTests(unittest.TestCase):
    def test_the_model_loads_once_for_every_stretch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for clip in ("show-01", "show-03"):
                (root / clip).mkdir()
                (root / clip / "segments.json").write_text("{}", encoding="utf-8")
            model = Mock()
            model.transcribe.return_value = (
                [SimpleNamespace(start=0.0, end=0.5, text="x", words=[SimpleNamespace(word="x", start=0.1)])],
                None,
            )
            argv = ["audio.py words", "show-01", "1", "2", "5", "6", "show-03", "0", "1"]
            out = Out()
            with (
                patch.object(sys, "argv", argv),
                patch.object(asr_words, "part_dir", side_effect=lambda clip: root / clip),
                patch.object(asr_words, "langs", return_value=["ja"]),
                patch.object(asr_words, "load_voices", return_value={}),
                patch.object(asr_words, "load_json", return_value={"job_id": "j"}),
                patch.object(asr_words, "decode_audio", return_value=np.zeros(16000 * 10, dtype=np.float32)) as decode,
                patch.object(asr_words, "get_speech_timestamps", return_value=[{"start": 0, "end": 8000}]),
                patch.object(asr_words, "hold_gpu_for_whisper") as hold,
                patch.object(asr_words, "WhisperModel", return_value=model) as load,
                contextlib.redirect_stdout(out),
            ):
                asr_words.main()
            hold.assert_called_once()
            load.assert_called_once()
            self.assertEqual(model.transcribe.call_count, 3)
            self.assertEqual(decode.call_count, 2)  # each clip's vocals are read once
            text = out.getvalue()
            self.assertIn("--- show-01 5.00-6.00\nspeech: 5.00-5.50", text)
            self.assertIn("--- show-03 0.00-1.00", text)
            self.assertIn("  5.00-  5.50  x\n        x[5.10]", text)


if __name__ == "__main__":
    unittest.main()
