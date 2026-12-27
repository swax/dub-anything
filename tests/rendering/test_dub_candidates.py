"""Opt-in hooks must not widen regeneration or alter normal render defaults."""

import argparse
import contextlib
import io
import json
import math
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import soundfile as sf

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing import core
from dubbing.casting import voicecast
from dubbing.rendering import client, generation, lengths, levels, options, pacing, planning, renderer, voice_profiles


class GainTests(unittest.TestCase):
    def test_directed_attenuation_follows_the_automatic_floor_without_altering_other_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            quiet = np.full(24000, 0.0001, dtype="float32")
            sf.write(root / "vocals.wav", quiet, 24000)
            wav = root / "seg.wav"
            sf.write(wav, np.full_like(quiet, 0.2), 24000)
            line = {"start": 0, "end": 1}
            with patch.object(core, "JOBS", root), patch.object(core, "take_wav", return_value=wav):
                lines = [line, dict(line, attenuate_db=20), dict(line, attenuate_db=0)]
                gains = levels.match_gains(".", lines, ["a", "b", "c"], "en")
                np.testing.assert_allclose(gains, [0.05, 0.005, 0.05])
                for invalid in [-1, True, "3", float("nan"), float("inf"), 1e6]:
                    with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "attenuate_db"):
                        levels.match_gains(".", [dict(line, attenuate_db=invalid)], ["a"], "en")

    def gains(self, actor, *takes, peak=None):
        """The gains for takes of these levels under an actor of the first one, or of a level for each."""
        spoken = actor if isinstance(actor, list) else [actor] * len(takes)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sf.write(root / "vocals.wav", np.repeat(np.float32(spoken), 24000), 24000, subtype="FLOAT")
            for i, level in enumerate(takes):
                take = np.full(24000, level, dtype="float32")
                if peak:
                    take[::480] = peak
                sf.write(root / f"{i}.wav", take, 24000, subtype="FLOAT")
            with (
                patch.object(core, "JOBS", root),
                patch.object(core, "take_wav", side_effect=lambda job, sid, tgt: root / f"{sid}.wav"),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                lines = [{"start": i, "end": i + 1} for i in range(len(takes))]
                return levels.match_gains(".", lines, range(len(takes)), "en")

    def test_a_line_is_as_loud_in_the_mix_as_the_actor(self):
        [gain] = self.gains(0.1, 0.2)
        in_mix = 0.2 * gain * math.sqrt(0.5) * 1.1
        self.assertAlmostEqual(in_mix, 0.1, delta=0.0005)

    def test_a_take_s_own_level_is_undone_and_a_quiet_line_stays_half_as_far_down(self):
        takes = [0.2, 0.1, 0.15, 0.2]
        gains = self.gains([0.1, 0.1, 0.1, 0.01], *takes)
        heard = [20 * math.log10(t * g) - levels.MIX_DB for t, g in zip(takes, gains)]
        for level, want in zip(heard, (-20, -20, -20, -30)):
            self.assertAlmostEqual(level, want, delta=0.1)

    def test_no_gain_clips_a_take(self):
        [gain] = self.gains(0.6, 0.5, peak=0.9)
        self.assertLessEqual(0.9 * gain, 0.985)
        self.assertEqual(self.gains(0.9, 0.05), [2.0])

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_the_mix_takes_off_what_the_gain_adds(self):
        # The voice's half of VoiceStudio's bed_mix_filter.
        tone = "sine=frequency=440:duration=0.2:sample_rate=48000,aformat=sample_fmts=fltp:channel_layouts=mono"
        raw = [
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", tone + chain, "-f", "f32le", "-"],
                check=True,
                capture_output=True,
            ).stdout
            for chain in ("", ",aformat=channel_layouts=stereo,volume=1.1")
        ]
        mono, stereo = np.frombuffer(raw[0], "<f4"), np.frombuffer(raw[1], "<f4").reshape(-1, 2)
        for channel in stereo.T:
            self.assertAlmostEqual(20 * math.log10(channel.std() / mono.std()), -levels.MIX_DB, delta=0.05)


