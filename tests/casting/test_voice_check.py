"""A reference can change while its transcription waits for the GPU."""

import contextlib
import io
import json
import pathlib
import sys
import tempfile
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

    def test_help_after_a_command_starts_nothing(self):
        text = io.StringIO()
        with (
            patch.object(sys, "argv", ["cast.py voices", "check", "--help"]),
            patch.object(voices, "check") as check,
            patch.object(voices, "adopt_job") as adopt,
            contextlib.redirect_stdout(text),
        ):
            voices.main()

        check.assert_not_called()
        adopt.assert_not_called()
        self.assertIn("cast.py voices check <key>", text.getvalue())


class BuildTests(unittest.TestCase):
    """cast.py voices build: a cast from a text file."""

    ROWS = """
# the neighbours
anna | sample-01 1.0-4.0 6-8; sample-02 2-3.5 | 一つ。二つ。三つ。
anna_fb | sample-01 6-8 | 二つ。 | fallback-of=anna
ben | sample-02 5-7 | 切れた。
cleo | sample-02 5-7 | 切れてない。 | sure
"""
    SPEECH = {"sample-01": [(1.0, 3.9), (6.0, 7.9)], "sample-02": [(2.0, 3.4), (4.0, 6.5)]}

    def build(self, rows, cast, replace=False):
        def update(change):
            return change(cast)

        with (
            patch.object(voices, "speech", side_effect=self.SPEECH.get),
            patch.object(voices, "load_voices", side_effect=lambda: dict(cast)),
            patch.object(voices, "update_voices", side_effect=update),
            patch.object(voices, "voice_wav", return_value="x.wav"),
            patch.object(voices, "script_files", return_value=[]),
            contextlib.redirect_stdout(io.StringIO()) as printed,
        ):
            done = voices.build(voices.listed(rows), replace)
        return done, printed.getvalue()

    def test_builds_the_listed_voices_and_leaves_out_a_cut_one(self):
        cast = {}
        done, said = self.build(self.ROWS, cast)
        self.assertFalse(done)
        self.assertEqual(sorted(cast), ["anna", "anna_fb", "cleo"])
        self.assertEqual(cast["anna"]["from"], "sample-01")
        self.assertEqual(cast["anna"]["clips"], [[1.0, 4.0], [6.0, 8.0], ["sample-02", 2.0, 3.5]])
        self.assertEqual((cast["anna_fb"]["register_of"], cast["anna_fb"]["register"]), ("anna", "conversation"))
        self.assertIn("sample-02 5.00-7.00 cuts into speech: 4.00-6.50", said)

    def test_built_again_it_only_adds_what_is_new(self):
        cast = {}
        self.build(self.ROWS, cast)
        done, said = self.build(self.ROWS.replace("ben | sample-02 5-7", "ben | sample-02 3.7-7"), cast)
        self.assertTrue(done)
        self.assertEqual(said.count("s of clips"), 1)  # ben alone
        changed = self.ROWS.replace("6-8 | 二つ", "6-7.95 | 二つ")
        self.assertIn("anna_fb exists already", self.build(changed, cast)[1])
        self.assertEqual(cast["anna_fb"]["clips"], [[6.0, 8.0]])
        self.build(changed, cast, replace=True)
        self.assertEqual(cast["anna_fb"]["clips"], [[6.0, 7.95]])

    def test_drops_only_what_nothing_refers_to(self):
        cast = {
            "anna": {"clips": []},
            "anna_fb": {"clips": [], "register_of": "anna"},
            "anna_trial": {"clips": [], "register_of": "anna"},
            "ben": {"clips": []},
        }
        script = {"lines": [{"voice": "ben"}], "render": {"fallback_voices": {"anna": "anna_fb"}}}
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp)
            (folder / "script.json").write_text(json.dumps(script), encoding="utf-8")
            for key in cast:
                (folder / f"{key}.wav").touch()
            with (
                patch.object(voices, "load_voices", side_effect=lambda: dict(cast)),
                patch.object(voices, "update_voices", side_effect=lambda change: change(cast)),
                patch.object(voices, "voice_path", side_effect=lambda key: folder / f"{key}.wav"),
                patch.object(voices, "script_files", return_value=[("sample-01", folder / "script.json")]),
                contextlib.redirect_stdout(io.StringIO()) as printed,
            ):
                self.assertTrue(voices.drop(["anna_trial"]))
                self.assertFalse(voices.drop(["anna", "anna_fb", "ben"]))
            self.assertEqual(sorted(cast), ["anna", "anna_fb", "ben"])
            self.assertEqual(sorted(p.stem for p in folder.glob("*.wav")), ["anna", "anna_fb", "ben"])
        self.assertIn("anna: kept, used by anna_fb", printed.getvalue())
        self.assertIn("ben: kept, used by sample-01", printed.getvalue())

    def test_every_unreadable_row_is_named(self):
        with self.assertRaises(SystemExit) as stop:
            voices.listed("anna | sample-01 4-1 | text\nben | sample-01 1-2\ncleo | sample-01 1-2 | text | odd\n")
        self.assertEqual([m.split(":")[0] for m in str(stop.exception).splitlines()], ["row 1", "row 2", "row 3"])
