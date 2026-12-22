"""The runner acts on what a tool reports, not on how its messages are worded,
and shared JSON files are replaced in one step."""

import contextlib
import io
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing import core
from dubbing.jobs import job_state, job_tools, preparation
from dubbing.rendering import client, lengths, part_setup, renderer


class SaveJsonTests(unittest.TestCase):
    def test_failed_write_keeps_the_previous_file_and_leaves_no_temporary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "state.json"
            core.save_json(path, {"stage": "qa"})
            with self.assertRaises(TypeError):
                core.save_json(path, {"stage": object()})
            self.assertEqual(core.load_json(path), {"stage": "qa"})
            self.assertEqual([p.name for p in path.parent.iterdir()], ["state.json"])

    def test_swap_is_retried_while_a_reader_holds_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "nested" / "job.json"
            replace, attempts = pathlib.Path.replace, []

            def busy_once(self, target):
                attempts.append(target)
                if len(attempts) == 1:
                    raise PermissionError("held by a reader")
                return replace(self, target)

            with patch.object(pathlib.Path, "replace", busy_once), patch.object(core.time, "sleep"):
                core.save_json(path, {"slug": "sample", "title": "día"})
            self.assertEqual(len(attempts), 2)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"slug": "sample", "title": "día"})


class ReportResultTests(unittest.TestCase):
    def test_reports_only_when_the_runner_asks_and_merges_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "step.result.json"
            with patch.dict(core.os.environ, {core.RESULT_ENV: ""}):
                core.report_result(output="ignored")
            self.assertFalse(path.exists())
            with patch.dict(core.os.environ, {core.RESULT_ENV: str(path)}):
                core.report_result(output="sample.mp4")
                core.report_result(parts={"sample-01": {"restored": 1}})
            self.assertEqual(core.load_json(path), {"output": "sample.mp4", "parts": {"sample-01": {"restored": 1}}})

    def test_first_atomic_overflow_reports_the_backend_line_without_inventing_duration(self):
        render = object.__new__(renderer.PartRender)
        render.args = types.SimpleNamespace(name="sample-01", overflow=0.3)
        render.lines = [{"start": 1.0, "end": 2.0, "text": "Bring it here."}]
        with (
            patch.object(lengths, "fit_rows", return_value=[{"i": 0, "flag": "", "speech": None}]),
            patch.object(renderer, "report_result") as report,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with self.assertRaises(SystemExit):
                render._report_overflow({"segment": 0})
        report.assert_called_once_with(overflow=[], timing_overflow={"i": 0, "start": 1.0, "text": "Bring it here."})

        with (
            patch.object(lengths, "fit_rows", return_value=[]),
            patch.object(renderer, "report_result") as report,
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            render._report_overflow({"segment": 0, "speech_s": 2.34, "room_s": 1.1})
        self.assertEqual(report.call_args.kwargs["timing_overflow"]["speech"], 2.34)
        self.assertEqual(report.call_args.kwargs["timing_overflow"]["room"], 1.1)


class ToolTests(unittest.TestCase):
    def run_tool(self, root, body):
        child = [sys.executable, "-c", f"import sys; sys.path.insert(0, 'scripts'); from dubbing import core; {body}"]
        with patch.object(core, "WORK", root), contextlib.redirect_stdout(io.StringIO()):
            return job_tools.tool({"slug": "sample"}, "step", child, "step")

    def test_returns_the_report_and_drops_an_earlier_attempts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            ok, out, result = self.run_tool(root, "print('-> misleading.mp4'); core.report_result(output='real.mp4')")
            self.assertTrue(ok)
            self.assertIn("misleading", out)
            self.assertEqual(result, {"output": "real.mp4"})
            ok, _, result = self.run_tool(root, "raise SystemExit(3)")
            self.assertFalse(ok)
            self.assertEqual(result, {})


class PrepareStepTests(unittest.TestCase):
    def prepare(self, tool_result):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp)
            job = {"slug": "sample", "voices": ["actor"]}
            part = {"name": "sample-01", "file": "sample-01.mp4"}
            with (
                patch.object(core, "WORK", work),
                patch.object(job_state, "save_job"),
                patch.object(job_tools, "tool", return_value=tool_result),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                step = preparation.prepare_step(job, [part])
            return step, core.load_json(work / "sample-01" / "script.json"), job

    def test_reported_silence_leaves_the_part_original(self):
        step, script, job = self.prepare((False, "transcribe error", {"no_speech": True}))
        self.assertEqual(step, "busy")
        self.assertEqual(script, {"lines": []})
        self.assertNotIn("problems", job)

    def test_the_wording_alone_is_a_failed_prep(self):
        step, script, job = self.prepare((False, "Transcription produced no segments", {}))
        self.assertEqual(step, "failed")
        self.assertIsNone(script)
        self.assertIn("prep sample-01 failed", job["problems"][0])


class PrepReportTests(unittest.TestCase):
    def prep(self, event):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            video = root / "sample-01.mp4"
            video.write_bytes(b"video")
            reported = root / "prep.result.json"
            requests = MagicMock()
            requests.post.return_value.json.return_value = {"job_id": "job", "task_id": "task"}
            args = types.SimpleNamespace(
                video=str(video), subtitles_only=False, source="ja", target="en", segment_refs=False, speakers=None
            )
            with (
                patch.object(core, "WORK", root / "work"),
                patch.object(part_setup, "requests", requests),
                patch.object(client, "wait_task"),
                patch.object(part_setup, "require_shared_media"),
                patch.object(part_setup, "separate"),
                patch.object(client, "ensure_diarizer"),
                patch.object(client, "sse", return_value=iter([("error", event)])),
                patch.object(part_setup.backend, "mark_prep") as marked,
                patch.dict(core.os.environ, {core.RESULT_ENV: str(reported)}),
                contextlib.redirect_stdout(io.StringIO()),
                self.assertRaises(RuntimeError),
            ):
                part_setup.cmd_prep(args)
            marked.assert_called_once()  # a prep that fails may have loaded its models all the same
            return core.load_json(reported, {})

    def test_silent_part_is_reported_and_other_failures_are_not(self):
        silent = {"detail": "Transcription produced no segments. The audio may be silent.", "retryable": True}
        self.assertEqual(self.prep(silent), {"no_speech": True})
        # A chunk failure carries a code and its own recovery message: a real failure.
        self.assertEqual(self.prep({**silent, "code": "asr_chunk_failed"}), {})
        self.assertEqual(self.prep({"detail": "model missing"}), {})


if __name__ == "__main__":
    unittest.main()