class SeededProfileTests(unittest.TestCase):
    def test_profiles_are_reused_within_a_pass_only_and_seeds_stay_distinct(self):
        with (
            patch.object(voice_profiles, "ensure_voice", side_effect=["first", "next"]) as normal,
            patch.object(voice_profiles, "seeded_voice", side_effect=["a", "b"]) as seeded,
        ):
            profile = voice_profiles.pass_profiles(Path("part"))
            self.assertEqual([profile("speaker", None) for _ in range(3)], ["first"] * 3)
            self.assertEqual([profile("speaker", seed) for seed in (0, 0, 1)], ["a", "a", "b"])
            self.assertEqual(voice_profiles.pass_profiles(Path("part"))("speaker", None), "next")
            self.assertEqual(normal.call_count, 2)
            self.assertEqual(seeded.call_count, 2)

    def test_seed_profiles_preserve_reference_and_never_mutate_existing_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav = root / "reference.wav"
            wav.write_bytes(b"exact reference bytes")
            (root / "voices.json").write_text(
                json.dumps({"speaker": {"clips": [[0, 1]], "ref_text": "Reference words."}}), encoding="utf-8"
            )
            created = []
            profiles = {}

            def post(url, files, data, timeout):
                created.append((files["ref_audio"][1].read(), dict(data)))
                profile = {"id": str(len(created)), "seed": data["seed"], "ref_text": data["ref_text"]}
                profiles[profile["id"]] = profile
                return SimpleNamespace(raise_for_status=lambda: None, json=lambda: profile)

            def get(url, timeout):
                return SimpleNamespace(ok=True, json=lambda: profiles[url.rsplit("/", 1)[-1]])

            with (
                patch.object(core, "WORK", root),
                patch.object(voice_profiles, "voice_wav", return_value=wav),
                patch.object(voice_profiles, "voice_sig", return_value="same actor spec"),
                patch.object(client.requests, "post", side_effect=post),
                patch.object(client.requests, "get", side_effect=get),
                patch.object(client.requests, "put", side_effect=AssertionError("no profile mutation")),
                patch.object(client.requests, "delete", side_effect=AssertionError("no profile deletion")),
            ):
                first = voice_profiles.seeded_voice(root / "part", "speaker", 42)
                self.assertEqual(first, voice_profiles.seeded_voice(root / "part", "speaker", 42))
                self.assertNotEqual(first, voice_profiles.seeded_voice(root / "part", "speaker", 43))
                self.assertEqual(len(created), 2)
                self.assertEqual(created[0][0], b"exact reference bytes")
                self.assertEqual(created[0][1]["ref_text"], "Reference words.")
                self.assertEqual(created[0][1]["seed"], 42)
                wav.write_bytes(b"changed reference bytes")
                self.assertNotEqual(first, voice_profiles.seeded_voice(root / "part", "speaker", 42))
                self.assertEqual(len(created), 3)


class IncrementalRenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.work = self.root / "part"
        self.work.mkdir()
        self.lines = [
            {"start": 0, "end": 1, "voice": "a", "text": "Hello."},
            {"start": 2, "end": 3, "voice": "b", "text": "Goodbye."},
        ]
        self.settings = {"steps": 32, "effect": "broadcast", "instruct": ""}
        self.write("segments.json", {"job_id": "job"})
        self.write("script.json", {"lines": self.lines})
        self.write("rendered.json", {"L0": self.settings, "L2": self.settings})
        self.write("generate-result.json", {"client": {"job_id": "job", "wav_kind": "natural"}})
        for lid in ("L0", "L2"):
            sf.write(self.root / (lid + ".wav"), np.full(8000, 0.1), 16000)
        self.requests = []
        self.widen = False
        self.previous_engine = "omnivoice"
        self.engine_requests = []

    def write(self, name, value):
        (self.work / name).write_text(json.dumps(value), encoding="utf-8")

    def args(self, only=None, seed=None):
        return argparse.Namespace(
            name="part",
            only=only,
            seed=seed,
            full=False,
            engine="omnivoice",
            emo_alpha=0,
            timing="concise",
            voice_match="consistent",
            steps=32,
            effect="broadcast",
            overflow=0.3,
            match_level=False,
            no_export=True,
            tag="",
        )

    def run_generate(self, args, wait=None, submit=None, *, fill=False, spans=None):
        def post(url, json, timeout):
            self.requests.append(json)
            return SimpleNamespace(status_code=200, json=lambda: {"task_id": "task"})

        def done(task, terminal):
            for lid in self.requests[-1].get("regen_only", []):
                sf.write(self.root / (lid + ".wav"), np.full(8000, 0.2), 16000)
            if self.widen:
                sf.write(self.root / "L2.wav", np.full(8000, 0.3), 16000)
            return {"type": "done"}

        def engine(name):
            self.engine_requests.append(name)
            return self.previous_engine

        mode = {
            "voice": "actor",
            "fill": fill,
            "line_ref": False,
            "predict_speed": False,
            "dips": False,
            "cast_lines": False,
        }
        with (
            patch.object(core, "WORK", self.root),
            patch.object(core, "langs", return_value=("ja", "en")),
            patch.object(voicecast, "line_id", side_effect=lambda line, voices: "L" + str(line["start"])),
            patch.object(core, "take_wav", side_effect=lambda job, lid, target, kind="seg": self.root / (lid + ".wav")),
            patch.object(options, "render_mode", return_value=mode),
            patch.object(planning, "actor_spans", return_value=spans or [(0, 0.9), (0, 0.5)]),
            patch.object(
                lengths,
                "fit_rows",
                return_value=[
                    {"i": 0, "speech": 0.5, "room": 1.55, "flag": ""},
                    {"i": 1, "speech": 0.5, "room": 1.3, "flag": ""},
                ],
            ),
            patch.object(voice_profiles, "ensure_voice", side_effect=lambda key: "original-" + key),
            patch.object(
                voice_profiles, "seeded_voice", side_effect=lambda work, key, seed: "private-" + str(seed)
            ) as seeded,
            patch.object(client, "use_tts_engine", side_effect=engine),
            patch.object(levels, "match_gains", return_value=[1, 1]),
            patch.object(client.requests, "post", side_effect=submit or post),
            patch.object(client, "wait_task", side_effect=wait or done),
            patch.object(client.requests, "get", side_effect=AssertionError("no export requested")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            renderer.cmd_generate(args)
            return seeded.call_args_list

    def test_default_cached_render_uses_original_profiles_and_no_seeds(self):
        calls = self.run_generate(self.args())
        self.assertEqual(calls, [])
        self.assertEqual(self.requests[0]["regen_only"], [])
        self.assertEqual([s["profile_id"] for s in self.requests[0]["segments"]], ["original-a", "original-b"])
        self.assertFalse(any("seed" in s for s in core.load_json(self.work / "rendered.json").values()))
        self.assertFalse((self.work / "shorttakes" / "active-generation.json").exists())

    def overflow(self, *args, **measured):
        event = {"type": "error", "segment": 0, "segment_id": "L0", "error_code": "dub_timing_overflow", **measured}
        raise client.BackendTaskError("task", event)

    def test_a_silenced_start_is_mixed_again_and_an_unselected_take_is_left_alone(self):
        with patch.object(lengths, "quiet_start", side_effect=[0.4, 0]) as quiet:
            self.run_generate(self.args())
        self.assertEqual([call.args[0].name for call in quiet.call_args_list], ["L0.wav", "L2.wav"])
        self.assertEqual([r["regen_only"] for r in self.requests], [[], []])
        self.requests.clear()
        with patch.object(lengths, "quiet_start", return_value=0) as quiet:
            self.run_generate(self.args("0", 42))
        self.assertEqual([call.args[0].name for call in quiet.call_args_list], ["L0.wav"])
        self.assertEqual(len(self.requests), 1)

    def test_rolled_back_slow_take_remixes_the_fitting_published_take(self):
        self.write("rendered.json", {"L0": self.settings, "L2": {**self.settings, "speed": 0.8}})
        before = {lid: (self.root / (lid + ".wav")).read_bytes() for lid in ("L0", "L2")}

        def wait(*args):
            if len(self.requests) == 1:
                return self.overflow(*args)
            return {"type": "done"}

        self.run_generate(self.args(), wait=wait, fill=True)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[0]["regen_only"], ["L0"])
        self.assertEqual(self.requests[0]["segments"][0]["speed"], 0.8)
        self.assertEqual(self.requests[1]["regen_only"], [])
        self.assertNotIn("speed", self.requests[1]["segments"][0])
        self.assertEqual({lid: (self.root / (lid + ".wav")).read_bytes() for lid in before}, before)
        self.assertEqual(core.load_json(self.work / "rendered.json")["L0"], self.settings)

    def test_last_fill_rejection_still_requires_a_successful_cached_remix(self):
        before = {lid: (self.root / (lid + ".wav")).read_bytes() for lid in ("L0", "L2")}

        def wait(*args):
            if len(self.requests) <= 2:
                index = len(self.requests) - 1
                raise client.BackendTaskError(
                    "task",
                    {
                        "type": "error",
                        "segment": index,
                        "segment_id": ["L0", "L2"][index],
                        "error_code": "dub_timing_overflow",
                    },
                )
            return {"type": "done", "segments_processed": 2}

        with patch.object(renderer, "FILL_PASSES", 1):
            self.run_generate(self.args(), wait=wait, fill=True, spans=[(0, 0.9), (0, 0.9)])
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(self.requests[-1]["regen_only"], [])
        self.assertFalse(any("speed" in s for s in self.requests[-1]["segments"]))
        self.assertEqual({lid: (self.root / (lid + ".wav")).read_bytes() for lid in before}, before)
        self.assertEqual(core.load_json(self.work / "rendered.json"), {"L0": self.settings, "L2": self.settings})
        self.assertEqual(core.load_json(self.work / "generate-result.json")["segments_processed"], 2)

    def test_recovery_remix_failure_cannot_claim_a_completed_render(self):
        before = (self.work / "generate-result.json").read_bytes()

        def wait(*args):
            if len(self.requests) <= 2:
                index = len(self.requests) - 1
                raise client.BackendTaskError(
                    "task",
                    {
                        "type": "error",
                        "segment": index,
                        "segment_id": ["L0", "L2"][index],
                        "error_code": "dub_timing_overflow",
                    },
                )
            raise client.BackendTaskError("task", {"type": "error", "error": "remix failed"})

        with patch.object(renderer, "FILL_PASSES", 1), self.assertRaisesRegex(client.BackendTaskError, "remix failed"):
            self.run_generate(self.args(), wait=wait, fill=True, spans=[(0, 0.9), (0, 0.9)])
        self.assertEqual((self.work / "generate-result.json").read_bytes(), before)

    def test_overflow_recovery_does_not_override_directed_pace(self):
        self.lines[0]["speed"] = 0.8
        self.write("script.json", {"lines": self.lines})
        with self.assertRaises(SystemExit):
            self.run_generate(self.args(), wait=self.overflow, fill=True)
        self.assertTrue(all(r["segments"][0]["speed"] == 0.8 for r in self.requests))

    def test_overflow_recovery_does_not_undo_requested_word_reroll(self):
        self.write("reroll.json", [{"id": "L0"}])
        with self.assertRaises(SystemExit):
            self.run_generate(self.args(), wait=self.overflow, fill=True)
        self.assertTrue(all("L0" in r["regen_only"] for r in self.requests))

    def test_failed_word_reroll_cannot_be_replaced_with_a_cached_only_success(self):
        self.write("reroll.json", [{"id": "L0"}])

        def wait(*args):
            if self.requests[-1]["regen_only"]:
                return self.overflow(*args)
            return {"type": "done"}

        with self.assertRaises(SystemExit):
            self.run_generate(self.args(), wait=wait, fill=True, spans=[(0, 0.5), (0, 0.5)])
        self.assertEqual([r["regen_only"] for r in self.requests], [["L0"]] * (1 + renderer.FRESH_ROLLS))
        self.assertTrue((self.work / "reroll.json").exists())

    def test_a_fresh_take_that_runs_past_its_room_is_rolled_again(self):
        self.write("rendered.json", {"L0": {**self.settings, "seed": 7, "seed_profile": "old"}, "L2": self.settings})
        self.write("reroll.json", [{"id": "L0"}])
        kept = (self.root / "L2.wav").read_bytes()

        def wait(*args):
            if len(self.requests) == 1:
                return self.overflow(*args)
            sf.write(self.root / "L0.wav", np.full(8000, 0.2), 16000)
            return {"type": "done"}

        self.run_generate(self.args(), wait=wait, fill=True, spans=[(0, 0.5), (0, 0.5)])
        self.assertEqual([r["regen_only"] for r in self.requests[:2]], [["L0"], ["L0"]])
        seeds = [r["segments"][0]["profile_id"] for r in self.requests[:2]]
        self.assertEqual(len({"private-7", *seeds}), 3)  # each roll draws its own seed
        self.assertEqual((self.root / "L2.wav").read_bytes(), kept)
        self.assertFalse((self.work / "reroll.json").exists())

    def fresh_take(self, speech, room, tries=1):
        """The speeds asked of a re-roll of L0 that the backend measures at `speech`
        seconds, `tries` times."""
        self.write("reroll.json", [{"id": "L0"}])

        def wait(*args):
            if len(self.requests) <= tries:
                self.overflow(speech_s=speech, room_s=room)
            sf.write(self.root / "L0.wav", np.full(8000, 0.2), 16000)
            return {"type": "done"}

        self.run_generate(self.args(), wait=wait, fill=True, spans=[(0, 0.5), (0, 0.5)])
        return [r["segments"][0].get("speed") for r in self.requests[: tries + 1]]

    def test_a_fresh_take_a_little_too_long_is_asked_for_faster(self):
        self.assertEqual(self.fresh_take(1.12, 1.1), [None, 1.18])
        rendered = json.loads((self.work / "rendered.json").read_text(encoding="utf-8"))
        self.assertEqual(rendered["L0"]["speed"], 1.18)

    def test_a_fresh_take_far_too_long_or_at_the_director_s_pace_keeps_it(self):
        self.assertEqual(self.fresh_take(2.0, 1.1), [None, None])
        self.requests.clear()
        self.lines[0]["speed"] = 1.05
        self.write("script.json", {"lines": self.lines})
        self.assertEqual(self.fresh_take(1.12, 1.1), [1.05, 1.05])

    def first_render(self, speech, room, tries=1):
        """A first render whose L0 the backend measures at `speech` seconds, `tries` times."""
        for lid in ("L0", "L2"):
            (self.root / (lid + ".wav")).unlink()
        self.write("rendered.json", {})

        def wait(*args):
            if len(self.requests) <= tries:
                self.overflow(speech_s=speech, room_s=room)
            for lid in self.requests[-1]["regen_only"]:
                sf.write(self.root / (lid + ".wav"), np.full(8000, 0.2), 16000)
            return {"type": "done"}

        self.run_generate(self.args(), wait=wait, fill=True, spans=[(0, 0.5), (0, 0.5)])

    def test_a_first_take_a_little_too_long_is_asked_for_faster(self):
        self.first_render(1.12, 1.1)
        self.assertEqual([r["regen_only"] for r in self.requests[:2]], [["L0", "L2"], ["L0", "L2"]])
        self.assertEqual(self.requests[1]["segments"][0]["speed"], 1.18)
        self.assertNotIn("speed", self.requests[1]["segments"][1])
        self.assertTrue((self.root / "L0.wav").exists())

    def test_a_first_take_a_hair_too_long_at_the_fastest_pace_is_rolled_again(self):
        fastest = lengths.FILL_SPEED[1]
        self.first_render(1.25, 1.1, tries=renderer.FRESH_ROLLS)
        paces = [r["segments"][0].get("speed") for r in self.requests[: 1 + renderer.FRESH_ROLLS]]
        self.assertEqual(paces, [None] + [fastest] * renderer.FRESH_ROLLS)
        self.assertTrue((self.root / "L0.wav").exists())

    def test_a_first_take_that_stays_too_long_stops_the_part(self):
        with self.assertRaises(SystemExit):
            self.first_render(1.25, 1.1, tries=99)
        self.assertEqual(len(self.requests), 1 + renderer.FRESH_ROLLS)

    def test_a_first_take_no_speed_can_fit_blocks_at_once(self):
        with self.assertRaises(SystemExit):
            self.first_render(2.0, 1.1)
        self.assertEqual(len(self.requests), 1)

    def test_refit_pace_stays_within_fill_speeds(self):
        self.assertEqual(pacing.refit_pace(1.12, 1.1), 1.18)
        self.assertGreater(pacing.refit_pace(1.12, 1.1, 1.05), 1.18)
        self.assertEqual(pacing.refit_pace(1.25, 1.1), lengths.FILL_SPEED[1])
        # Too long by a hair at the fastest pace already: takes of a line differ by more.
        self.assertEqual(pacing.refit_pace(1.12, 1.1, lengths.FILL_SPEED[1]), lengths.FILL_SPEED[1])
        for speech, room, speed in ((1.6, 1.1, 1.0), (1.4, 1.1, lengths.FILL_SPEED[1]), (None, 1.1, 1.0)):
            self.assertIsNone(pacing.refit_pace(speech, room, speed))

    def test_unrelated_failed_adjustment_keeps_the_word_reroll_due(self):
        self.write("rendered.json", {"L0": self.settings, "L2": {**self.settings, "speed": 0.8}})
        self.write("reroll.json", [{"id": "L2"}])
        before = (self.root / "L0.wav").read_bytes()

        def wait(*args):
            if len(self.requests) == 1:
                return self.overflow(*args)
            sf.write(self.root / "L2.wav", np.full(8000, 0.2), 16000)
            return {"type": "done"}

        self.run_generate(self.args(), wait=wait, fill=True)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[0]["regen_only"], ["L0", "L2"])
        self.assertEqual(self.requests[1]["regen_only"], ["L2"])
        self.assertEqual((self.root / "L0.wav").read_bytes(), before)
        self.assertFalse((self.work / "reroll.json").exists())

    def test_requested_word_failure_after_unrelated_recovery_still_blocks(self):
        self.write("rendered.json", {"L0": self.settings, "L2": {**self.settings, "speed": 0.8}})
        self.write("reroll.json", [{"id": "L2"}])
        before = (self.work / "generate-result.json").read_bytes()

        def wait(*args):
            if len(self.requests) == 1:
                return self.overflow(*args)
            raise client.BackendTaskError(
                "task", {"type": "error", "segment": 1, "segment_id": "L2", "error_code": "dub_timing_overflow"}
            )

        with self.assertRaises(SystemExit):
            self.run_generate(self.args(), wait=wait, fill=True)
        self.assertEqual(len(self.requests), 2 + renderer.FRESH_ROLLS)
        self.assertTrue(all("L2" in r["regen_only"] for r in self.requests))
        self.assertEqual((self.work / "generate-result.json").read_bytes(), before)

    def test_last_unrelated_rejection_cannot_skip_unpublished_word_rerolls(self):
        self.write("reroll.json", [{"id": "L2"}])
        with patch.object(renderer, "FILL_PASSES", 0), self.assertRaises(SystemExit):
            self.run_generate(self.args(), wait=self.overflow, fill=True)
        # The rejected re-timing costs no pass; the next one keeps L0's pace and still fails.
        self.assertEqual(len(self.requests), 2)
        self.assertTrue(all("L2" in r["regen_only"] for r in self.requests))
        self.assertNotIn("L0", self.requests[1]["regen_only"])

    def test_a_rejected_retiming_does_not_use_up_the_pass_that_publishes_the_rerolls(self):
        self.write("reroll.json", [{"id": "L2"}])
        before = (self.root / "L0.wav").read_bytes()

        def wait(*args):
            if len(self.requests) == 1:
                return self.overflow(*args)  # L0's slowing overshoots: nothing is published
            sf.write(self.root / "L2.wav", np.full(8000, 0.2), 16000)
            return {"type": "done"}

        with patch.object(renderer, "FILL_PASSES", 0):
            self.run_generate(self.args(), wait=wait, fill=True)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[0]["regen_only"], ["L0", "L2"])
        self.assertEqual(self.requests[1]["regen_only"], ["L2"])
        self.assertNotIn("speed", self.requests[1]["segments"][0])  # L0 at its published pace
        self.assertEqual((self.root / "L0.wav").read_bytes(), before)
        self.assertFalse((self.work / "reroll.json").exists())

    def test_rejected_retimings_cannot_add_passes_without_end(self):
        def wait(*args):
            raise client.BackendTaskError(
                "task",
                {"type": "error", "segment": 0, "segment_id": "L0", "error_code": "dub_timing_overflow"},
            )

        with patch.object(renderer, "FILL_PASSES", 0), self.assertRaises(SystemExit):
            self.run_generate(self.args(), wait=wait, fill=True)
        # L0's pace is kept after the first rejection, so the second can't be recovered.
        self.assertEqual(len(self.requests), 2)

    def test_failed_full_regeneration_cannot_reuse_a_previous_publication(self):
        args = self.args()
        args.full = True
        with self.assertRaises(SystemExit):
            self.run_generate(args, wait=self.overflow, fill=True)
        self.assertEqual(len(self.requests), 1)
        self.assertNotIn("regen_only", self.requests[0])

    def test_overflow_recovery_does_not_accept_old_quality_settings(self):
        args = self.args()
        args.steps = 16
        with self.assertRaises(SystemExit):
            self.run_generate(args, wait=self.overflow, fill=True)
        self.assertTrue(all("L0" in r["regen_only"] for r in self.requests))

    def test_only_seeded_line_regenerates_and_other_metadata_survives(self):
        other = {**self.settings, "marker": "must survive"}
        self.write("rendered.json", {"L0": self.settings, "L2": other})
        original = (self.root / "L2.wav").read_bytes()
        self.run_generate(self.args("0", 42))
        self.assertEqual(self.requests[0]["regen_only"], ["L0"])
        self.assertEqual(self.requests[0]["segments"][0]["profile_id"], "private-42")
        self.assertEqual((self.root / "L2.wav").read_bytes(), original)
        self.assertEqual(core.load_json(self.work / "rendered.json")["L2"], other)
        self.assertEqual(core.load_json(self.work / "rendered.json")["L0"]["seed"], 42)

    def test_normal_remix_reuses_selected_seed_and_matching_metadata(self):
        self.run_generate(self.args("0", 42))
        self.requests.clear()
        self.run_generate(self.args())
        self.assertEqual(self.requests[0]["regen_only"], [])
        self.assertEqual(self.requests[0]["segments"][0]["profile_id"], "private-42")

    def test_unknown_or_slotted_baseline_fails_before_requests(self):
        for receipt in ({}, {"client": {"job_id": "job", "wav_kind": "slotted"}}):
            self.write("generate-result.json", receipt)
            with self.assertRaises(ValueError):
                self.run_generate(self.args("0", 42))
        self.assertEqual(self.requests, [])

    def test_corrupt_unselected_cache_cannot_widen_selected_regeneration(self):
        (self.root / "L2.wav").write_bytes(b"not audio")
        with self.assertRaises(ValueError):
            self.run_generate(self.args("0", 42))
        self.assertEqual(self.requests, [])

    def test_only_cannot_be_combined_with_full(self):
        args = self.args("0", 42)
        args.full = True
        with self.assertRaises(ValueError):
            self.run_generate(args)

    def test_unexpected_backend_widening_restores_and_archives_unselected_audio(self):
        original = (self.root / "L2.wav").read_bytes()
        self.widen = True
        with self.assertRaisesRegex(RuntimeError, "unselected caches"):
            self.run_generate(self.args("0", 42))
        self.assertEqual((self.root / "L2.wav").read_bytes(), original)
        unexpected = list((self.work / "shorttakes" / "unexpected").glob("L2-*.wav"))
        self.assertEqual(len(unexpected), 1)
        self.assertNotEqual(unexpected[0].read_bytes(), original)

    def outcome(self):
        active = core.load_json(self.work / "shorttakes" / "active-generation.json")
        return generation.outcome_read(self.work, active["path"], active["attempt"])

    def test_lost_stream_does_not_restore_over_live_late_writer(self):
        original = (self.root / "L2.wav").read_bytes()
        metadata = (self.work / "rendered.json").read_bytes()
        release = threading.Event()
        wrote = threading.Event()

        def writer():
            if release.wait(3):
                (self.root / "L2.wav").write_bytes(b"late writer")
                wrote.set()

        thread = threading.Thread(target=writer)
        self.addCleanup(thread.join, 3)
        self.addCleanup(release.set)

        def disconnect(*args):
            (self.root / "L2.wav").write_bytes(b"partial writer")
            thread.start()
            raise client.requests.ConnectionError("connection lost")

        self.previous_engine = "previous-engine"
        with self.assertRaises(generation.UnknownTaskOutcome):
            self.run_generate(self.args("0", 42), wait=disconnect)
        self.assertEqual((self.root / "L2.wav").read_bytes(), b"partial writer")
        self.assertEqual((self.work / "rendered.json").read_bytes(), metadata)
        self.assertEqual(self.engine_requests, ["omnivoice"])
        doc = self.outcome()
        self.assertEqual(doc["phase"], "unknown")
        self.assertEqual(doc["requests"][0]["task_id"], "task")
        self.assertEqual(doc["requests"][0]["body"]["segments"][0]["profile_id"], "private-42")
        saved = {row["source"]: Path(row["path"]).read_bytes() for row in doc["before"]}
        self.assertEqual(saved[str((self.root / "L2.wav").resolve())], original)
        self.assertEqual(saved[str((self.work / "rendered.json").resolve())], metadata)
        self.assertEqual(doc["previous_engine"], "previous-engine")
        release.set()
        self.assertTrue(wrote.wait(3))
        for args in [self.args(), self.args("0", 43)]:
            with self.assertRaises(generation.UnknownTaskOutcome):
                self.run_generate(args)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual((self.root / "L2.wav").read_bytes(), b"late writer")

    def test_lost_post_response_or_task_id_remains_unknown(self):
        def lost_post(*args, **kwargs):
            raise client.requests.Timeout("POST response lost")

        for submit in [
            lost_post,
            Mock(return_value=SimpleNamespace(status_code=200, json=lambda: {})),
            Mock(return_value=SimpleNamespace(status_code=200, json=lambda: {"task_id": None})),
        ]:
            with self.subTest(submit=submit):
                # A fresh isolated job for each uncertain POST.
                self.work = self.root / ("post-" + str(len(list(self.root.glob("post-*")))))
                self.work.mkdir()
                self.write("segments.json", {"job_id": "job"})
                self.write("script.json", {"lines": self.lines})
                self.write("rendered.json", {"L0": self.settings, "L2": self.settings})
                self.write("generate-result.json", {"client": {"job_id": "job", "wav_kind": "natural"}})
                args = self.args("0", 42)
                args.name = self.work.name
                with self.assertRaises(generation.UnknownTaskOutcome):
                    self.run_generate(args, submit=submit)
                doc = self.outcome()
                self.assertIsNone(doc["requests"][0]["task_id"])
                self.assertEqual(doc["phase"], "unknown")
                self.assertTrue(doc["before"])

    def test_terminal_error_can_restore_protected_files_and_finish_command(self):
        original = (self.root / "L2.wav").read_bytes()

        def failed(*args):
            (self.root / "L2.wav").write_bytes(b"unexpected terminal output")
            raise client.BackendTaskError("task", {"type": "error", "error": "generation failed"})

        with self.assertRaisesRegex(RuntimeError, "unselected caches"):
            self.run_generate(self.args("0", 42), wait=failed)
        self.assertEqual((self.root / "L2.wav").read_bytes(), original)
        doc = self.outcome()
        self.assertTrue(generation.outcome_terminal(doc))
        self.assertFalse(doc["success"])
        self.run_generate(self.args())  # Known quiescent failure does not block normal work.

    def test_finished_first_request_is_not_finished_remix_command(self):
        calls = []

        def wait(*args):
            calls.append(args)
            if len(calls) == 1:
                return {"type": "done"}
            raise client.requests.ConnectionError("remix lost")

        args = self.args("0", 42)
        args.match_level = True
        with self.assertRaises(generation.UnknownTaskOutcome):
            self.run_generate(args, wait=wait)
        doc = self.outcome()
        self.assertEqual([r["status"] for r in doc["requests"]], ["done", "unknown"])
        self.assertFalse(generation.outcome_terminal(doc))

    def test_unconfirmed_overflow_message_cannot_trigger_next_fill(self):
        def failure(*args):
            raise RuntimeError("dub_timing_overflow connection lost")

        with self.assertRaises(generation.UnknownTaskOutcome):
            self.run_generate(self.args("0", 42), wait=failure)
        self.assertEqual(len(self.requests), 1)

    def test_receipt_failure_before_post_restores_previous_engine_and_keeps_files(self):
        self.previous_engine = "previous-engine"
        paths = list(self.work.glob("*.json")) + [self.root / "L0.wav", self.root / "L2.wav"]
        before = {path: path.read_bytes() for path in paths}
        original_save = generation.GenerationOutcome.save
        failed = []

        def fail_engine_checkpoint_once(outcome):
            if "previous_engine" in outcome.doc and not failed:
                failed.append(True)
                raise OSError("engine checkpoint publication failed")
            original_save(outcome)

        with patch.object(generation.GenerationOutcome, "save", fail_engine_checkpoint_once):
            with self.assertRaisesRegex(OSError, "engine checkpoint publication failed"):
                self.run_generate(self.args("0", 42))
        self.assertEqual(self.engine_requests, ["omnivoice", "previous-engine"])
        self.assertEqual(self.requests, [])
        self.assertEqual({path: path.read_bytes() for path in paths}, before)
        doc = self.outcome()
        self.assertTrue(generation.outcome_terminal(doc))
        self.assertFalse(doc["success"])
        self.assertEqual(doc["requests"], [])


