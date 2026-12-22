"""Frozen QA evidence observes normal repairs without becoming a repair policy."""

import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))
from dubbing import core
from dubbing.qa import decisions, dialogue, lineqa, observations, sampling
from dubbing.rendering import lengths


class PartialReaderCacheTests(unittest.TestCase):
    def test_runtime_only_snapshot_resolves_offline_without_loading_a_model(self):
        """An installed reader need not cache unrelated model-card files."""
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "snapshots" / "pinned-revision"
            snapshot.mkdir(parents=True)
            for filename in ("model.int8.onnx", "tokens.txt"):
                (snapshot / filename).write_bytes(b"cached runtime asset")

            def resolve(repo, *, cache_dir, allow_patterns=None, local_files_only=False):
                self.assertTrue(local_files_only, "Reader identity must not trigger downloads")
                if allow_patterns is None or "README.md" in allow_patterns:
                    raise OSError("Incomplete snapshot: model card was not cached")
                self.assertEqual(set(allow_patterns), {"model.int8.onnx", "tokens.txt"})
                return str(snapshot)

            with patch("huggingface_hub.snapshot_download", side_effect=resolve):
                reader = sampling.Reader("sensevoice", "en")
            self.assertEqual(reader.snapshot, snapshot)
            self.assertEqual(reader.binding["revision"], "pinned-revision")
            self.assertIsNone(reader.model)
            self.assertEqual((reader.load_s, reader.hear_s), (0.0, 0.0))


def wave(path, seconds=1, silence=False, clip=False):
    """A finite test signal, with explicit silence/clipping when required."""
    path.parent.mkdir(parents=True, exist_ok=True)
    signal = np.zeros(round(seconds * 16000)) if silence else np.sin(np.arange(round(seconds * 16000)) * 0.05) * 0.2
    if clip:
        signal[500:550] = 1
    sf.write(path, signal, 16000)
    return path


def seed(folder, number, *, flag=False, duration=1.0, voice="speaker_a", audio=None, part="sample-01", index=None):
    """Build immutable fixture evidence through the public evidence schema."""
    folder.mkdir(parents=True, exist_ok=True)
    if audio is None:
        audio = wave(folder / "input.wav")
    archived = observations.archive(folder, audio, "audio")
    line = {"start": number * 3, "end": number * 3 + 2, "voice": voice, "ja": "はい", "text": "The box is ready."}
    context = {"part": part, "index": number if index is None else index, "line": line, "target_lang": "en"}
    inputs = {
        "context_sha256": observations.identity(context),
        "audio": archived,
        "settings": {},
        "model": {"revision": "primary-v1"},
    }
    oid = observations.identity(inputs)
    comp = dialogue.comparison(line["text"], "Something else." if flag else line["text"], "en")
    item = {
        "observation_id": oid,
        "inputs": inputs,
        "context": context,
        "occurrence_id": observations.identity([part, context["index"]]),
        "qa_round": 0,
        "mix": None,
        "raw_hearing": "Something else." if flag else line["text"],
        "comparison": comp,
        "semantic_risks": dialogue.semantic_risks(comp),
        "physical": {"notes": []},
        "source_speech_seconds": duration,
    }
    item["evidence_sha256"] = observations.identity(item)
    observations.save(folder / "observations" / (oid + ".json"), item)
    ids = observations.load(folder / "index.json", [])
    observations.save(folder / "index.json", ids + [oid])
    observations.save(
        folder / "protocol.json",
        {**observations.PROTOCOL, "protocol_sha256": observations.identity(observations.PROTOCOL)},
    )
    return item


