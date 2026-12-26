"""audio.py second: when the other two recognisers outvote Whisper, and what is kept of them."""

import contextlib
import importlib
import io
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing import core

# The recognisers run in an environment of their own, and nothing here loads one: stand-ins
# for the two packages while the module is read.
ABSENT = {
    "sherpa_onnx": types.ModuleType("sherpa_onnx"),
    "huggingface_hub": types.SimpleNamespace(snapshot_download=None),
}
installed = {name: sys.modules.get(name) for name in ABSENT}
sys.modules.update(ABSENT)
second = importlib.import_module("dubbing.audio.second")
for name, module in installed.items():
    if module is None:
        del sys.modules[name]
    else:
        sys.modules[name] = module


class SecondOpinionTests(unittest.TestCase):
    def setUp(self):
        self.work = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.vocals = self.work / "vocals.wav"
        sf.write(self.vocals, np.zeros(16000 * 6, dtype=np.float32), 16000)
        lines = [
            {"start": 0.5, "end": 1.5, "en": "We leave at nine tonight"},
            {"start": 2.0, "end": 3.0, "en": "The cat sat on the mat"},
            {"start": 4.0, "end": 5.0, "en": "Not in this language", "lang": "ja"},
        ]
        (self.work / "draft.json").write_text(json.dumps({"lines": lines}), encoding="utf-8")

    def check(self, spans=(), script=False):
        heard = iter(
            ["We need a bigger boat", "We need a bigger boat", "The cat sat on the mat", "The cat sat on a mat"]
        )
        with (
            patch.object(second, "part_dir", return_value=self.work),
            patch.object(second, "vocals_wav", return_value=self.vocals),
            patch.object(second, "decode", side_effect=lambda rec, audio: next(heard)),
            contextlib.redirect_stdout(io.StringIO()) as printed,
        ):
            second.check("sample-01", list(spans), {"one": None, "two": None}, "en", script, False)
        return printed.getvalue()

    def test_flags_where_both_disagree_and_keeps_every_hearing(self):
        said = self.check()
        self.assertIn("FLAG L00", said)
        self.assertNotIn("L01", said)
        self.assertIn("1 of 3 lines", said)
        kept = core.load_json(self.work / "second.json")["lines"]
        self.assertEqual([(k["start"], k["flag"]) for k in kept], [(0.5, True), (2.0, False)])
        self.assertEqual(kept[1]["heard"]["one"], ["The cat sat on the mat", 0.0])
        self.assertGreater(kept[1]["heard"]["two"][1], 0)

    def test_a_look_at_a_stretch_leaves_the_kept_hearings_alone(self):
        self.check(spans=["0.5:1.5"])
        self.assertFalse((self.work / "second.json").exists())

    def test_each_clip_is_heard_at_the_stretches_after_it(self):
        def run(*targets):
            with (
                patch.object(second, "source_lang", return_value="ja"),
                patch.object(second, "recognisers", return_value={"one": None, "two": None}) as loaded,
                patch.object(second, "check") as check,
                patch.object(sys, "argv", ["audio.py second", *targets]),
                contextlib.redirect_stdout(io.StringIO()) as printed,
                contextlib.redirect_stderr(io.StringIO()),
            ):
                second.main()
            self.assertEqual(loaded.call_count, 1)  # the models, once for all the clips
            return [call.args[:2] for call in check.call_args_list], printed.getvalue()

        calls, printed = run("film-01", "1:2", "3.5:4", "film-02", "0.5:1")
        self.assertEqual(calls, [("film-01", ["1:2", "3.5:4"]), ("film-02", ["0.5:1"])])
        self.assertEqual(printed, "== film-01\n== film-02\n")
        self.assertEqual(run("film-01", "film-02")[0], [("film-01", []), ("film-02", [])])
        self.assertEqual(run("film-01", "1:2"), ([("film-01", ["1:2"])], ""))
        with self.assertRaises(SystemExit):
            run("1:2", "film-01")


if __name__ == "__main__":
    unittest.main()
