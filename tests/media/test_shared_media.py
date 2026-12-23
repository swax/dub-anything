"""Parts are separated once, by audio.py separate, and a second voice shares them.

VoiceStudio uploads a part without separating it; prep separates it with
Roformer and attaches the stems. The American voice forks the part's job, so
its media are hard links to the actor job's: stems must only ever be replaced,
never rewritten. After prep, the runner unloads the backend's models instead of
restarting it, unless that leaves memory held.
"""

import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.audio import separate
from dubbing import core
from dubbing.jobs import fingerprints, job_state, job_tools, preparation, progress
from dubbing.rendering import client, part_setup
from dubbing.runtime import backend, gpu


class StemSwapTests(unittest.TestCase):
    def test_a_new_stem_replaces_a_hard_linked_one_without_writing_through_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "actor").mkdir()
            (root / "american").mkdir()
            (root / "actor" / "vocals.wav").write_bytes(b"shared")
            os.link(root / "actor" / "vocals.wav", root / "american" / "vocals.wav")
            new = root / "separated.wav"
            new.write_bytes(b"re-separated")

            separate.swap_in(new, root / "american" / "vocals.wav")

            self.assertEqual((root / "american" / "vocals.wav").read_bytes(), b"re-separated")
            self.assertEqual((root / "actor" / "vocals.wav").read_bytes(), b"shared")
            self.assertFalse(new.exists())
            self.assertEqual(sorted(p.name for p in (root / "american").iterdir()), ["vocals.wav"])

    def test_restore_without_htdemucs_stems_keeps_the_roformer_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = pathlib.Path(tmp)
            for name in ("vocals.wav", "no_vocals.wav"):
                (job / name).write_bytes(b"roformer")
            (job / "separator.json").write_text('{"model": "m"}', encoding="utf-8")
            with patch.object(separate, "job_dir", return_value=job), contextlib.redirect_stdout(io.StringIO()):
                separate.restore("sample-01")
            self.assertTrue((job / "separator.json").exists())
            self.assertEqual((job / "vocals.wav").read_bytes(), b"roformer")


class SeparateCommandTests(unittest.TestCase):
    def test_prep_and_the_runner_launch_the_same_separator(self):
        self.assertEqual(job_tools.SEPARATE, gpu.separate_command())
        self.assertEqual(job_tools.SEPARATE[-3:], ["python", "scripts/audio.py", "separate"])


def openapi(upload_fields, *routes):
    """A backend's OpenAPI document, as far as prep reads it."""
    body = {"content": {"multipart/form-data": {"schema": {"$ref": "#/components/schemas/Upload"}}}}
    paths = {"/dub/upload": {"post": {"requestBody": body}}, **{route: {"post": {}} for route in routes}}
    return {"paths": paths, "components": {"schemas": {"Upload": {"properties": dict.fromkeys(upload_fields, {})}}}}


class BackendCapabilityTests(unittest.TestCase):
    STEMS, FORK = "/dub/stems/{job_id}", "/dub/fork/{job_id}"

    def test_a_backend_with_all_three_has_no_gaps(self):
        spec = openapi(["video", "job_id", "external_stems"], self.STEMS, self.FORK)
        self.assertEqual(part_setup.shared_media_gaps(spec), [])

    def test_an_upload_that_would_separate_anyway_is_a_gap(self):
        # A checkout from before the flag: it would ignore the field and run htdemucs.
        spec = openapi(["video", "job_id", "separate"], self.STEMS, self.FORK)
        self.assertEqual(part_setup.shared_media_gaps(spec), ["upload for external stems"])

    def test_a_backend_without_the_forks_routes_names_each(self):
        self.assertEqual(part_setup.shared_media_gaps(openapi(["external_stems"], self.STEMS)), ["fork jobs"])
        self.assertEqual(part_setup.shared_media_gaps({}), ["upload for external stems", "attach stems", "fork jobs"])

    def test_prep_refuses_a_backend_with_a_gap_and_trusts_one_it_cannot_ask(self):
        answer = MagicMock()
        answer.json.return_value = openapi(["external_stems"], self.STEMS)
        with patch.object(client, "backend_get", return_value=answer), self.assertRaises(SystemExit) as refused:
            part_setup.require_shared_media()
        self.assertIn("can't fork jobs", str(refused.exception))
        with patch.object(client, "backend_get", side_effect=part_setup.requests.ConnectionError("down")):
            part_setup.require_shared_media()  # the upload reports its own failure

    def test_prep_uploads_for_its_own_stems_and_attaches_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            video = root / "sample-01.mp4"
            video.write_bytes(b"video")
            requests = MagicMock()
            requests.post.return_value.json.return_value = {"job_id": "sample-01", "task_id": "task"}
            args = types.SimpleNamespace(
                video=str(video), subtitles_only=False, source="ja", target="en", segment_refs=False, speakers=None
            )
            with (
                patch.object(core, "WORK", root / "work"),
                patch.object(part_setup, "requests", requests),
                patch.object(client, "wait_task"),
                patch.object(part_setup, "require_shared_media"),
                patch.object(part_setup.subprocess, "run") as separator,
                patch.object(client, "ensure_diarizer"),
                patch.object(client, "sse", return_value=iter([("error", {"detail": "stop here"})])),
                patch.object(part_setup.backend, "mark_prep"),
                contextlib.redirect_stdout(io.StringIO()),
                self.assertRaises(RuntimeError),
            ):
                part_setup.cmd_prep(args)

            upload, attach = requests.post.call_args_list[:2]
            self.assertTrue(upload.args[0].endswith("/dub/upload"), upload.args[0])
            self.assertEqual(upload.kwargs["data"]["external_stems"], "true")
            self.assertNotIn("separate", upload.kwargs["data"])
            self.assertEqual(separator.call_args.args[0][-3:], ["sample-01", "--job", "sample-01"])
            self.assertTrue(attach.args[0].endswith("/dub/stems/sample-01"), attach.args[0])
            self.assertEqual(attach.kwargs["json"], {"vocals": "vocals.wav", "no_vocals": "no_vocals.wav"})


