"""A reference can change while its transcription waits for the GPU."""

import contextlib
import io
import pathlib
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.casting import voices


class VoiceCheckTests(unittest.TestCase):
    def test_check_uses_the_reference_it_actually_transcribes(self):
        first = {"from": "sample-01", "clips": [[1, 2]], "ref_text": "first"}
        queued = {"from": "sample-02", "clips": [[2, 4]], "ref_text": "queued"}
        current = {"from": "sample-03", "clips": [[6, 9]], "ref_text": "current"}
        cast = {"guest": first}
        old_audio = bytes(voices.SR * 2)
        new_audio = bytes(voices.SR * 3)

        def decode(_path, sampling_rate):
            self.assertEqual(sampling_rate, voices.SR)
            if cast["guest"] is queued:
                cast["guest"] = current
                return old_audio
            return new_audio

        text = io.StringIO()
        model = Mock()
        model.transcribe.return_value = ([], None)
        with (
            patch.object(voices, "whisper_setup"),
            patch.object(voices, "load_voices", side_effect=lambda: cast.copy()),
            patch.object(voices, "voice_wav", return_value="guest.wav"),
            patch.object(voices, "langs", return_value=("ja", "en")),
            patch("dubbing.audio.whisper_safe.hold_gpu_for_whisper", side_effect=lambda: cast.update(guest=queued)),
            patch("dubbing.audio.whisper_safe.WhisperModel", return_value=model),
            patch("faster_whisper.audio.decode_audio", side_effect=decode),
            contextlib.redirect_stdout(text),
        ):
            voices.check(["guest"])

        self.assertIn("ref_text: current", text.getvalue())
        self.assertIn("sample-03 6.00-9.00 (3.0 s)", text.getvalue())
        self.assertEqual(model.transcribe.call_args.args[0], new_audio)