class TaskEventTests(unittest.TestCase):
    def test_checkpoint_retries_only_file_publication_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            ticket = generation.GenerationOutcome.prepare(work)
            outcome = generation.GenerationOutcome(work, ticket)
            original_replace = Path.replace
            attempts = []

            def briefly_locked(path, target):
                attempts.append(target)
                if len(attempts) < 3:
                    raise PermissionError("brief sharing violation")
                return original_replace(path, target)

            with patch.object(Path, "replace", briefly_locked), patch.object(client.time, "sleep") as sleep:
                outcome.save()
            self.assertEqual(len(attempts), 3)
            self.assertEqual(sleep.call_count, 2)
            outcome.doc.update(phase="finished")
            with (
                patch.object(Path, "replace", side_effect=PermissionError("still locked")) as replace,
                patch.object(client.time, "sleep"),
            ):
                with self.assertRaises(PermissionError):
                    outcome.save()
            self.assertEqual(replace.call_count, 4)
            with self.assertRaises(generation.UnknownTaskOutcome):
                generation.require_settled_generation(work)  # Old nonterminal receipt remains authoritative.

    def test_explicit_errors_are_runtime_compatible_terminal_evidence(self):
        for kind in ["error", "cancelled"]:
            event = {"type": kind, "error": "failure"}
            response = Mock()
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            with (
                patch.object(client.requests, "get", return_value=response),
                patch.object(client, "sse", return_value=iter([(None, event)])),
            ):
                with self.assertRaises(client.BackendTaskError) as caught:
                    client.wait_task("task", {"done"})
            self.assertIsInstance(caught.exception, RuntimeError)
            self.assertEqual(caught.exception.event, event)
            self.assertEqual(str(caught.exception), f"task task {kind}: {json.dumps(event)}")

    def test_stream_eof_is_not_terminal_evidence(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with (
            patch.object(client.requests, "get", return_value=response),
            patch.object(client, "sse", return_value=iter([])),
        ):
            with self.assertRaises(RuntimeError) as caught:
                client.wait_task("task", {"done"})
        self.assertNotIsInstance(caught.exception, client.BackendTaskError)


if __name__ == "__main__":
    unittest.main()