class DefectEvidenceTests(unittest.TestCase):
    def test_valid_number_readings_do_not_create_false_omissions(self):
        comp = dialogue.comparison("This was written in 1979.", "This was written in nineteen seventy nine.", "en")
        self.assertEqual(comp["notes"], [])
        self.assertEqual(comp["changes"], [])
        self.assertEqual(dialogue.semantic_risks(comp), [])

    def test_known_bad_hearings_remain_flags_and_meaning_risks_are_not_cleared(self):
        cases = [
            ("The box is ready.", "", "silent or unintelligible"),
            ("The small green box is ready.", "The box is ready.", "match"),
            ("The box is ready.", "Good morning. The box is ready.", "leading extra"),
            ("The box is ready.", "The box is ready. Oh.", "trailing extra"),
            ("We need twenty boxes.", "We need thirty boxes.", "number differs"),
            ("I can open it.", "I can't open it.", "negation differs"),
        ]
        for expected, heard, reason in cases:
            with self.subTest(reason=reason):
                comp = dialogue.comparison(expected, heard, "en")
                self.assertTrue(any(reason in n for n in comp["notes"]), comp)
                item = {"comparison": comp, "physical": {"notes": []}, "semantic_risks": dialogue.semantic_risks(comp)}
                advice = decisions.recommendation(item, [{"crop_kind": "isolated", "comparison": {"notes": []}}])
                self.assertEqual(advice["production_action"], "none; audit only")
                if "number" in reason or "negation" in reason or "extra" in reason:
                    self.assertIn("requires review", advice["category"])

    def test_extra_after_complete_line_even_with_high_similarity(self):
        for lang, want, heard, extra in [
            ("en", "Is it here?", "Is it here? Uh.", "uh"),
            ("en", "It's ready.", "It is ready. Ready.", "ready"),
            ("es", "¿Está todo listo?", "Está todo listo. Ay.", "ay"),
        ]:
            with self.subTest(lang=lang, heard=heard):
                comp = dialogue.comparison(want, heard, lang)
                self.assertGreater(comp["ratio"], 0.85)
                self.assertIn(f"trailing extra: '{extra}'", comp["notes"])

    def test_no_extra_for_repetitions_inside_line_or_alternate_readings(self):
        for want, heard in [
            ("Ready? I am ready.", "Ready, I'm ready!"),
            ("I was here in 1984.", "I was here in nineteen eighty four."),
            ("A raincoat.", "A rain coat."),
        ]:
            self.assertEqual(dialogue.comparison(want, heard, "en")["notes"], [])

    def test_high_overall_match_cannot_hide_omitted_clause_relationship_or_unit(self):
        expected = "Tomorrow morning I will bring all the small green boxes to your father at the station."
        for heard in (expected.replace("Tomorrow morning ", ""), expected.replace("father", "mother")):
            comp = dialogue.comparison(expected, heard, "en")
            self.assertGreater(comp["ratio"], 0.85)
            self.assertTrue(dialogue.semantic_risks(comp))
        comp = dialogue.comparison("The box weighs five kilograms.", "The box weighs five grams.", "en")
        self.assertIn("possible unit change", dialogue.semantic_risks(comp))

    def test_name_confused_with_an_ordinary_word_is_reviewed_even_above_global_match(self):
        expected = "Please ask Mira to bring the small green box to our door."
        comp = dialogue.comparison(expected, expected.replace("Mira", "mirror"), "en")
        self.assertGreater(comp["ratio"], 0.85)
        self.assertIn("possible name disagreement", dialogue.semantic_risks(comp))

    def test_silence_clipping_and_onset_crossings_are_physical_failures(self):
        from dubbing.qa import take_timing

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = {"lines": [{"start": 0, "end": 1.1}, {"start": 1.3, "end": 2}]}
            for label, path, spans, expected in [
                ("silence", wave(root / "silent.wav", silence=True), [], "no measured speech"),
                ("clip", wave(root / "clip.wav", clip=True), [[0, 1]], "clipped full-scale run"),
                ("onset", wave(root / "long.wav", seconds=1.6), [[0, 1.6]], "speech crosses safe end"),
            ]:
                with self.subTest(label=label), patch.object(take_timing, "vad", return_value=spans):
                    evidence = observations.physical(path, script, 0, (0, 1))
                    self.assertTrue(any(expected in n for n in evidence["notes"]), evidence)


