"""Standalone casting must select the parts' cast before loading centroids."""

import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.casting import cluster as cast
from dubbing import core
from dubbing.casting import voicecast


class BatchEmbeddingTests(unittest.TestCase):
    def test_reuses_only_identical_samples_in_the_same_model(self):
        calls = []

        def embed(samples):
            calls.append(samples.size)
            return np.array([samples.sum()])

        cached = cast.embeddings.cached_embedder(embed, limit=2)
        audio = np.arange(6, dtype=np.float32)
        self.assertEqual(cached(audio[::2])[0], 6)
        self.assertEqual(cached(audio[::2].copy())[0], 6)
        self.assertEqual(calls, [3])
        audio[0] = 9
        self.assertEqual(cached(audio[::2])[0], 15)
        self.assertEqual(cached(audio[:2])[0], 10)
        audio[0] = 0
        self.assertEqual(cached(audio[::2])[0], 6)  # oldest entry evicted
        self.assertEqual(calls, [3, 3, 2, 3])
        self.assertEqual(cast.embeddings.cached_embedder(embed)(audio[::2])[0], 6)
        self.assertEqual(len(calls), 5)


class PartVectorTests(unittest.TestCase):
    """The lines of a show's other parts are embedded once, not again for every check."""

    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.wav = self.root / "voicestudio" / "abc" / "vocals.wav"
        self.wav.parent.mkdir(parents=True)
        self.wav.write_bytes(b"voices")
        self.part = self.root / "scene-02"
        core.save_json(self.part / "segments.json", {"job_id": "abc"})
        self.direct((1.0, 2.5), (3.0, 5.0))
        self.embedded = []
        for patched in (
            patch.object(cast.embeddings, "JOBS", self.root / "voicestudio"),
            patch.object(cast.embeddings, "part_dir", side_effect=lambda name: self.root / name),
            patch.object(cast.embeddings, "load_voices", return_value={"hero": {}}),
            patch.object(cast.embeddings, "borrowed_casts", return_value={}),
            patch.object(cast.embeddings, "script_files", return_value=[("scene-02", self.part / "script.json")]),
        ):
            self.enterContext(patched)
        audio = np.arange(6 * cast.embeddings.SR, dtype=np.float32)
        self.decode = self.enterContext(patch("dubbing.audio.whisper_safe.decode_audio", return_value=audio))

    def direct(self, *windows):
        lines = [{"voice": "hero", "start": a, "end": b} for a, b in windows]
        core.save_json(self.part / "script.json", {"lines": lines})

    def centroid(self):
        def embed(samples):
            self.embedded.append((samples[0] / cast.embeddings.SR, len(samples) / cast.embeddings.SR))
            return np.array([len(samples), samples[0]]) / np.hypot(len(samples), samples[0])

        return cast.embeddings.cast_centroids(embed, {"hero"}, exclude="scene-01")["hero"]

    def test_a_second_check_decodes_and_embeds_nothing(self):
        first = self.centroid()
        self.assertEqual(self.embedded, [(3.0, 2.0), (1.0, 1.5)])
        np.testing.assert_allclose(self.centroid(), first, atol=1e-5)
        self.assertEqual((self.decode.call_count, len(self.embedded)), (1, 2))

    def test_only_a_moved_window_is_embedded_again(self):
        self.centroid()
        self.direct((1.0, 2.5), (3.25, 5.0))
        self.centroid()
        self.assertEqual(self.embedded[2:], [(3.25, 1.75)])

    def test_voices_separated_again_are_heard_again(self):
        self.centroid()
        self.wav.write_bytes(b"other voices")
        self.centroid()
        self.assertEqual(self.embedded[2:], self.embedded[:2])


class CastJobSelectionTests(unittest.TestCase):
    def test_incomplete_neighbor_script_does_not_interrupt_speaker_suggestions(self):
        with tempfile.TemporaryDirectory() as directory:
            pending = pathlib.Path(directory) / "script.json"
            pending.write_text('{"lines":', encoding="utf-8")
            with (
                patch.object(cast.embeddings, "load_voices", return_value={}),
                patch.object(cast.embeddings, "script_files", return_value=[("scene-02", pending)]),
                patch("sys.stderr") as errors,
            ):
                self.assertEqual(cast.embeddings.cast_centroids(None, set(), exclude="scene-01"), {})
                self.assertIn(str(pending), "".join(call.args[0] for call in errors.write.call_args_list))

    def test_the_first_part_selects_its_job_before_centroids_are_loaded(self):
        class StopAfterCentroids(Exception):
            pass

        seen = []

        def centroids(_embed, selected):
            seen.append((core.active_job(), set(voicecast.load_voices()), selected))
            raise StopAfterCentroids

        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            work = root / "work"
            job = work / "jobs" / "sample_feature"
            job.mkdir(parents=True)
            (job / "job.json").write_text(json.dumps({"slug": "sample_feature"}), encoding="utf-8")
            (job / "voices.json").write_text(json.dumps({"speaker_local": {}}), encoding="utf-8")
            (work / "voices.json").write_text(json.dumps({"unrelated_shared_voice": {}}), encoding="utf-8")
            with (
                patch.object(core, "ROOT", root),
                patch.object(core, "WORK", work),
                patch.object(core, "_job", {"slug": None}),
                patch.dict(os.environ, {"DUB_JOB": ""}),
                patch.object(sys, "argv", ["cast.py cluster", "sample_feature-02", "--cast", "speaker_local"]),
                patch.object(cast.embeddings, "embedder", return_value=object()),
                patch.object(cast.embeddings, "cast_centroids", side_effect=centroids),
                self.assertRaises(StopAfterCentroids),
            ):
                cast.main()
        self.assertEqual(seen, [("sample_feature", {"speaker_local"}, {"speaker_local"})])


if __name__ == "__main__":
    unittest.main()
