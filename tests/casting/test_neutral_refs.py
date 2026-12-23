"""Reference selection avoids expressive outliers and preserves source routing."""

import contextlib
import io
import json
import pathlib
import runpy
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.casting import neutral_refs
from dubbing import audio as audio_package
from dubbing import core
from dubbing.casting import references, voicecast
from dubbing.jobs import directed_script
from dubbing.rendering import lengths


class NeutralRankingTests(unittest.TestCase):
    def test_director_rejected_source_cannot_enter_the_automatic_shortlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            work = root / "sample"
            work.mkdir()
            (root / "voices.json").write_text(json.dumps({"a": {}}), encoding="utf-8")
            (work / "segments.json").write_text('{"job_id":"sample"}', encoding="utf-8")
            lines = [
                {"voice": "a", "start": 0, "end": 3.5, "ja": "Rejected.", "text": "Rejected.", "line_ref": False},
                {"voice": "a", "start": 4, "end": 7.5, "ja": "Accepted.", "text": "Accepted."},
            ]
            (work / "script.json").write_text(json.dumps({"lines": lines}), encoding="utf-8")
            draft = types.SimpleNamespace(SR=16000, decode_audio=lambda *args, **kwargs: np.zeros(8 * 16000))
            with (
                patch.object(core, "WORK", root),
                patch.object(voicecast, "voice_sig", return_value="sig"),
                patch.object(references, "unclean_windows", return_value=[(None, None), (None, None)]),
                patch.object(neutral_refs, "measure", return_value={"pitch": 1, "effort": 1, "level": 1}),
                patch.object(audio_package, "draft", draft, create=True),
            ):
                pool, candidates = neutral_refs.collect("a", ["sample"])
            self.assertEqual(len(pool), 1)
            self.assertEqual([c["text"] for c in candidates], ["Accepted."])

    def test_a_jobs_parts_read_that_jobs_cast_without_dub_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            job = root / "jobs" / "demo"
            work = job / "parts" / "01"
            work.mkdir(parents=True)
            (job / "job.json").write_text('{"slug": "demo"}', encoding="utf-8")
            (job / "voices.json").write_text(json.dumps({"a": {}}), encoding="utf-8")
            (root / "voices.json").write_text("{}", encoding="utf-8")
            (work / "segments.json").write_text('{"job_id":"demo-01"}', encoding="utf-8")
            lines = [{"voice": "a", "start": 0, "end": 3.5, "ja": "Accepted.", "text": "Accepted."}]
            (work / "script.json").write_text(json.dumps({"lines": lines}), encoding="utf-8")
            draft = types.SimpleNamespace(SR=16000, decode_audio=lambda *args, **kwargs: np.zeros(8 * 16000))
            with (
                patch.object(core, "WORK", root),
                patch.dict(core._job, {"slug": None}),
                patch.dict("os.environ", {"DUB_JOB": ""}),
                patch.object(voicecast, "voice_sig", return_value="sig"),
                patch.object(references, "unclean_windows", return_value=[(None, None)]),
                patch.object(neutral_refs, "measure", return_value={"pitch": 1, "effort": 1, "level": 1}),
                patch.object(audio_package, "draft", draft, create=True),
            ):
                pool, candidates = neutral_refs.collect("a", ["demo-01"])
            self.assertEqual([c["text"] for c in candidates], ["Accepted."])

    def test_opposing_extremes_cannot_cancel_to_neutral(self):
        norms = {k: (0.0, 1.0) for k in ("pitch", "effort", "level")}
        ordinary = neutral_refs.score({"pitch": 0.2, "effort": -0.2, "level": 0.0}, 4, norms)
        extremes = neutral_refs.score({"pitch": 4.0, "effort": -4.0, "level": 0.0}, 4, norms)
        self.assertLess(ordinary["distance"], extremes["distance"])
        self.assertEqual(extremes["largest_deviation"], 4)

    def test_listener_benchmark_can_define_the_conversational_target(self):
        norms = {k: (0.0, 1.0) for k in ("pitch", "effort", "level")}
        target = {"pitch": -0.5, "effort": -0.7, "level": -0.2}
        matched = neutral_refs.score(target, 4, norms, target)
        raised = neutral_refs.score({"pitch": 1.5, "effort": 1.5, "level": 1.5}, 4, norms, target)
        self.assertEqual(matched["distance"], 0)
        self.assertLess(matched["distance"], raised["distance"])

    def test_no_pitch_is_not_interpreted_as_neutral(self):
        self.assertIsNone(
            neutral_refs.score(
                {"pitch": float("nan"), "effort": 0, "level": 0},
                4,
                neutral_refs.baseline([{k: 0 for k in ("pitch", "effort", "level")}]),
            )
        )


