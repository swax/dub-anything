"""Director-facing auditions, background repairs and delivery checks."""

import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ambience
import audition
import core
import dub
import dub_anything as runner
import qa
import take_starts
import voicecast


class MixReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wav = Path(tmp.name) / "mix.wav"
        sf.write(self.wav, np.linspace(-0.5, 0.5, 16000), 16000)
        self.lines = [
            dict(start=0, end=0.2, voice="speaker", text="One."),
            dict(start=0.6, end=0.85, voice="other", text="Two."),
        ]
        self.model = Mock()
        info = SimpleNamespace(language="en", language_probability=0.9)
        first = SimpleNamespace(words=[SimpleNamespace(word=" One", start=0.1)])
        self.model.transcribe.side_effect = [([first], info), ([], info), ([SimpleNamespace(text=" Three.")], info)]

    def test_no_retry_by_default(self):
        with contextlib.redirect_stdout(io.StringIO()) as log:
            qa.review(self.model, self.wav, self.lines, "en")
        self.assertEqual(self.model.transcribe.call_count, 2)
        self.assertNotIn("crop:", log.getvalue())

    def test_only_empty_windows_get_a_separate_unprompted_hearing(self):
        with contextlib.redirect_stdout(io.StringIO()) as log:
            qa.review(self.model, self.wav, self.lines, "en", retry_missing=True)
        self.assertIn("got:  One", log.getvalue())
        self.assertIn("got:  \n", log.getvalue())
        self.assertIn("crop: Three.", log.getvalue())
        call = self.model.transcribe.call_args
        self.assertEqual(
            call.kwargs, dict(language="en", beam_size=5, vad_filter=False, condition_on_previous_text=False)
        )
        np.testing.assert_array_equal(call.args[0], sf.read(self.wav, dtype="float32")[0][6400:])

    def test_clip_start_and_empty_mix(self):
        with sf.SoundFile(self.wav) as stream:
            self.model.transcribe.side_effect = [([], None)]
            self.assertEqual(qa.hear_crop(self.model, stream, self.lines[0], "en"), "")
            self.assertEqual(len(self.model.transcribe.call_args.args[0]), 8000)
            self.assertEqual(qa.hear_crop(self.model, stream, dict(start=2, end=3), "en"), "")
            self.model.transcribe.assert_called_once()


