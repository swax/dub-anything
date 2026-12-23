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
