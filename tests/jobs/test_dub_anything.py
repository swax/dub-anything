"""Direct job creation, checkpoint pauses, and resumed watcher failures."""

import contextlib
import io
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing.jobs import cli as dub_anything
from dubbing import core
from dubbing.jobs import (
    commands,
    delivery,
    directed_script,
    fingerprints,
    job_state,
    job_tools,
    preparation,
    progress,
    reporting,
    scheduler,
)
from dubbing.runtime import backend


class TextEvidenceTests(unittest.TestCase):
    def test_cli_preserves_text_modes_and_routes_caption_reading(self):
        for flag, mode, signs, extra in (
            (None, False, False, None),
            ("--captions", True, False, []),
            ("--subtitles", "open", False, ["--open"]),
            ("--auto-text", "auto", True, ["--auto"]),
        ):
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                source = root / "sample.mp4"
                source.touch()
                work = root / "work"
                folder = work / "jobs" / "sample" / "parts" / "01"
                folder.mkdir(parents=True)
                (folder / "segments.json").write_text('{"job_id": "sample"}', encoding="utf-8")
                (root / "separator.json").write_text("{}", encoding="utf-8")
                argv = ["dub_anything.py", "new", str(source)] + ([flag] if flag else [])
                with (
                    patch.object(core, "WORK", work),
                    patch.object(sys, "argv", argv),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    with self.assertRaises(SystemExit) as stopped:
                        dub_anything.main()
                    self.assertEqual(stopped.exception.code, 0)
                    job = job_state.load_job("sample")
                    self.assertEqual(job["captions"], mode)
                    self.assertEqual(job["signs"], signs)
                    with (
                        patch.object(job_state, "job_dir_of", return_value=root),
                        patch.object(job_tools, "tool", return_value=(True, "", {})) as tool,
                    ):
                        self.assertEqual(preparation.prepare_step(job, [{"name": "sample-01"}]), "busy")
                    command = tool.call_args.args[2]
                    if extra is None:
                        self.assertEqual(command[1:3], ["scripts/audio.py", "draft"])
                    else:
                        self.assertEqual(command, job_tools.SUBS + ["sample-01"] + extra)


class OriginalAudioTextTests(unittest.TestCase):
    def test_original_audio_caption_listen_notes_reach_the_report(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "WORK", pathlib.Path(tmp)):
            core.save_json(
                core.part_dir("sample-01") / "script.json",
                {
                    "lines": [],
                    "captions": [{"start": 2, "end": 3, "text": "Hello.", "listen": "Check the speaker."}],
                },
            )
            job = {"slug": "sample", "title": "Sample", "voices": ["actor"], "default": "actor"}
            core.job_dir("sample").mkdir(parents=True)
            report = reporting.report(job, [{"name": "sample-01", "start": 60, "end": 70}], quiet=True)
            text = report.read_text(encoding="utf-8")
            self.assertIn('0:01:02.0 "Hello.": Check the speaker.', text)
            self.assertIn("Left in the original (not dubbed): 0:01:00.0-0:01:10.0", text)
            self.assertNotIn("Nothing flagged.", text)

    def test_report_names_the_lines_that_stop_long_before_the_actor(self):
        texts = ["The boat.", "The boat leaves at nine.", "Hurry up!"]
        lines = [{"start": i * 5, "end": i * 5 + 4, "voice": "anna", "text": t} for i, t in enumerate(texts)]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(core, "WORK", pathlib.Path(tmp)),
            patch.object(reporting, "load_voices", return_value={}),
            patch.object(reporting, "line_id", side_effect=lambda line, voices: line["text"]),
            patch.object(reporting, "take_wav", side_effect=lambda job_id, line, tgt: pathlib.Path(__file__)),
            patch.object(reporting, "actor_ends", return_value=[3.0, 3.5, None]),
            patch.object(reporting, "speech_length", side_effect=[1.8, 3.4]),
        ):
            part = core.part_dir("sample-01")
            core.save_json(part / "script.json", {"lines": lines})
            core.save_json(part / "segments.json", {"job_id": "x"})
            core.save_json(part / "state.json", {"stage": "final"})
            core.job_dir("sample").mkdir(parents=True)
            job = {"slug": "sample", "title": "Sample", "voices": ["actor"], "default": "actor"}
            report = reporting.report(job, [{"name": "sample-01", "start": 60, "end": 80}], quiet=True)
            text = report.read_text(encoding="utf-8")
        self.assertIn("1 stop 0.9 s or more before the actor does.", text)
        self.assertIn('  - 0:01:00.0 "The boat." (1.2 s)', text)
        self.assertNotIn("leaves at nine", text)

    def test_film_times_never_show_sixty_seconds(self):
        shown = [job_state.film_time(t) for t in (0, 59.94, 59.96, 3599.96, 3725.25)]
        self.assertEqual(shown, ["0:00:00.0", "0:00:59.9", "0:01:00.0", "1:00:00.0", "1:02:05.2"])

    def test_report_includes_the_published_videos_hash(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "WORK", pathlib.Path(tmp)):
            core.job_dir("sample").mkdir(parents=True)
            job = {
                "slug": "sample",
                "title": "Sample",
                "voices": ["actor"],
                "default": "actor",
                "delivered": {
                    "path": "working-copy.mkv",
                    "at": "today",
                    "published": {
                        "path": "library/Sample (dubbed).mkv",
                        "files": [
                            {"path": "library/Sample (dubbed).en.srt", "sha256": "sidecar-hash"},
                            {"path": "library/Sample (dubbed).mkv", "sha256": "video-hash"},
                        ],
                    },
                },
            }
            report = reporting.report(job, [], quiet=True).read_text(encoding="utf-8")
            self.assertIn("Delivered: `library/Sample (dubbed).mkv`", report)
            self.assertIn("SHA-256: `video-hash`", report)
            self.assertNotIn("sidecar-hash", report)

    @contextlib.contextmanager
    def scans(self, *names, signs=True):
        """A drafted job, and the runs of media.py signs started on it (a mock)."""
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(core, "WORK", pathlib.Path(tmp)) as work,
            patch.object(job_tools, "SIGNS_RUN", {}),
            patch.object(job_tools, "ToolRun") as run,
            patch.object(job_state, "save_job"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            for name in names:
                core.save_json(work / name / "script.json", {"lines": []})
            job = {"slug": "sample", "signs": signs}
            yield lambda: preparation.signs(job, [{"name": name} for name in names]), run, work, job

    def test_text_is_scanned_beside_the_renders(self):
        with self.scans("sample-01", "sample-02") as (step, run, work, _):
            core.save_json(work / "sample-01" / "signs.json", {})
            self.assertEqual(step(), "busy")
            self.assertEqual(run.call_args.args[2], job_tools.SIGNS + ["sample"])
            run.return_value.running.return_value = True
            self.assertEqual(step(), "busy")
            run.return_value.running.return_value = False
            core.save_json(work / "sample-02" / "signs.json", {})
            self.assertEqual([step(), step()], ["done", "done"])
            run.assert_called_once()
            run.return_value.finish.assert_called_once()

    def test_a_scan_that_leaves_parts_unread_is_a_problem_until_they_are_read(self):
        with self.scans("sample-01", "sample-02") as (step, run, work, job):
            step()
            run.return_value.running.return_value = False
            core.save_json(work / "sample-01" / "signs.json", {})
            self.assertEqual([step(), step()], ["failed", "failed"])
            self.assertEqual(len(job["problems"]), 1)
            self.assertIn("failed on sample-02 ", job["problems"][0])
            run.assert_called_once()  # not tried over and over
            core.save_json(work / "sample-02" / "signs.json", {})  # by hand, or --none
            self.assertEqual(step(), "done")

    def test_text_waits_for_the_last_draft(self):
        with self.scans("sample-01") as (step, run, work, _):
            (work / "sample-01" / "script.json").unlink()
            self.assertEqual(step(), "done")
            run.assert_not_called()
            core.save_json(work / "sample-01" / "draft.json", {})
            self.assertEqual(step(), "busy")

    def test_a_run_without_watch_waits_for_the_scan(self):
        steps = ["busy", "busy", "done"]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(core, "WORK", pathlib.Path(tmp)),
            patch.object(job_state, "load_job", return_value={"slug": "sample", "voices": []}),
            patch.object(job_state, "save_job"),
            patch.object(backend, "ensure", return_value=True),
            patch.object(preparation, "split", return_value=True),
            patch.object(job_state, "parts", return_value=[{"name": "sample-01"}]),
            patch.object(preparation, "second"),
            patch.object(preparation, "signs", side_effect=lambda job, ps: steps.pop(0)),
            patch.object(preparation, "prepare_step", return_value="done"),
            patch.object(job_tools, "SIGNS_RUN", {"sample": Mock()}) as runs,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(scheduler.cmd_run(types.SimpleNamespace(slug="sample", watch=False)), 0)
            self.assertEqual(runs["sample"].process.wait.call_count, 2)

    def test_original_audio_is_not_a_text_scan_completion_exemption(self):
        for scanned in (False, True):
            with self.subTest(scanned=scanned), tempfile.TemporaryDirectory() as tmp:
                work = pathlib.Path(tmp)
                part = {"name": "sample-01", "file": "opening.mp4"}
                folder = work / part["name"]
                folder.mkdir()
                (folder / "script.json").write_text('{"lines": []}', encoding="utf-8")
                if scanned:
                    (folder / "signs.json").write_text('{"candidates": []}', encoding="utf-8")
                job = {"slug": "sample", "voices": ["actor"], "signs": True, "delivered": {"path": "out.mkv"}}
                with (
                    patch.object(core, "WORK", work),
                    patch.object(job_state, "load_job", return_value=job),
                    patch.object(job_state, "save_job"),
                    patch.object(backend, "ensure", return_value=True),
                    patch.object(preparation, "split", return_value=True),
                    patch.object(job_state, "parts", return_value=[part]),
                    patch.object(preparation, "second"),
                    patch.object(preparation, "variant", return_value=part["name"]),
                    patch.object(progress, "advance", return_value="final"),
                    patch.object(preparation, "prepare_step", return_value="done"),
                    patch.object(preparation, "signs", return_value="done"),
                    patch.object(delivery, "deliver_job", return_value=True) as deliver_mock,
                    patch.object(reporting, "report", return_value=work / "report.md"),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(scheduler.cmd_run(types.SimpleNamespace(slug="sample", watch=False)), 0)
                self.assertEqual(deliver_mock.call_count, int(scanned))

    def test_text_scan_remains_optional_when_not_requested(self):
        with self.scans("sample-01", signs=False) as (step, run, *_):
            self.assertEqual(step(), "done")
            run.assert_not_called()


class DeliveryHoldTests(unittest.TestCase):
    def run_final_job(self, work, marker, watch=False, out=None):
        part = {"name": "sample-01", "file": "opening.mp4"}
        folder = work / part["name"]
        folder.mkdir(exist_ok=True)
        (folder / "script.json").write_text('{"lines": []}', encoding="utf-8")
        job = {"slug": "sample", "voices": ["actor"], "signs": False, "delivered": {"path": "out.mkv"}}
        out = out or io.StringIO()
        with (
            patch.object(core, "WORK", work),
            patch.object(job_state, "hold_file", return_value=marker),
            patch.object(job_state, "load_job", return_value=job),
            patch.object(job_state, "save_job"),
            patch.object(backend, "ensure", return_value=True),
            patch.object(preparation, "split", return_value=True),
            patch.object(job_state, "parts", return_value=[part]),
            patch.object(preparation, "second"),
            patch.object(preparation, "variant", return_value=part["name"]),
            patch.object(progress, "advance", return_value="final"),
            patch.object(preparation, "prepare_step", return_value="done"),
            patch.object(delivery, "deliver_job", return_value=True) as deliver_mock,
            patch.object(reporting, "report", return_value=work / "report.md"),
            contextlib.redirect_stdout(out),
        ):
            result = scheduler.cmd_run(types.SimpleNamespace(slug="sample", watch=watch))
        return result, deliver_mock.call_count, out.getvalue()

    def test_a_hold_is_announced_again_once_a_part_rendered_again_is_final(self):
        class Stop(Exception):
            pass

        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 5:
                raise Stop

        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp)
            marker = work / "delivery-hold"
            marker.write_text("auditing signs", encoding="utf-8")
            out = io.StringIO()
            # Final, final, a part rendering again after its script changed, final, final.
            with (
                patch.object(fingerprints, "finished", side_effect=lambda p, v: len(sleeps) != 2),
                patch.object(job_tools.time, "sleep", side_effect=sleep),
                self.assertRaises(Stop),
            ):
                self.run_final_job(work, marker, watch=True, out=out)
        self.assertEqual(out.getvalue().count("delivery held (auditing signs)"), 2)

    def test_held_job_is_not_delivered_until_released(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp)
            marker = work / "delivery-hold"
            job = {"slug": "sample"}
            with (
                patch.object(job_state, "hold_file", return_value=marker),
                patch.object(job_state, "load_job", return_value=job),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                commands.cmd_hold(types.SimpleNamespace(slug="sample", reason="auditing signs", release=False))
                self.assertEqual(job_state.held(job), "auditing signs")
            result, delivered, log = self.run_final_job(work, marker)
            self.assertEqual((result, delivered), (0, 0))
            self.assertIn("delivery held (auditing signs)", log)
            with (
                patch.object(job_state, "hold_file", return_value=marker),
                patch.object(job_state, "load_job", return_value=job),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                commands.cmd_hold(types.SimpleNamespace(slug="sample", reason=None, release=True))
                self.assertIsNone(job_state.held(job))
            result, delivered, _ = self.run_final_job(work, marker)
            self.assertEqual((result, delivered), (0, 1))

    def test_unheld_job_delivers_as_before(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp)
            result, delivered, log = self.run_final_job(work, work / "delivery-hold")
            self.assertEqual((result, delivered), (0, 1))
            self.assertNotIn("delivery held", log)


class RewrittenPartTests(unittest.TestCase):
    def test_a_part_rewritten_while_it_renders_waits_for_its_ready_mark(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp)
            script = work / "sample-01" / "script.json"
            line = {"start": 0, "end": 1, "voice": "anna", "text": "Hi."}
            core.save_json(script, {"lines": [line], "ready": True})
            core.save_json(work / "sample-01" / "draft.json", {})
            job = {"slug": "sample", "voices": ["actor"], "signs": False}
            steps, out = [], io.StringIO()

            def advance(job, name):
                steps.append(name)
                if len(steps) == 2:  # the director rewrites it, which takes the mark off
                    core.save_json(script, {"lines": [{**line, "text": "Hello."}]})
                return "busy" if len(steps) < 9 else "final"

            with (
                patch.object(core, "WORK", work),
                patch.object(job_state, "load_job", return_value=job),
                patch.object(job_state, "save_job"),
                patch.object(backend, "ensure", return_value=True),
                patch.object(preparation, "split", return_value=True),
                patch.object(job_state, "parts", return_value=[{"name": "sample-01"}]),
                patch.object(preparation, "second"),
                patch.object(preparation, "variant", return_value="sample-01"),
                patch.object(progress, "advance", side_effect=advance),
                patch.object(preparation, "prepare_step", return_value="done"),
                contextlib.redirect_stdout(out),
            ):
                self.assertEqual(scheduler.cmd_run(types.SimpleNamespace(slug="sample", watch=False)), 0)
        self.assertEqual(len(steps), 2)
        self.assertIn("sample-01: its script changed and isn't ready", out.getvalue())
        self.assertIn("scripts not ready: sample-01", out.getvalue())


class SecondOpinionTests(unittest.TestCase):
    def test_parts_left_original_get_no_second_opinions(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp)
            ps = []
            for name, lines in (("sample-01", "[]"), ("sample-02", '[{"start": 0, "end": 1}]'), ("sample-03", None)):
                folder = work / name
                folder.mkdir()
                (folder / "draft.json").write_text('{"lines": []}', encoding="utf-8")
                if lines is not None:
                    (folder / "script.json").write_text('{"lines": %s}' % lines, encoding="utf-8")
                ps.append({"name": name})
            job = {"slug": "sample", "second": []}
            with (
                patch.object(core, "WORK", work),
                patch.object(job_state, "job_dir", return_value=work),
                patch.object(job_tools, "SECOND_RUN", {}),
                patch.object(job_tools.subprocess, "Popen") as launch,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                preparation.second(job, ps)
                launch.assert_called_once()
                self.assertEqual(launch.call_args.args[0][len(job_tools.SECOND) :], ["sample-02", "sample-03"])
                job_tools.SECOND_RUN["sample"][2].close()


class PauseCheckpointTests(unittest.TestCase):
    def test_blocked_run_records_completed_background_checks_before_unlocking(self):
        old = {"slug": "sample"}
        latest = {**old, "second": ["sample-01"], "problems": ["a timing rejection"]}
        process, log = Mock(returncode=0), Mock()
        process.poll.return_value = 0
        args = types.SimpleNamespace(slug="sample", watch=True)
        with (
            patch.object(job_state, "load_job", side_effect=(old, latest)),
            patch.object(job_state, "only_run", return_value=contextlib.nullcontext()),
            patch.object(scheduler, "run_job", return_value=2),
            patch.object(job_tools, "SECOND_RUN", {"sample": (process, ["sample-02"], log)}) as pending,
            patch.object(job_state, "save_job") as save,
        ):
            self.assertEqual(scheduler.cmd_run(args), 2)
            self.assertFalse(pending)
        save.assert_called_once_with(
            {"slug": "sample", "second": ["sample-01", "sample-02"], "problems": latest["problems"]}
        )
        log.close.assert_called_once()
        process.wait.assert_not_called()

    def test_pause_waits_for_background_checks_and_skips_the_next_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = pathlib.Path(tmp) / "pause"
            marker.touch()
            background = Mock()
            with (
                patch.dict(job_tools.os.environ, {"DUB_PAUSE_FILE": str(marker)}),
                patch.object(job_tools, "SECOND_RUN", {"sample": (background, [])}),
                patch.object(job_tools.subprocess, "Popen") as launch,
            ):
                with self.assertRaises(SystemExit) as stopped:
                    job_tools.tool({"slug": "sample"}, "next step", [], "next")
                self.assertEqual(stopped.exception.code, 75)
                background.wait.assert_called_once()
                launch.assert_not_called()

    def test_direct_dubs_have_no_pause_marker(self):
        with patch.dict(job_tools.os.environ, {"DUB_PAUSE_FILE": ""}):
            job_tools.pause_checkpoint()


class ReadyPreflightTests(unittest.TestCase):
    def test_reference_prefix_choices_must_be_boolean(self):
        for value in ("false", 0, None):
            with self.subTest(value=value):
                problems = directed_script.ready_problems({"lines": [], "render": {"ref_prefix": value}})
                self.assertIn("render.ref_prefix must be true or false", problems)
                problems = directed_script.ready_problems({"lines": [self.line(ref_prefix=value)]})
                self.assertIn("lines[0].ref_prefix must be true or false", problems)
        self.assertEqual(
            directed_script.ready_problems({"lines": [self.line(ref_prefix=True)], "render": {"ref_prefix": False}}), []
        )

    def line(self, **changes):
        return {"start": 0, "end": 1.2, "voice": "speaker_a", "text": "Good morning.", **changes}

    def test_subtitle_spelling_only_changes_delivery(self):
        original = {"lines": [self.line(text="Hi, Kay.")]}
        shown = {"lines": [self.line(text="Hi, Kay.", subtitle="Hi, K.")]}
        self.assertEqual(fingerprints.script_sha(original), fingerprints.script_sha(shown))
        with patch.object(job_state, "load_script", side_effect=[original, shown]):
            parts = [{"name": "sample-01"}]
            job = {"voices": []}
            self.assertNotEqual(fingerprints.delivery_sha(job, parts), fingerprints.delivery_sha(job, parts))
        self.assertEqual(directed_script.derived_script(shown, "american")["lines"], shown["lines"])
        shown["lines"][0]["text_us"] = "Hello there."
        alternate = directed_script.derived_script(shown, "american")["lines"][0]
        self.assertNotIn("subtitle", alternate)
        self.assertEqual(alternate["text"], "Hello there.")
        self.assertEqual(shown["lines"][0]["subtitle"], "Hi, K.")

    def test_subtitle_override_must_be_nonblank_text(self):
        for value in (None, 4, [], "   "):
            with self.subTest(value=value):
                errors = directed_script.ready_problems({"lines": [self.line(subtitle=value)]})
                self.assertIn("lines[0].subtitle must be nonblank text", errors)

    def test_checked_actor_endpoint_is_validated_before_queueing(self):
        for value in (-1, 0, 1.3, float("nan"), float("inf"), "1", True):
            with self.subTest(value=value):
                problems = directed_script.ready_problems({"lines": [self.line(actor_end=value)]}, {"speaker_a": {}})
                self.assertIn("actor_end", "\n".join(problems))
        self.assertEqual(directed_script.ready_problems({"lines": [self.line(actor_end=1.1)]}, {"speaker_a": {}}), [])

    def test_invalid_structure_times_text_and_voice_are_reported(self):
        for script, error in (
            ([], "script must be an object"),
            ({}, "lines must be a list"),
            ({"lines": {}}, "lines must be a list"),
            ({"lines": [None]}, "lines[0] must be an object"),
            ({"lines": [self.line(start=-1)]}, "0 <= start < end"),
            ({"lines": [self.line(end=0)]}, "0 <= start < end"),
            ({"lines": [self.line(end=float("nan"))]}, "end must be a finite number"),
            ({"lines": [self.line(start=float("inf"))]}, "start must be a finite number"),
            ({"lines": [self.line(start=True)]}, "start must be a finite number"),
            ({"lines": [self.line(end="2")]}, "end must be a finite number"),
            ({"lines": [self.line(end=10**400)]}, "end must be a finite number"),
            ({"lines": [self.line(text=" \n")]}, "text must be nonblank text"),
            ({"lines": [self.line(text=None)]}, "text must be text"),
            ({"lines": [self.line(voice="unknown")]}, "voice must name a key"),
            ({"lines": [self.line(voice=[])]}, "voice must name a key"),
            ({"lines": [], "captions": ["bad"]}, "captions[0] must be an object"),
            ({"lines": [], "captions": [{"start": 0, "end": 1}]}, "captions[0].text must be text"),
            ({"lines": [], "captions": [{"start": 0, "end": 1, "text": None}]}, "captions[0].text must be text"),
            ({"lines": [], "render": []}, "render must be an object"),
            ({"lines": [self.line(attenuate=3)]}, "unknown field lines[0].attenuate"),
            ({"lines": [], "caption": []}, "unknown field caption"),
            ({"lines": [], "render": {"fil": True}}, "unknown field render.fil"),
            ({"lines": [], "room_tone": [{"start": 0, "end": 1}]}, "room_tone can only be []"),
            ({"lines": [self.line(effect="sounds muffled")]}, "effect must be one of"),
            ({"lines": [self.line(attenuate_db="3")]}, "attenuate_db must be a number"),
            ({"lines": [self.line(take="second")]}, "take must be a number"),
        ):
            with self.subTest(script=script):
                self.assertIn(error, "\n".join(directed_script.ready_problems(script, {"speaker_a": {}})))

    def test_valid_original_and_overlapping_subtitle_scripts(self):
        self.assertEqual(directed_script.ready_problems({"lines": []}, {}), [])
        full = self.line(effect="pa", take=2, attenuate_db=2.5, note="low", listen="who?", emo_alpha=0.4)
        script = {
            "lines": [full],
            "notes": "a remark",
            "ready": True,
            "rows": "a b",
            "room_tone": [],
            "render": {"voice": "actor"},
        }
        self.assertEqual(directed_script.ready_problems(script, {"speaker_a": {}}), [])
        # Subtitle jobs do not need a cast. Captions may overlap spoken lines.
        line = {"start": 0, "end": 2, "text": "Good morning."}
        script = {"lines": [line], "captions": [{**line, "start": 1}]}
        self.assertEqual(directed_script.ready_problems(script), [])
        # A source-only caption can deliberately omit its translated cue.
        script["captions"][0]["text"] = ""
        self.assertEqual(directed_script.ready_problems(script), [])
        self.assertEqual(directed_script.ready_problems({"lines": [line, line]}), [])

    def test_repeated_dialogue_needs_distinct_take_ids_in_each_requested_voice(self):
        cast = {"speaker_a": {}}
        lines = [self.line(), self.line(start=3, end=4, text_us="Different wording.")]
        script = {"lines": lines}
        self.assertIn("actor lines[1] shares a take ID with lines[0]", directed_script.ready_problems(script, cast)[0])
        self.assertEqual(directed_script.ready_problems(script, cast, american=True, actor=False), [])
        lines[1]["take"] = 2
        self.assertEqual(directed_script.ready_problems(script, cast, american=True), [])
        lines[1].pop("take")
        lines[1]["text_us"] = lines[0]["text"]
        lines[1]["text"] = "Different wording."
        self.assertIn(
            "american lines[1] shares a take ID with lines[0]",
            directed_script.ready_problems(script, cast, american=True)[0],
        )

    def test_american_override_is_checked_when_it_will_be_spoken(self):
        script = {"lines": [self.line(text_us=" ")]}
        self.assertEqual(directed_script.ready_problems(script, {"speaker_a": {}}), [])
        self.assertIn(
            "text_us must be nonblank text",
            "\n".join(directed_script.ready_problems(script, {"speaker_a": {}}, american=True)),
        )

    def test_timed_subtitle_layout_requires_finite_bounds_and_picture_fraction(self):
        entry = {"start": 1, "end": 3, "top": 0.19}
        for value, error in (
            ({}, "subtitle_layout must be a list"),
            ([None], "subtitle_layout[0] must be an object"),
            ([{**entry, "start": -1}], "0 <= start < end"),
            ([{**entry, "end": 1}], "0 <= start < end"),
            ([{**entry, "end": float("inf")}], "end must be a finite number"),
            ([{**entry, "start": True}], "start must be a finite number"),
            ([{**entry, "top": float("nan")}], ".top must be a finite picture-height fraction"),
            ([{**entry, "top": 10**400}], ".top must be a finite picture-height fraction"),
            ([{**entry, "top": True}], ".top must be a finite picture-height fraction"),
            ([{**entry, "top": -0.1}], ".top must be a finite picture-height fraction"),
            ([{**entry, "top": 1.1}], ".top must be a finite picture-height fraction"),
            ([{**entry, "left": True}], "0 <= left < right <= 1"),
            ([{**entry, "left": 0.7, "right": 0.6}], "0 <= left < right <= 1"),
            ([{**entry, "right": float("nan")}], "0 <= left < right <= 1"),
        ):
            with self.subTest(value=value):
                self.assertIn(error, "\n".join(directed_script.ready_problems({"lines": [], "subtitle_layout": value})))
        for top in (0, 0.19, 1):
            self.assertEqual(
                directed_script.ready_problems({"lines": [], "subtitle_layout": [{**entry, "top": top}]}), []
            )

    def test_a_sign_that_cannot_be_drawn_is_found_before_the_part_is_ready(self):
        sign = {"start": 1, "end": 3, "text": "Closed today", "box": [0.2, 0.1, 0.6, 0.3]}
        self.assertEqual(directed_script.ready_problems({"lines": [], "signs": [sign]}), [])
        for bad, error in (
            ({**sign, "box": [200, 100, 600, 300]}, "signs[0].box must be"),
            ({**sign, "place": "beside"}, "signs[0].place must be one of"),
            ({**sign, "end": float("inf")}, "signs[0].end must be a finite number"),
        ):
            with self.subTest(error=error):
                self.assertIn(error, "\n".join(directed_script.ready_problems({"lines": [], "signs": [bad]})))
        self.assertEqual(directed_script.ready_problems({"lines": [], "signs": {}}), ["signs must be a list"])

    def test_ready_distinguishes_parts_01_and_101(self):
        with tempfile.TemporaryDirectory() as tmp:
            parts = [{"name": "sample-01"}, {"name": "sample-101"}]
            paths = [pathlib.Path(tmp) / p["name"] / "script.json" for p in parts]
            for path in paths:
                core.save_json(path, {"lines": [self.line()]})
            with (
                patch.object(core, "WORK", pathlib.Path(tmp)),
                patch.object(job_state, "load_job", return_value={"voices": []}),
                patch.object(job_state, "parts", return_value=parts),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                for number, expected in [(1, [True, False]), (101, [True, True])]:
                    commands.cmd_ready(types.SimpleNamespace(slug="sample", parts=[number]))
                    self.assertEqual([core.load_json(p).get("ready", False) for p in paths], expected)

    def test_invalid_sign_placement_is_a_validation_error(self):
        sign = {"start": 0, "end": 1, "text": "Exit", "box": [0, 0, 1, 1], "place": []}
        errors = directed_script.ready_problems({"lines": [], "signs": [sign]})
        self.assertIn("signs[0].place", errors[0])

    def test_ready_batch_does_not_write_until_every_script_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            scripts = [{"lines": [self.line()]}, {"lines": [self.line(end=0)]}]
            parts = [{"name": "sample-01"}, {"name": "sample-02"}]
            for part, script in zip(parts, scripts):
                folder = root / part["name"]
                folder.mkdir()
                (folder / "script.json").write_text(json.dumps(script), encoding="utf-8")
            (root / "voices.json").write_text('{"speaker_a": {}}', encoding="utf-8")
            with (
                patch.object(core, "WORK", root),
                patch.object(job_state, "load_job", return_value={"voices": ["actor"]}),
                patch.object(job_state, "parts", return_value=parts),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                args = types.SimpleNamespace(slug="sample", parts=[1, 2])
                with self.assertRaisesRegex(SystemExit, "sample-02: cannot mark ready"):
                    commands.cmd_ready(args)
                self.assertNotIn("ready", json.loads((root / "sample-01/script.json").read_text(encoding="utf-8")))
                scripts[1]["lines"][0]["end"] = 1.2
                (root / "sample-02/script.json").write_text(json.dumps(scripts[1]), encoding="utf-8")
                commands.cmd_ready(args)
            for part in parts:
                self.assertTrue(json.loads((root / part["name"] / "script.json").read_text(encoding="utf-8"))["ready"])

    def test_subtitle_job_needs_no_registry_and_bad_json_is_actionable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            folder = root / "sample-01"
            folder.mkdir()
            path = folder / "script.json"
            path.write_text('{"lines": [', encoding="utf-8")
            with (
                patch.object(core, "WORK", root),
                patch.object(job_state, "load_job", return_value={"voices": []}),
                patch.object(job_state, "parts", return_value=[{"name": "sample-01"}]),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                args = types.SimpleNamespace(slug="sample", parts=[1])
                with self.assertRaisesRegex(SystemExit, "part 1: invalid script.json"):
                    commands.cmd_ready(args)
                script = {"lines": [{"start": 0, "end": 2, "text": "Good morning."}]}
                path.write_text(json.dumps(script), encoding="utf-8")
                commands.cmd_ready(args)
            self.assertTrue(json.loads(path.read_text(encoding="utf-8"))["ready"])


class StatusTests(unittest.TestCase):
    def test_changed_script_does_not_report_an_old_final_or_its_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            part = {"name": "sample-01", "start": 0}
            work = root / part["name"]
            work.mkdir()
            script = {"lines": [{"start": 0, "end": 2, "text": "Good morning."}], "ready": True}
            with patch.object(core, "WORK", root):
                made_from = {"script": fingerprints.script_sha(script), "cast": fingerprints.cast_sha(script)}
            state = {**made_from, "stage": "final", "round": 1}
            (work / "state.json").write_text(json.dumps(state), encoding="utf-8")
            (work / "reroll-left.json").write_text('[{"id": "old"}]', encoding="utf-8")

            def status():
                (work / "script.json").write_text(json.dumps(script), encoding="utf-8")
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    commands.cmd_status(types.SimpleNamespace(slug="sample"))
                return output.getvalue()

            with (
                patch.object(core, "WORK", root),
                patch.object(job_state, "parts", return_value=[part]),
                patch.object(fingerprints, "finished", return_value=True),
                patch.object(job_state, "job_dir_of", return_value=None),
                patch.object(
                    job_state,
                    "load_job",
                    return_value={"slug": "sample", "source": "sample.mp4", "langs": ["ja", "en"], "voices": ["actor"]},
                ),
            ):
                self.assertIn("actor: final r1 (1 flagged)", status())
                script["signs"] = [{"start": 0, "end": 2, "text": "Station"}]
                self.assertIn("actor: final r1 (1 flagged)", status())
                script["lines"][0]["text"] = "Good morning, everyone."
                changed = status()
                self.assertIn("actor: script changed; render pending", changed)
                self.assertNotIn("final", changed)
                self.assertNotIn("flagged", changed)


class WatchBlockTests(unittest.TestCase):
    def run_changed_block(self, before, after, known=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            part = {"name": "sample-01"}
            path = root / part["name"] / "state.json"
            path.parent.mkdir()
            path.write_text(json.dumps(before), encoding="utf-8")

            def advance(job, name):
                path.write_text(json.dumps(after), encoding="utf-8")
                return "blocked"

            with (
                patch.object(core, "WORK", root),
                patch.object(job_state, "load_job", return_value={"slug": "sample", "voices": ["actor"]}),
                patch.object(backend, "ensure", return_value=True),
                patch.object(preparation, "split", return_value=True),
                patch.object(job_state, "parts", return_value=[part]),
                patch.object(job_state, "save_job"),
                patch.object(preparation, "second"),
                patch.object(job_state, "ready", return_value=True),
                patch.object(job_state, "original_only", return_value=False),
                patch.object(job_state, "drafted", return_value=True),
                patch.object(preparation, "variant", return_value=part["name"]),
                patch.object(progress, "advance", side_effect=advance),
                patch.object(preparation, "prepare_step", return_value="idle"),
                patch.object(fingerprints, "finished", return_value=False),
                patch.object(reporting, "report") as report,
                patch.object(job_tools.time, "sleep", side_effect=AssertionError("watcher waited on a new block")),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                args = types.SimpleNamespace(slug="sample", watch=True)
                if known:
                    with self.assertRaisesRegex(AssertionError, "watcher waited on a new block"):
                        scheduler.cmd_run(args)
                    report.assert_not_called()
                else:
                    result = scheduler.cmd_run(args)
                    report.assert_called_once()
                    self.assertEqual(result, 2)

    def run_two_parts(self, states, prepare=("idle",)):
        """Watch two ready parts whose advance() answers come from `states` (per part,
        in order; the last one repeats). Returns (exit code, the parts advanced, in order)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            ps = [{"name": "sample-01"}, {"name": "sample-02"}]
            for p in ps:
                (root / p["name"]).mkdir()
            queues = {name: list(answers) for name, answers in states.items()}
            calls, steps = [], list(prepare)

            def advance(job, name):
                calls.append(name)
                answer = queues[name].pop(0) if len(queues[name]) > 1 else queues[name][0]
                state = {"script": "v1", "problem": "lines don't fit: L01"} if answer == "blocked" else {}
                (root / name / "state.json").write_text(json.dumps(state), encoding="utf-8")
                return answer

            with (
                patch.object(core, "WORK", root),
                patch.object(job_state, "load_job", return_value={"slug": "sample", "voices": ["actor"]}),
                patch.object(backend, "ensure", return_value=True),
                patch.object(preparation, "split", return_value=True),
                patch.object(job_state, "parts", return_value=ps),
                patch.object(job_state, "save_job"),
                patch.object(preparation, "second"),
                patch.object(job_state, "ready", return_value=True),
                patch.object(job_state, "original_only", return_value=False),
                patch.object(job_state, "drafted", return_value=True),
                patch.object(preparation, "variant", side_effect=lambda job, p, voice: p["name"]),
                patch.object(progress, "advance", side_effect=advance),
                patch.object(
                    preparation,
                    "prepare_step",
                    side_effect=lambda job, ps: steps.pop(0) if len(steps) > 1 else steps[0],
                ),
                patch.object(fingerprints, "finished", return_value=False),
                patch.object(reporting, "report"),
                patch.object(job_tools.time, "sleep", side_effect=AssertionError("watcher idled")),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                return scheduler.cmd_run(types.SimpleNamespace(slug="sample", watch=True)), calls

    def test_a_block_does_not_stop_other_parts_from_rendering(self):
        # Part 1 blocks in the first pass. Part 2 has nothing to do yet (its script is marked
        # ready a moment later): its render only starts in the second pass, and must still run.
        result, calls = self.run_two_parts(
            {"sample-01": ["blocked"], "sample-02": ["final", "busy", "final"]}, prepare=("busy", "idle")
        )
        self.assertEqual(result, 2)
        self.assertEqual(calls.count("sample-02"), 4)  # idle, its render step, final, and the pass that stops

    def run_with_a_missing_draft(self, prepared="busy"):
        """Run three parts, the last without a draft. Returns (exit code, the steps in order)."""
        drafts, steps = {"sample-01", "sample-02"}, []

        def advance(job, name):
            steps.append(name)
            return "busy" if steps.count(name) == 1 else "final"

        def prepare(job, ps):
            if len(drafts) == len(ps):
                return "done"
            steps.append("draft")
            drafts.add("sample-03")
            return prepared

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(core, "WORK", pathlib.Path(tmp)),
            patch.object(job_state, "load_job", return_value={"slug": "sample", "voices": ["actor"]}),
            patch.object(backend, "ensure", return_value=True),
            patch.object(preparation, "split", return_value=True),
            patch.object(job_state, "parts", return_value=[{"name": f"sample-0{n}"} for n in (1, 2, 3)]),
            patch.object(job_state, "save_job"),
            patch.object(preparation, "second", side_effect=lambda job, ps: steps.append("second")),
            patch.object(job_state, "ready", side_effect=lambda p: p["name"] != "sample-03"),
            patch.object(job_state, "original_only", return_value=False),
            patch.object(job_state, "drafted", side_effect=lambda p: p["name"] in drafts),
            patch.object(preparation, "variant", side_effect=lambda job, p, voice: p["name"]),
            patch.object(progress, "advance", side_effect=advance),
            patch.object(fingerprints, "finished", return_value=False),
            patch.object(preparation, "prepare_step", side_effect=prepare),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            return scheduler.cmd_run(types.SimpleNamespace(slug="sample", watch=False)), steps

    def test_missing_drafts_come_before_the_second_render(self):
        result, steps = self.run_with_a_missing_draft()
        self.assertEqual(result, 0)
        work = [s for s in steps if s != "second"]
        self.assertEqual(work[:5], ["sample-01", "sample-01", "draft", "sample-02", "sample-02"])
        # The second recognisers follow the new draft at once, not after the other renders.
        self.assertEqual(steps[steps.index("draft") + 1], "second")

    def test_a_failed_draft_stops_the_run_before_more_renders(self):
        result, steps = self.run_with_a_missing_draft(prepared="failed")
        self.assertEqual(result, 2)
        self.assertNotIn("sample-02", steps)

    def test_a_failed_scan_stops_the_watch_once_nothing_else_is_left(self):
        with patch.object(preparation, "signs", return_value="failed"):
            result, calls = self.run_two_parts(
                {"sample-01": ["final"], "sample-02": ["busy", "final"]}, prepare=("busy", "idle")
            )
        self.assertEqual(result, 2)
        self.assertEqual(calls.count("sample-02"), 4)  # its render, the preparation, and the pass that stops

    def test_a_block_does_not_stop_preparation(self):
        result, calls = self.run_two_parts(
            {"sample-01": ["blocked"], "sample-02": ["final"]}, prepare=("busy", "busy", "idle")
        )
        self.assertEqual(result, 2)
        self.assertEqual(calls.count("sample-01"), 3)  # one pass per prepare step, and the one that stops

    def test_a_block_fixed_while_others_work_does_not_stop_the_watch(self):
        # Blocked in the first pass; the director fixes it while part 2 renders. The watcher
        # then has nothing blocked and idles (here: the sleep it must reach) instead of exiting 2.
        with self.assertRaisesRegex(AssertionError, "watcher idled"):
            self.run_two_parts({"sample-01": ["blocked", "final"], "sample-02": ["busy", "final"]})

    def test_changed_failure_on_previously_blocked_part_stops_watch(self):
        self.run_changed_block(
            {"script": "old", "problem": "lines don't fit: L01"},
            {"script": "old", "problem": "lines don't fit: L05"},
        )

    def test_same_failure_after_script_change_stops_watch(self):
        self.run_changed_block(
            {"script": "old", "problem": "lines don't fit: L01"},
            {"script": "new", "problem": "lines don't fit: L01"},
        )

    def test_unchanged_known_block_keeps_waiting(self):
        state = {"script": "old", "problem": "lines don't fit: L01"}
        self.run_changed_block(state, state, known=True)