class FrozenEnrollmentTests(unittest.TestCase):
    def test_complete_stratified_enrollment_and_first_occurrence_are_frozen(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            first = [seed(folder, i, flag=True) for i in range(12)]
            for i in range(12, 24):
                seed(folder, i, duration=1 if i < 18 else 2, voice=f"speaker_{i % 3}")
            sample = sampling.enroll(folder, freeze=True)
            self.assertEqual(sample["counts"], {"flagged": 12, "passing_short": 6, "passing_long": 6})
            self.assertEqual(len(sample["blind_observations"]), 6)
            self.assertEqual(sample["observations"][:12], [x["observation_id"] for x in first])
            self.assertEqual(sample["speaker_cap_relaxed"], [])
            amendment = seed(folder, 100, part="sample-01", index=0)
            self.assertNotIn(amendment["observation_id"], sampling.enroll(folder)["observations"])
            self.assertEqual(sample, sampling.enroll(folder))
            row = decisions.report(folder)["cases"][0]
            self.assertEqual(
                row["subsequent_observations"],
                [{"observation_id": amendment["observation_id"], "context_changed": True}],
            )

    def test_sparse_final_relaxation_is_explicit_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for i in range(12):
                seed(folder, i, flag=True)
            for i in range(12, 24):
                seed(folder, i, duration=1 if i < 18 else 2)
            preview = sampling.enroll(folder)
            self.assertEqual(preview["counts"]["passing_short"], 2)
            with self.assertRaisesRegex(ValueError, "sample incomplete"):
                sampling.enroll(folder, freeze=True)
            sample = sampling.enroll(folder, freeze=True, allow_incomplete=True)
            self.assertEqual(sample["counts"]["passing_short"], 6)
            self.assertEqual(sample["speaker_cap_relaxed"], ["passing_short", "passing_long"])

    def test_secondary_checks_require_freeze_and_cannot_expand_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            item = seed(folder, 0, flag=True)
            with self.assertRaisesRegex(ValueError, "freeze enrollment"):
                sampling.hear_sample(folder, lambda *args: None, "fake")
            sample = sampling.enroll(folder, True, True)
            self.assertEqual(sample["observations"], [item["observation_id"]])
            later = seed(folder, 1)
            self.assertNotIn(later["observation_id"], sampling.enroll(folder)["observations"])


class AuditCacheTests(unittest.TestCase):
    def test_take_vad_reuses_the_waveform_and_rejects_modified_receipts(self):
        from dubbing.qa import take_timing

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            audio = wave(folder / "take.wav")
            with patch.object(take_timing, "vad", return_value=[[0, 1]]) as vad:
                first = observations.take_spans(folder, audio, observations.sha(audio))
                self.assertEqual(first, observations.take_spans(folder, audio, observations.sha(audio)))
                self.assertEqual(vad.call_count, 1)
                receipt = next((folder / "take-vad").glob("*.json"))
                value = observations.load(receipt)
                value["spans"] = [[0, 100]]
                observations.save(receipt, value)
                with self.assertRaisesRegex(ValueError, "VAD cache"):
                    observations.take_spans(folder, audio, observations.sha(audio))

    def reader(self, revision, calls):
        class FakeReader:
            binding = {"model": "reader", "revision": revision, "settings": {"initial_prompt": None}}
            load_s, hear_s = 0.0, 0.0

            def __call__(self, path):
                calls.append(path)
                return "The box is ready."

        return lambda kind, lang: FakeReader()

    def test_hearings_resume_by_audio_model_settings_but_reviews_bind_occurrences(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            one = seed(folder, 0)
            two = seed(folder, 1)
            sampling.enroll(folder, True, True)
            calls = []
            first = sampling.hear_sample(folder, self.reader("r1", calls), "fake")
            self.assertEqual(len(calls), 1)
            self.assertEqual(first["checks"], 2)
            readings = decisions.secondary_readings(folder, one["observation_id"])
            decision = decisions.record_decision(
                folder, one["observation_id"], "unresolved", "A spelling needs review.", readings
            )
            repeat = sampling.hear_sample(folder, self.reader("r1", calls), "fake")
            self.assertEqual(repeat["cache_hits"], 2)
            self.assertEqual(len(calls), 1)
            self.assertEqual(
                decision["binding"],
                decisions.decision_binding(one, decisions.secondary_readings(folder, one["observation_id"])),
            )
            self.assertNotEqual(decisions.decision_binding(one, []), decisions.decision_binding(two, []))
            sampling.hear_sample(folder, self.reader("r2", calls), "fake")
            self.assertEqual(len(calls), 2)
            report = decisions.report(folder)
            self.assertFalse(report["cases"][0]["director_decisions"][0]["current_evidence"])

    def test_tampered_audio_hearing_and_enrollment_are_rejected(self):
        for target in ("audio", "hearing", "enrollment"):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                item = seed(folder, 0)
                sampling.enroll(folder, True, True)
                sampling.hear_sample(folder, self.reader("r1", []), "fake")
                if target == "audio":
                    (folder / item["inputs"]["audio"]["path"]).write_bytes(b"changed")
                elif target == "hearing":
                    path = next((folder / "hearings").glob("*.json"))
                    value = observations.load(path)
                    value["raw_hearing"] = "Changed."
                    observations.save(path, value)
                else:
                    value = observations.load(folder / "enrollment.json")
                    value["observations"] = []
                    observations.save(folder / "enrollment.json", value)
                with self.assertRaises(ValueError):
                    sampling.hear_sample(folder, self.reader("r1", []), "fake")

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_context_crop_is_bound_to_source_range_and_immutable_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            item = seed(folder, 0)
            item["context"]["line"].update(start=2, end=3)
            mixed = wave(folder / "mixed.wav", seconds=6)
            item["mix"] = observations.archive(folder, mixed, "mixes")
            first = sampling.audit_inputs(folder, item)
            second = sampling.audit_inputs(folder, item)
            self.assertEqual(first, second)
            self.assertEqual(first["contextual"]["crop"]["start"], 0)
            self.assertAlmostEqual(sf.info(folder / first["contextual"]["path"]).duration, 5, places=2)
            (folder / first["contextual"]["path"]).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "crop"):
                sampling.audit_inputs(folder, item)


class NormalControlIntegrationTests(unittest.TestCase):
    def test_observed_fresh_reader_records_exact_resolved_weight_snapshot(self):
        with (
            patch.object(lineqa, "whisper_on_gpu", return_value=True),
            patch.object(lineqa, "hold_gpu_for_whisper"),
            patch(
                "faster_whisper.utils.download_model", return_value=str(Path("models/snapshots/pinned-revision"))
            ) as download,
            patch.object(lineqa, "WhisperModel") as model,
            patch.object(lineqa, "hear", return_value="The box is ready."),
        ):
            ear = lineqa.Ear()
            ear.record_provenance = True
            self.assertEqual(ear("clip.wav", "en"), "The box is ready.")
            download.assert_called_once_with(ear.MODEL)
            self.assertEqual(model.call_args.args[0], str(Path("models/snapshots/pinned-revision")))
            self.assertEqual(observations.model_identity(ear)["revision"], "pinned-revision")

    def test_capture_resume_and_invalidation_include_source_wording_voice_window_model_and_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work/sample-01"
            work.mkdir(parents=True)
            source = wave(root / "jobs/job/vocals.wav")
            wav = wave(root / "take.wav")
            segments = {"job_id": "job", "video": str(root / "source.mp4"), "source_lang": "ja", "target_lang": "en"}
            observations.save(work / "segments.json", segments)
            original = {"start": 0, "end": 1.5, "voice": "speaker_a", "ja": "はい", "text": "The box is ready."}

            def capture(line=None, model="r1", settings=None):
                with patch.object(observations, "model_identity", return_value={"model": "reader", "revision": model}):
                    store = observations.ObservationStore(
                        root / "study", "sample-01", work, segments, {"lines": [line or original]}, object()
                    )
                    return store.capture(0, wav, "The box is ready.", settings or {}, False, 0)

            with (
                patch.object(core, "WORK", root / "work"),
                patch.object(core, "JOBS", root / "jobs"),
                patch.object(lengths, "actor_spans", return_value=[(0, 1)]) as source_vad,
                patch.object(observations, "physical", return_value={"notes": []}) as physical,
                patch.object(observations, "take_spans", return_value=[[0, 1]]),
            ):
                first = capture()
                self.assertEqual(first, capture())
                self.assertEqual(source_vad.call_count, 1)
                self.assertEqual(physical.call_count, 1)
                changed = [
                    capture({**original, "end": 1.8}),
                    capture({**original, "voice": "speaker_b"}),
                    capture({**original, "ja": "そうです"}),
                    capture({**original, "text": "The crate is ready."}),
                    capture(model="r2"),
                    capture(settings={"guidance_scale": 3}),
                ]
                self.assertEqual(len({first, *changed}), 7)
                reference = wave(root / "work/voices/speaker_a.wav", seconds=0.7)
                ref_one = capture()
                wave(reference, seconds=0.8)
                self.assertNotEqual(ref_one, capture())
                mixed = root / "dubbed/sample-01.en.mp4"
                mixed.parent.mkdir()
                mixed.write_bytes(b"first contextual mix")
                mix_one = capture()
                mixed.write_bytes(b"changed contextual mix")
                self.assertNotEqual(mix_one, capture())
                wave(source, seconds=1.1)
                self.assertNotEqual(first, capture())

    def test_observation_archives_rejected_take_before_normal_best_prior_restoration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work/sample-01"
            (work / "takes").mkdir(parents=True)
            source = wave(root / "jobs/job/vocals.wav")
            wav = wave(root / "current.wav", seconds=0.9)
            current_bytes = wav.read_bytes()
            prior = wave(work / "takes/prior.wav", seconds=1.0)
            line = {"start": 0, "end": 1.5, "voice": "speaker_a", "ja": "はい", "text": "The box is ready."}
            segments = {"job_id": "job", "video": str(root / "source.mp4"), "source_lang": "ja", "target_lang": "en"}
            observations.save(work / "segments.json", segments)
            observations.save(work / "script.json", {"lines": [line]})
            observations.save(
                work / "takes/kept.json",
                {
                    "line": [
                        {
                            "notes": [],
                            "ratio": 1,
                            "got": line["text"],
                            "sha": "prior",
                            "settings": {},
                            "file": "prior.wav",
                        }
                    ]
                },
            )

            class FakeEar:
                MODEL, tag, compute_type = "fake/reader", "fake", "int8"

                def __call__(self, path, lang):
                    return "Something else."

            with (
                patch.object(core, "WORK", root / "work"),
                patch.object(core, "WORK", root / "work"),
                patch.object(core, "JOBS", root / "jobs"),
                patch.object(lineqa, "take_wav", return_value=wav),
                patch.object(lineqa, "line_id", return_value="line"),
                patch.object(lengths, "actor_spans", return_value=[(0, 1)]),
                patch.object(observations, "physical", return_value={"notes": []}),
                patch.object(observations, "take_spans", return_value=[[0, 1]]),
                patch.object(observations, "model_identity", return_value={"model": "fake", "revision": "r1"}),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                lineqa.check("sample-01", FakeEar(), False, True, observations=root / "study")
            self.assertEqual(wav.read_bytes(), prior.read_bytes())
            oid = observations.load(root / "study/index.json")[0]
            item = observations.read_observation(root / "study", oid)
            self.assertEqual((root / "study" / item["inputs"]["audio"]["path"]).read_bytes(), current_bytes)
            self.assertEqual(item["raw_hearing"], "Something else.")
            self.assertEqual(item["context"]["source_audio"]["sha256"], observations.sha(source))
            action = observations.load(next((root / "study/actions" / oid).glob("*.json")))["control"]
            self.assertTrue(action["restored_best_prior"])
            self.assertFalse(action["repair_requested"])
            self.assertEqual((root / "study" / action["result_audio"]["path"]).read_bytes(), prior.read_bytes())
            self.assertIsNone(observations.load(work / "reroll.json"))
            before = {str(p): observations.sha(p) for p in work.rglob("*") if p.is_file()}
            sampling.enroll(root / "study", True, True)
            sampling.hear_sample(root / "study", AuditCacheTests().reader("r1", []), "fake")
            decisions.report(root / "study")
            self.assertEqual(before, {str(p): observations.sha(p) for p in work.rglob("*") if p.is_file()})


if __name__ == "__main__":
    unittest.main()