class Job(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.jobs = self.root / "jobs"
        self.slug = "parcel"
        self.name = "parcel-02"
        self.addCleanup(core.use_job, core._job["slug"])
        for p in (
            patch.object(core, "WORK", self.root / "work"),
            patch.object(core, "JOBS", self.jobs),
            patch.object(dub, "JOBS", self.jobs),
            patch.dict(core._langs, {}),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)
        core.use_job(self.slug)
        self.job = {"slug": self.slug, "voices": ["actor"]}
        core.save_json(core.job_dir(self.slug) / "job.json", self.job)
        self.voices = {
            "speaker": {"profile": "p"},
            "alternate": {"register_of": "speaker", "profile": "q"},
            "other": {"profile": "r"},
        }
        core.save_json(core.voices_file(), self.voices)
        self.part = core.part_dir(self.name)
        self.doc = {
            "job_id": "job",
            "video": str(self.root / "part.mp4"),
            "source_lang": "ja",
            "target_lang": "en",
            "segments": [],
        }
        core.save_json(self.part / "segments.json", self.doc)
        (self.part / "ja.srt").write_text("test")
        self.folder = self.jobs / "job"
        self.folder.mkdir(parents=True)
        self.script = {
            "ready": True,
            "lines": [{"voice": "speaker", "text": "A parcel.", "start": 0.2, "end": 0.8}],
            "render": {"fallback_voices": {"speaker": "alternate"}},
        }
        core.save_json(self.part / "script.json", self.script)

    def write_audio(self):
        self.bed = self.folder / "no_vocals.wav"
        self.vocals = self.folder / "vocals.wav"
        sf.write(self.bed, np.zeros((8000, 2)), 8000)
        sf.write(self.vocals, np.r_[np.full(2400, 0.25), np.zeros(5600)], 8000)
        self.edits = [dict(start=0.45, end=0.75, source=0, gain=0.5)]
        self.script["render"]["ambience"] = self.edits


class TakeStarts(Job):
    def setUp(self):
        super().setUp()
        self.audio = np.r_[np.zeros(800), np.full(1600, 0.11), np.zeros(2400), np.full(4000, 0.45)]
        self.take = core.take_wav("job", voicecast.line_id(self.script["lines"][0]), "en")
        sf.write(self.take, np.column_stack([self.audio, self.audio]), 8000)
        self.state = {
            "stage": "final",
            "script": runner.script_sha(self.script),
            "cast": runner.cast_sha(self.script),
            "qa_take_hashes": runner.current_take_hashes(self.name, self.script),
        }
        core.save_json(self.part / "state.json", self.state)

    def test_quiet_opening_and_pause(self):
        self.assertEqual(take_starts.opening(self.audio, 8000), (60, 30))
        for audio in (self.audio[:1600], np.zeros(8800), np.ones(8800), self.audio[::-1]):
            self.assertIsNone(take_starts.opening(audio, 8000))
        same_level = self.audio.copy()
        same_level[800:2400] = 0.45
        self.assertIsNone(take_starts.opening(same_level, 8000))

    def test_reel_keeps_context_and_never_edits_a_take(self):
        before = self.take.read_bytes()
        out = take_starts.make([self.name])
        self.assertEqual(out.parent, core.job_dir(self.slug) / "scratch")
        cues = core.load_json(out / "cues.json")
        self.assertEqual([row["pause_ms"] for row in cues], [300])
        self.assertEqual(cues[0]["reel"], 0)
        self.assertEqual(cues[0]["sha256"], next(iter(self.state["qa_take_hashes"].values())))
        audio, sr = sf.read(out / "starts.wav")
        self.assertEqual(sr, 8000)
        self.assertGreater(audio[1000], 0.1)
        self.assertGreater(audio[5000], audio[1000])
        self.assertEqual(self.take.read_bytes(), before)
        self.assertFalse((self.part / "reroll.json").exists())

    def test_changed_take_and_changed_script_are_rejected(self):
        sf.write(self.take, np.zeros(8000), 8000)
        with self.assertRaisesRegex(ValueError, "changed take"):
            take_starts.make([self.name])
        self.script["lines"][0]["text"] = "Two parcels."
        core.save_json(self.part / "script.json", self.script)
        with self.assertRaisesRegex(ValueError, "final render"):
            take_starts.make([self.name])


class Auditions(Job):
    def test_seeded_first_render_only_on_the_audition_fork(self):
        args = SimpleNamespace(
            name=self.name,
            no_export=True,
            full=False,
            seed=23,
            engine="omnivoice",
            emo_alpha=0,
            steps=32,
            effect="broadcast",
            voice="actor",
            line_ref=False,
            fill=False,
            predict_speed=False,
        )
        with self.assertRaisesRegex(ValueError, "--only"):
            dub.PartRender(args)
        args.name += ".auditionabcdefghij"
        work = core.part_dir(args.name)
        core.save_json(work / "segments.json", self.doc)
        trial = audition.trial_script([("speaker", "A parcel.")], "ja", 10)
        core.save_json(work / "script.json", trial)
        with patch.object(dub, "seeded_voice", return_value="fixed") as seed:
            segments, _, _ = dub.PartRender(args)._segments(True)
        self.assertEqual(segments[0]["profile_id"], "fixed")
        seed.assert_called_once_with(work, "speaker", 23)

    def test_uses_fallback_and_distinct_ids_for_repeats(self):
        pairs = audition.selections(self.script, [0, 0], None, self.voices)
        self.assertEqual(pairs, [("alternate", "A parcel.")] * 2)
        trial = audition.trial_script(pairs, "ja", 20)
        self.assertEqual(len({voicecast.line_id(x) for x in trial["lines"]}), 2)
        self.assertFalse(trial["render"]["line_ref"])
        self.assertFalse(trial["render"]["fill"])
        with self.assertRaises(ValueError):
            audition.trial_script(pairs, "ja", 9)
        self.script["lines"][0]["fallback_voice"] = "other"
        with self.assertRaisesRegex(ValueError, "family"):
            audition.selections(self.script, [0], None, self.voices)

    def test_invalid_inputs_fail_before_fork(self):
        self.write_audio()
        with patch.object(dub, "fork") as fork:
            for bad in ({"speaker": "one string"}, {"speaker": ["   "]}, {"missing": ["a"]}, {}):
                with self.assertRaises(ValueError):
                    audition.audition(self.name, phrases=bad)
            fork.assert_not_called()

    def fork_trial(self, name, source):
        self.assertEqual(source, self.name)
        self.assertTrue(name.startswith(self.name + ".audition"))
        core.save_json(core.part_dir(name) / "segments.json", {**self.doc, "job_id": "trial"})
        (core.part_dir(name) / "ja.srt").write_text("trial")

    def test_reel_available_before_queueing_qa_and_preserved_on_qa_failure(self):
        self.write_audio()
        sf.write(self.vocals, np.zeros(8 * 8000), 8000)
        events = []

        def run(cmd, **kwargs):
            self.assertTrue(kwargs["check"])
            events.append(Path(cmd[1]).name)
            if events[-1] == "lineqa.py":
                self.assertEqual(cmd[-1], "--all")
                raise RuntimeError("failed QA")

        def reel(trial, job, target, voices, folder, seed):
            events.append("reel")
            (folder / "audition.mp3").write_bytes(b"reel")

        with (
            patch.object(dub, "fork", side_effect=self.fork_trial),
            patch.object(audition.requests, "post"),
            patch.object(audition.subprocess, "run", side_effect=run),
            patch.object(audition, "reel", side_effect=reel),
            self.assertRaisesRegex(RuntimeError, "failed QA"),
        ):
            audition.audition(self.name, indices=[0])
        self.assertEqual(events, ["dub.py", "reel", "lineqa.py"])
        (dest,) = (core.job_dir(self.slug) / "scratch").iterdir()
        self.assertTrue((dest / "records/script.json").is_file())
        self.assertEqual((dest / "audition.mp3").read_bytes(), b"reel")

    def test_failed_trial_preserves_both_production_scripts_and_archives_the_failure(self):
        self.write_audio()
        sf.write(self.vocals, np.zeros(8 * 8000), 8000)
        core.save_json(core.part_dir(self.name + ".us") / "script.json", {"lines": []})
        before = {k: path.read_bytes() for k, path in core.script_files()}

        def fail(*args, **kwargs):
            self.assertEqual([k for k, path in core.script_files()], list(before))
            raise RuntimeError("failure")

        with (
            patch.object(dub, "fork", side_effect=self.fork_trial),
            patch.object(audition.requests, "post") as post,
            patch.object(audition.subprocess, "run", side_effect=fail),
            self.assertRaises(RuntimeError),
        ):
            audition.audition(self.name, indices=[0])
        self.assertTrue(post.call_args.args[0].endswith("/dub/import-srt/trial"))
        self.assertEqual({k: path.read_bytes() for k, path in core.script_files()}, before)
        self.assertEqual(len(list((core.job_dir(self.slug) / "scratch").glob("*/records/script.json"))), 1)


class Background(Job):
    def setUp(self):
        super().setUp()
        self.write_audio()

    def test_context_orders_groups_and_clamps_only_the_review_spans(self):
        edits = [dict(start=a, end=b) for a, b in [(8, 10), (1, 2), (0, 4), (5, 6)]]
        self.assertEqual(ambience.preview_ranges(edits, 10, 100, None), [(77, 100), (7, 23), (0, 43), (47, 63)])
        self.assertEqual(ambience.preview_ranges(edits, 10, 100, 0.5), [(0, 65), (75, 100)])
        self.assertEqual(ambience.preview_ranges(edits, 10, 100, 1), [(0, 100)])
        self.assertEqual(edits[0], dict(start=8, end=10))
        for pad in [-1, float("nan"), float("inf")]:
            with self.assertRaises(ValueError):
                ambience.preview_ranges(edits, 10, 100, pad)

    def test_grouped_preview_has_one_pair_and_no_change_to_the_stem(self):
        self.edits.append(dict(start=0.22, end=0.3, source=0, gain=0.5))
        core.save_json(self.part / "script.json", self.script)
        before = self.bed.read_bytes()
        ambience.preview(self.name, 1.5)
        (out,) = (core.job_dir(self.slug) / "scratch").glob("*.wav")
        audio, sr = sf.read(out)
        self.assertEqual(len(audio), 2 * (sr + round(sr * 0.35)))
        np.testing.assert_array_equal(audio[:10800], 0)
        self.assertGreater(audio[10800 + 2080, 0], 0)
        self.assertGreater(audio[10800 + 4000, 0], 0)
        self.assertEqual(self.bed.read_bytes(), before)

    def test_scene_plays_original_between_lines_on_both_sides_of_comparison(self):
        self.script["lines"] = [{"start": 0.2, "end": 0.3}, {"start": 0.4, "end": 0.8}]
        core.save_json(self.part / "script.json", self.script)
        sf.write(self.folder / "audio_hq.wav", np.full((8000, 2), 0.5), 8000)
        ambience.preview(self.name, 0.35, scene=True)
        (out,) = (core.job_dir(self.slug) / "scratch").glob("*.wav")
        audio, sr = sf.read(out)
        before, after = np.split(audio, 2)
        # Preview starts at 0.1 s. A quiet gap must retain the original even
        # when it falls between two dialogue windows in the same preview.
        for ab in (before, after):
            np.testing.assert_array_equal(ab[0], 0.5)
            np.testing.assert_array_equal(ab[840], 0.25)
            np.testing.assert_array_equal(ab[1200], 0)
            np.testing.assert_array_equal(ab[2000], 0.5)
            np.testing.assert_array_equal(ab[6000], 0.5)
            np.testing.assert_array_equal(ab[-round(0.35 * sr) :], 0)
        np.testing.assert_array_equal(before[3200], 0)
        np.testing.assert_array_equal(after[3200], 0.125)

    def test_scene_merges_touching_windows_and_keeps_short_fades_inside_them(self):
        lines = [dict(start=a, end=b) for a, b in [(0.05, 0.07), (0.01, 0.05), (0.09, 0.094)]]
        mask = ambience.dialogue_mask(lines, 40, 96, 1000)[:, 0]
        np.testing.assert_allclose(mask[:21], 1)
        np.testing.assert_allclose(mask[31:51], 0)
        np.testing.assert_allclose(mask[50:], [0, 0.5, 1, 0.5, 0, 0])

    def test_scene_declines_misaligned_audio(self):
        core.save_json(self.part / "script.json", self.script)
        for length, channels, rate in [(4000, 2, 8000), (8000, 1, 8000), (8000, 2, 16000)]:
            sf.write(self.folder / "audio_hq.wav", np.zeros((length, channels)), rate)
            with self.assertRaisesRegex(ValueError, "aligned"):
                ambience.preview(self.name, scene=True)

    def test_gate_fades_and_duplicate_render_are_exact(self):
        self.edits[0].update(start=0.1, end=0.4)

        def get():
            return ambience.corrected(self.folder, self.edits, self.script["lines"])[0]

        data = get()
        np.testing.assert_array_equal(data[:1600], 0)
        np.testing.assert_array_equal(data[3200:], 0)
        self.assertAlmostEqual(data[2100, 0], 0.125)
        self.assertTrue(0 < data[1605, 1] < 0.125)
        np.testing.assert_array_equal(data, get())

    def test_bed_donor_is_stereo_and_does_not_include_earlier_repairs(self):
        source = np.zeros((8000, 2))
        source[2000:3600] = (0.125, -0.25)
        sf.write(self.bed, source, 8000)
        edits = [
            dict(start=0.25, end=0.45, source=0, stem="vocals"),
            dict(start=0.5, end=0.7, source=0.25, stem="bed", gain=0.5),
        ]
        data, _, _ = ambience.corrected(self.folder, edits, self.script["lines"])
        np.testing.assert_array_equal(data[2800], [0.375, 0])
        np.testing.assert_array_equal(data[4800], [0.0625, -0.125])
        np.testing.assert_array_equal(sf.read(self.bed)[0], source)

    def test_bed_only_needs_no_vocal_file_and_requires_a_source(self):
        self.vocals.unlink()
        with self.assertRaisesRegex(ValueError, "explicit bed source"):
            ambience.validate([dict(start=0.4, end=0.6, stem="bed")])
        self.edits[0]["stem"] = "bed"
        data, _, _ = ambience.corrected(self.folder, self.edits, self.script["lines"])
        np.testing.assert_array_equal(data, 0)

    def test_error_after_swap_restores_shared_original(self):
        shared = self.folder / "fork.wav"
        os.link(self.bed, shared)
        before = self.bed.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "export"):
            with ambience.render_bed(self.folder, self.script["render"], self.script["lines"]):
                self.assertNotEqual(self.bed.read_bytes(), before)
                self.assertEqual(shared.read_bytes(), before)
                raise RuntimeError("export")
        self.assertTrue(shared.samefile(self.bed))
        self.assertEqual(self.bed.read_bytes(), before)

    def test_invalid_repair_never_changes_bed(self):
        before = self.bed.read_bytes()
        for changes in (
            {"source": 0.95},
            {"stem": "../file.wav"},
            {"stem": []},
            {"start": 0.85, "end": 0.95},
            {"gain": 8},
            {"gain": float("nan")},
            {"attack": 0},
            {"release": -1},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                with ambience.render_bed(
                    self.folder, {"ambience": [dict(self.edits[0], **changes)]}, self.script["lines"]
                ):
                    self.fail()
            self.assertEqual(before, self.bed.read_bytes())

    def test_fingerprint_and_variants(self):
        alt = runner.derived_script(self.script, "american")
        self.assertEqual(alt["render"]["ambience"], self.edits)
        for s in (self.script, alt):
            with_edits = runner.script_sha(s)
            s["render"].pop("ambience")
            self.assertNotEqual(runner.script_sha(s), with_edits)
        self.script["render"]["ambience"] = [{"gain": 1}]
        self.assertTrue(any("ambience" in p for p in runner.ready_problems(self.script, self.voices)))


class Verification(Job):
    def setUp(self):
        super().setUp()
        self.wav = core.take_wav("job", voicecast.line_id(self.script["lines"][0]), "en")
        self.wav.write_bytes(b"known")
        self.movie = core.out_dir(self.doc) / f"{self.name}.en.mp4"
        self.movie.parent.mkdir(parents=True)
        self.movie.write_bytes(b"verified")
        hashes = runner.current_take_hashes(self.name, self.script)
        self.st = {
            "stage": "final",
            "round": 0,
            "script": runner.script_sha(self.script),
            "cast": runner.cast_sha(self.script),
            "verify_export": True,
            "qa_take_hashes": hashes,
        }
        core.save_json(self.part / "state.json", self.st)
        self.receipt = {
            "fit_status": [{"status": "fits"}],
            "language_code": "en",
            "segments_processed": 1,
            "client": {
                "job_id": "job",
                "export": {"order": list(hashes), "takes": hashes, "video_sha256": runner.file_sha256(self.movie)},
            },
        }

    def verify(self):
        core.save_json(self.part / "generate-result.json", self.receipt)
        return runner.verify_job(self.job, [{"name": self.name}], automatic=True)

    def test_valid_and_changed_audio(self):
        self.assertEqual(self.verify(), {"takes": 1, "exports": 1, "legacy": 0})
        self.wav.write_bytes(b"new audio")
        with self.assertRaisesRegex(ValueError, "changed takes"):
            self.verify()

    def test_receipt_generated_from_the_exported_mix(self):
        render = dub.PartRender.__new__(dub.PartRender)
        render.args = SimpleNamespace(name=self.name, tag="")
        render.lines = self.script["lines"]
        render.job_id = "job"
        render.tgt = "en"
        render.doc = self.doc
        with patch.object(dub.requests, "get") as download:
            download.return_value.status_code = 200
            download.return_value.content = b"exported bytes"
            download.return_value.text = "subtitles"
            self.receipt["client"]["export"] = render.export()
        self.assertEqual(self.movie.read_bytes(), b"exported bytes")
        self.assertEqual(self.verify()["exports"], 1)

    def test_stale_mix_and_wrong_timing(self):
        self.movie.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "exported mix"):
            self.verify()
        for bad in ([], [{"status": "overflow"}], None):
            self.receipt["fit_status"] = bad
            with self.assertRaisesRegex(ValueError, "timing"):
                self.verify()

    def test_export_must_cover_same_takes(self):
        self.receipt["client"]["export"]["order"] = []
        with self.assertRaisesRegex(ValueError, "in order"):
            self.verify()
        self.receipt["client"].pop("export")
        with self.assertRaisesRegex(ValueError, "export"):
            self.verify()

    def test_changed_speech_gets_remixed_even_if_qa_did_not_restore(self):
        core.save_json(self.part / "generate-result.json", self.receipt)
        self.wav.write_bytes(b"externally changed")
        self.assertEqual(runner.advance(self.job, self.name), "busy")
        with patch.object(runner, "tool", return_value=(True, "", {"parts": {self.name: {"restored": 0}}})):
            self.assertEqual(runner.advance(self.job, self.name), "busy")
        self.assertEqual(core.load_json(self.part / "state.json")["stage"], "remix")