class FallbackRoutingTests(unittest.TestCase):
    def setUp(self):
        self.voices = {"a": {}, "a_neutral": {"register_of": "a"}, "a_scene": {"register_of": "a"}, "b": {}}
        self.line = {"voice": "a"}
        self.mode = {"fallback_voices": {"a": "a_neutral"}}

    def test_fallback_stays_with_same_speaker(self):
        self.assertEqual(references.fallback_voice(self.line, self.mode, self.voices), "a_neutral")
        with self.assertRaisesRegex(ValueError, "speaker's family"):
            references.fallback_voice(self.line, {"fallback_voices": {"a": "b"}}, self.voices)

    def test_scene_override_and_legacy_default(self):
        self.assertEqual(
            references.fallback_voice({**self.line, "fallback_voice": "a_scene"}, self.mode, self.voices), "a_scene"
        )
        self.assertEqual(references.fallback_voice(self.line, {}, self.voices), "a")

    def test_own_reference_ignores_fallback_and_keeps_cache_identity(self):
        own = ("L00_1.00-5.00_own123.wav", "Source words")
        with patch.object(voicecast, "voice_sig", side_effect=AssertionError("fallback fingerprint not needed")):
            self.assertEqual(references.reference_settings(self.line, self.mode, own), {"line_ref": "1.00-5.00_own123"})

    def test_changing_only_fallback_invalidates_its_signature(self):
        with (
            patch.object(core, "load_json", return_value=self.voices),
            patch.object(voicecast, "voice_sig", return_value="old"),
        ):
            old = references.reference_settings(self.line, self.mode)
        with (
            patch.object(core, "load_json", return_value=self.voices),
            patch.object(voicecast, "voice_sig", return_value="new"),
        ):
            new = references.reference_settings(self.line, self.mode)
        self.assertNotEqual(references.reference_signature(old), references.reference_signature(new))
        self.assertEqual(self.line, {"voice": "a"})

    def test_preflight_rejects_missing_and_cross_speaker_fallbacks(self):
        for selected in ("missing", "b", None, 42):
            with self.subTest(selected=selected):
                problems = directed_script.ready_problems(
                    {"lines": [], "render": {"fallback_voices": {"a": selected}}}, self.voices
                )
                self.assertTrue(problems)
        self.assertEqual(directed_script.ready_problems({"lines": [], "render": self.mode}, self.voices), [])

    def test_pace_warning_measures_configured_fallback_against_assigned_speakers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            work = root / "sample"
            work.mkdir()
            voices = {
                "a": {"from": "sample", "clips": [[0, 4]], "ref_text": "r" * 80},
                "a_neutral": {"from": "sample", "clips": [[0, 4]], "ref_text": "r" * 20, "register_of": "a"},
            }
            (root / "voices.json").write_text(json.dumps(voices), encoding="utf-8")
            lines = [
                {"voice": "a", "ja": "s" * 20, "text": "Example.", "start": i * 3, "end": i * 3 + 2} for i in range(5)
            ]
            (work / "script.json").write_text(json.dumps({"lines": lines, "render": self.mode}), encoding="utf-8")
            output = io.StringIO()
            with (
                patch.object(core, "WORK", root),
                patch.object(core, "langs", return_value=("ja", "en")),
                patch.object(lengths, "_omnivoice", return_value=(types.SimpleNamespace(calculate_total_weight=len),)),
                patch.object(lengths, "fit_rows", return_value=[]),
                patch.object(sys, "argv", ["qa.py", "fit", "sample"]),
                contextlib.redirect_stdout(output),
                self.assertRaises(SystemExit) as stopped,
            ):
                runpy.run_path(str(core.HERE / "qa.py"), run_name="__main__")
            self.assertIsNone(stopped.exception.code)
            self.assertIn("a_neutral's reference says 5.0 units/s", output.getvalue())
            self.assertNotIn("a's reference says 20.0", output.getvalue())

    def test_fit_repredicts_changed_fallback_but_measures_unchanged_own_take(self):
        self.check_fit_change(self.mode, {}, "a_neutral", "Reference.")

    def test_fit_also_invalidates_fallback_when_mapping_is_removed(self):
        self.check_fit_change(
            {}, {"fallback_voice": "a_neutral", "fallback_sig": "fingerprint"}, "a", "Original reference."
        )

    def check_fit_change(self, mode, old_fallback, expected_voice, expected_text):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            work = root / "sample"
            work.mkdir()
            lines = [
                {"voice": "a", "text": "First sentence.", "start": 0, "end": 2},
                {"voice": "a", "text": "Second sentence.", "start": 3, "end": 5},
            ]
            voices = {
                "a": {"clips": [[0, 4]], "ref_text": "Original reference."},
                "a_neutral": {"clips": [[0, 4]], "register_of": "a", "ref_text": "Reference."},
            }
            (root / "voices.json").write_text(json.dumps(voices), encoding="utf-8")
            (work / "script.json").write_text(
                json.dumps({"lines": lines, "render": {**mode, "line_ref": True}}), encoding="utf-8"
            )
            (work / "segments.json").write_text('{"job_id":"sample"}', encoding="utf-8")
            with (
                patch.object(core, "WORK", root),
                patch.object(core, "langs", return_value=("ja", "en")),
                patch.object(voicecast, "voice_sig", return_value="fingerprint"),
                patch.object(voicecast, "voice_wav", side_effect=lambda key: root / f"{key}.wav"),
                patch.object(core, "take_wav", side_effect=lambda job, sid, tgt: root / f"{sid}.wav"),
                patch.object(lengths, "speech_length", return_value=1.5) as measured,
                patch.object(lengths, "take_length", return_value=2.2) as predicted,
            ):
                ids = [voicecast.line_id(line) for line in lines]
                own = (str(work / "L00_source.wav"), "Original.")
                (work / "rendered.json").write_text(
                    json.dumps({ids[0]: references.reference_settings(lines[0], mode, own), ids[1]: old_fallback}),
                    encoding="utf-8",
                )
                for sid in ids:
                    (root / f"{sid}.wav").write_bytes(b"unchanged cached take")
                with patch.object(references, "line_refs", return_value={ids[0]: own}):
                    rows = lengths.fit_rows("sample", predict=True)
                measured.assert_called_once_with(root / f"{ids[0]}.wav")
                predicted.assert_called_once_with(
                    root / f"{expected_voice}.wav", expected_text, "Second sentence.", lang="en"
                )
                self.assertEqual(rows[0]["speech"], 1.5)
                self.assertNotIn("stale_reference", rows[0])
                self.assertTrue(rows[1]["stale_reference"])
                self.assertIsNone(rows[1]["speech"])
                self.assertEqual(rows[1]["est"], 2.2)
                self.assertEqual((root / f"{ids[0]}.wav").read_bytes(), b"unchanged cached take")


if __name__ == "__main__":
    unittest.main()