class ForkTests(unittest.TestCase):
    def test_another_voice_forks_the_parts_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            work, jobs = root / "work", root / "dub_jobs"
            base = work / "probe-01"
            base.mkdir(parents=True)
            doc = {"job_id": "probe-01", "video": "p.mp4", "source_lang": "zh", "target_lang": "en", "segments": [1]}
            (base / "segments.json").write_text(json.dumps(doc), encoding="utf-8")
            (base / "zh.srt").write_text("1\n", encoding="utf-8")
            (jobs / "probe-01").mkdir(parents=True)
            (jobs / "probe-01" / "separator.json").write_text('{"model": "m"}', encoding="utf-8")
            requests = MagicMock()

            def forked(url, json, timeout):
                (jobs / json["job_id"]).mkdir()
                return MagicMock(ok=True)

            requests.post.side_effect = forked
            with (
                patch.object(core, "WORK", work),
                patch.object(core, "JOBS", jobs),
                patch.object(part_setup, "requests", requests),
                patch.object(part_setup, "require_shared_media"),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                part_setup.cmd_prep(types.SimpleNamespace(video=str(root / "probe-01.us.mp4"), subtitles_only=False))

            url, body = requests.post.call_args.args[0], requests.post.call_args.kwargs["json"]
            self.assertTrue(url.endswith("/dub/fork/probe-01"), url)
            self.assertEqual(body, {"job_id": "probe-01-us"})
            variant = core.load_json(work / "probe-01.us" / "segments.json")
            self.assertEqual(variant, {**doc, "job_id": "probe-01-us"})
            self.assertTrue((work / "probe-01.us" / "zh.srt").exists())
            self.assertTrue((jobs / "probe-01-us" / "separator.json").exists())

    def test_a_fork_takes_the_next_number_when_the_backend_still_knows_the_id(self):
        # Cleanup deletes a job's folder; the backend's history keeps its id.
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            work, jobs = root / "work", root / "dub_jobs"
            (work / "again-01").mkdir(parents=True)
            doc = {"job_id": "again-01", "video": "p.mp4", "source_lang": "ja", "target_lang": "en", "segments": [1]}
            (work / "again-01" / "segments.json").write_text(json.dumps(doc), encoding="utf-8")
            (jobs / "again-01").mkdir(parents=True)
            requests = MagicMock()

            def forked(url, json, timeout):
                if json["job_id"] in ("again-01-us", "again-01-us-2"):
                    return MagicMock(ok=False, status_code=409)
                (jobs / json["job_id"]).mkdir()
                return MagicMock(ok=True, status_code=200)

            requests.post.side_effect = forked
            with (
                patch.object(core, "WORK", work),
                patch.object(core, "JOBS", jobs),
                patch.object(part_setup, "requests", requests),
                patch.object(part_setup, "require_shared_media"),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                part_setup.fork("again-01.us")

            asked = [call.kwargs["json"]["job_id"] for call in requests.post.call_args_list]
            self.assertEqual(asked, ["again-01-us", "again-01-us-2", "again-01-us-3"])
            self.assertEqual(core.load_json(work / "again-01.us" / "segments.json")["job_id"], "again-01-us-3")

    def test_a_fork_the_backend_keeps_refusing_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            work, jobs = root / "work", root / "dub_jobs"
            (work / "refused-01").mkdir(parents=True)
            doc = {"job_id": "refused-01", "source_lang": "ja", "target_lang": "en", "segments": [1]}
            (work / "refused-01" / "segments.json").write_text(json.dumps(doc), encoding="utf-8")
            jobs.mkdir()
            requests = MagicMock()
            requests.post.return_value = MagicMock(ok=False, status_code=409, text="This job ID is already in use.")
            with (
                patch.object(core, "WORK", work),
                patch.object(core, "JOBS", jobs),
                patch.object(part_setup, "requests", requests),
                patch.object(part_setup, "require_shared_media"),
                self.assertRaises(RuntimeError) as refused,
            ):
                part_setup.fork("refused-01.us")
            self.assertIn("409", str(refused.exception))
            self.assertEqual(requests.post.call_count, 21)

    def test_the_runner_forks_rather_than_uploading_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp)
            (work / "sample-01").mkdir()
            script = {"lines": [{"start": 0, "end": 1, "voice": "a", "text": "Hi."}]}
            (work / "sample-01" / "script.json").write_text(json.dumps(script), encoding="utf-8")
            part = {"name": "sample-01", "file": str(work / "sample-01.mp4")}
            jobs = {"sample-01": work / "vs-actor", "sample-01.us": work / "vs-american"}
            for folder in jobs.values():
                folder.mkdir()
                (folder / "separator.json").write_text("{}", encoding="utf-8")

            def tool(job, label, command, logname):
                (work / "sample-01.us" / "segments.json").write_text("{}", encoding="utf-8")
                return True, "", {}

            with (
                patch.object(core, "WORK", work),
                patch.object(job_tools, "tool", side_effect=tool) as ran,
                patch.object(job_state, "job_dir_of", side_effect=jobs.get),
            ):
                self.assertEqual(preparation.variant({"slug": "sample"}, part, "american"), "sample-01.us")
            self.assertEqual(ran.call_args.args[2][1:], ["scripts/dub.py", "fork", "sample-01.us"])
            self.assertFalse((work / "sample-01.us.mp4").exists(), "no copy of the video to upload")

    def test_a_variant_uploaded_before_forks_without_stems_waits_for_the_director(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp)
            for name in ("sample-01", "sample-01.us"):
                (work / name).mkdir()
            script = {"lines": [{"start": 0, "end": 1, "voice": "a", "text": "Hi."}]}
            (work / "sample-01" / "script.json").write_text(json.dumps(script), encoding="utf-8")
            (work / "sample-01.us" / "segments.json").write_text("{}", encoding="utf-8")
            (work / "vs-actor").mkdir()
            (work / "vs-actor" / "separator.json").write_text("{}", encoding="utf-8")
            (work / "vs-american").mkdir()
            jobs = {"sample-01": work / "vs-actor", "sample-01.us": work / "vs-american"}
            with (
                patch.object(core, "WORK", work),
                patch.object(job_state, "job_dir_of", side_effect=jobs.get),
                patch.object(job_state, "problem") as problem,
                patch.object(job_tools, "tool") as ran,
            ):
                self.assertIsNone(
                    preparation.variant({"slug": "sample"}, {"name": "sample-01", "file": "p.mp4"}, "american")
                )
            ran.assert_not_called()
            self.assertIn("fork sample-01 again", problem.call_args.args[1])


class UnloadTests(unittest.TestCase):
    def unload(self, answer):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(answer).encode()
        with patch("urllib.request.urlopen", return_value=response) as urlopen:
            result = backend.unload()
        self.assertIn("unload_model=true", urlopen.call_args.args[0].full_url)
        return result

    def test_an_unload_that_hands_the_memory_back_is_enough(self):
        # Measured: after prep, an unload left 0.78 GB reserved, the same after four preps.
        self.assertTrue(self.unload({"flushed": True, "vram_reserved": 0.78}))

    def test_memory_still_held_or_no_answer_calls_for_a_restart(self):
        self.assertFalse(self.unload({"flushed": True, "vram_reserved": 3.2}))
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            self.assertFalse(backend.unload())

    def marked(self, tmp, pid=4242):
        """A prep's mark, left while backend process `pid` was the one running."""
        mark = pathlib.Path(tmp) / "work" / "backend.prep-loaded"
        with patch.object(backend, "PREP_MARK", mark), patch.object(backend, "listening_pid", return_value=pid):
            backend.mark_prep()
        return mark

    def test_a_render_restarts_only_when_unloading_is_not_enough(self):
        for unloaded, restarts in ((True, 0), (False, 1)):
            with (
                self.subTest(unloaded=unloaded),
                tempfile.TemporaryDirectory() as tmp,
                patch.object(backend, "PREP_MARK", self.marked(tmp)) as mark,
                patch.object(backend, "listening_pid", return_value=4242),
                patch.object(backend, "unload", return_value=unloaded) as unload,
                patch.object(backend, "restart", return_value=True) as restart,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertTrue(backend.release_prep())
                self.assertEqual(restart.call_count, restarts)
                self.assertFalse(mark.exists())
                self.assertTrue(backend.release_prep())  # nothing of a prep's is left: no second unload
                self.assertEqual(unload.call_count, 1)

    def test_the_mark_is_for_every_job_and_for_the_backend_that_was_running(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(backend, "PREP_MARK", self.marked(tmp)),
            patch.object(backend, "unload", return_value=True) as unload,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            # Another job's render sees it: the mark is a file, not a note in one runner.
            with patch.object(backend, "listening_pid", return_value=4242):
                self.assertTrue(backend.prep_loaded())
            # A backend started since holds nothing of that prep's.
            with patch.object(backend, "listening_pid", return_value=5555):
                self.assertFalse(backend.prep_loaded())
                self.assertTrue(backend.release_prep())
            unload.assert_not_called()

    def test_a_backend_that_will_not_come_back_keeps_the_mark(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(backend, "PREP_MARK", self.marked(tmp)) as mark,
            patch.object(backend, "listening_pid", return_value=4242),
            patch.object(backend, "unload", return_value=False),
            patch.object(backend, "restart", return_value=False),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertFalse(backend.release_prep())
            self.assertTrue(mark.exists())


class SharedBackendTests(unittest.TestCase):
    """Jobs share one backend: taking it away waits for whoever is using the GPU."""

    def command(self, *argv):
        with (
            patch.object(sys, "argv", ["backend.py", *argv]),
            patch.object(backend.gpulock, "hold_gpu") as hold,
            patch.object(backend, "stop") as stop,
            patch.object(backend, "start", return_value=True),
            patch.object(backend, "unload", return_value=True),
            self.assertRaises(SystemExit) if argv[0] != "stop" else contextlib.nullcontext(),
        ):
            backend.main()
        return hold, stop

    def test_stop_restart_and_unload_wait_for_the_gpu(self):
        for cmd in ("stop", "restart", "unload"):
            hold, _ = self.command(cmd)
            hold.assert_called_once_with("backend.py")

    def test_now_does_not_wait_and_start_never_does(self):
        hold, stop = self.command("restart", "--now")
        hold.assert_not_called()
        stop.assert_called_once()
        self.assertFalse(self.command("start")[0].called)

    def test_a_render_out_of_memory_restarts_the_backend_as_a_step_that_waits(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp) / "work"
            part = work / "sample-01"
            part.mkdir(parents=True)
            core.save_json(part / "script.json", {"lines": [{"start": 0, "end": 1, "voice": "a", "text": "x"}]})
            steps = []

            def tool(job, label, cmd, logname):
                steps.append(cmd[1:3])
                return (False, "CUDA out of memory", {}) if "generate" in cmd else (True, "", {})

            with (
                patch.object(core, "WORK", work),
                patch.object(job_tools, "tool", side_effect=tool),
                patch.object(fingerprints, "cast_sha", return_value="cast"),
                patch.object(backend, "restart") as direct,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(progress.advance({"slug": "sample"}, "sample-01"), "busy")
            self.assertEqual(steps, [["scripts/dub.py", "generate"], ["scripts/backend.py", "restart"]])
            direct.assert_not_called()


class OneRunTests(unittest.TestCase):
    def test_a_job_has_one_run_at_a_time(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "WORK", pathlib.Path(tmp) / "work"):
            with job_state.only_run("sample", "run --watch"):
                # A second process: the lock is the operating system's, held per open file.
                code = (
                    "import sys, pathlib; sys.path.insert(0, sys.argv[1]); from dubbing import core; from dubbing.jobs import job_state as r\n"
                    "core.WORK = pathlib.Path(sys.argv[2])\n"
                    "with r.only_run('sample'): pass"
                )
                scripts = str(core.HERE)
                second = __import__("subprocess").run(
                    [sys.executable, "-c", code, scripts, str(pathlib.Path(tmp) / "work")],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(second.returncode, 0)
                self.assertIn("another dub_anything.py is working on this job", second.stderr)
                self.assertIn("run --watch", second.stderr)
            with job_state.only_run("sample"):  # released with the first: the next run starts
                pass


if __name__ == "__main__":
    unittest.main()
