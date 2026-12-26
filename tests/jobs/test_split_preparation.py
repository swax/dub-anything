"""Preparing the parts a split has finished while it still encodes the rest."""

import contextlib
import io
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

from dubbing import core
from dubbing.jobs import job_state, job_tools, preparation

FIRST = {"name": "sample-01", "file": "sample-01.mp4", "start": 0, "end": 180}
SECOND = {"name": "sample-02", "file": "sample-02.mp4", "start": 180, "end": 360}


class SplitRun:
    """A split that finishes one more part each time the runner looks at it."""

    def __init__(self, folder, polls):
        self.folder, self.polls, self.stopped = folder, list(polls), False

    def running(self):
        if not self.polls:
            return False
        core.save_json(self.folder / core.PARTIAL_SPLIT, {"parts": self.polls.pop(0)})
        return True

    def finish(self):
        (self.folder / core.PARTIAL_SPLIT).unlink(missing_ok=True)
        core.save_json(self.folder / "parts.json", {"parts": [FIRST, SECOND]})
        return True, "", {}

    def stop(self):
        self.stopped = True


class SplitPreparationTests(unittest.TestCase):
    def setUp(self):
        self.work = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.work / "split"
        self.folder.mkdir()
        self.job = {"slug": "sample", "video": "sample.mp4", "split": {"minutes": 3, "whole": []}, "signs": True}
        self.enterContext(patch.object(core, "WORK", self.work))
        self.enterContext(patch.object(preparation, "split_dir", return_value=self.folder))
        self.enterContext(patch.object(job_state, "split_dir", return_value=self.folder))
        self.enterContext(patch.object(job_state, "save_job"))
        self.enterContext(patch.object(preparation.time, "sleep"))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def split(self, run, steps=("busy",) * 9, paused=False):
        with (
            patch.object(job_tools, "ToolRun", return_value=run),
            patch.object(job_tools, "pause_requested", return_value=paused),
            patch.object(preparation, "prepare_step", side_effect=steps) as prepare,
        ):
            result = preparation.split(self.job)
        return result, [([p["name"] for p in call.args[1]], call.kwargs) for call in prepare.call_args_list]

    def prepared(self, name):
        (self.work / name).mkdir()
        (self.work / name / "segments.json").write_text("{}", encoding="utf-8")

    def test_finished_parts_are_prepared_without_reading_the_picture(self):
        result, steps = self.split(SplitRun(self.folder, [[], [FIRST], [FIRST, SECOND]]))
        self.assertTrue(result)
        self.assertEqual(steps, [(["sample-01"], {"signs": False}), (["sample-01", "sample-02"], {"signs": False})])

    def test_a_failed_part_is_left_to_the_ordinary_loop(self):
        result, steps = self.split(SplitRun(self.folder, [[FIRST], [FIRST], [FIRST, SECOND]]), ["failed"])
        self.assertTrue(result)
        self.assertEqual(len(steps), 1)

    def test_a_requested_pause_lets_the_split_end_without_new_steps(self):
        result, steps = self.split(SplitRun(self.folder, [[FIRST], [FIRST, SECOND]]), paused=True)
        self.assertTrue(result)
        self.assertEqual(steps, [])

    def test_stopping_the_runner_stops_the_split(self):
        run = SplitRun(self.folder, [[FIRST]])
        with self.assertRaises(KeyboardInterrupt):
            self.split(run, [KeyboardInterrupt()])
        self.assertTrue(run.stopped)

    def test_new_cuts_never_take_over_a_part_prepared_with_the_old_ones(self):
        core.save_json(self.folder / core.PARTIAL_SPLIT, {"parts": [{**FIRST, "end": 171}]})
        self.prepared("sample-01")
        result, steps = self.split(SplitRun(self.folder, [[FIRST]]))
        self.assertFalse(result)
        self.assertEqual(steps, [])
        self.assertIn("the cuts changed", self.job["problems"][0])
        self.assertFalse((self.folder / "parts.json").exists())

    def test_a_restarted_split_keeps_parts_prepared_with_the_same_cuts(self):
        core.save_json(self.folder / core.PARTIAL_SPLIT, {"parts": [FIRST]})
        self.prepared("sample-01")
        result, steps = self.split(SplitRun(self.folder, [[FIRST]]))
        self.assertTrue(result)
        self.assertEqual(len(steps), 1)

    def test_drafted_parts_get_their_second_opinions_while_the_rest_encodes(self):
        self.prepared("sample-01")
        (self.work / "sample-01" / "draft.json").write_text("{}", encoding="utf-8")
        with (
            patch.object(job_tools, "SECOND_RUN", {}) as running,
            patch.object(preparation, "logs_dir", return_value=self.folder),
            patch.object(preparation.subprocess, "Popen") as start,
        ):
            start.return_value.poll.return_value = None
            self.split(SplitRun(self.folder, [[FIRST], [FIRST, SECOND]]))
            running["sample"][2].close()
        start.assert_called_once()
        self.assertEqual(start.call_args.args[0][-2:], ["second", "sample-01"])

    def test_signs_wait_until_the_split_is_over(self):
        self.prepared("sample-01")
        (self.work / "sample-01" / "draft.json").write_text("{}", encoding="utf-8")
        with patch.object(job_tools, "tool", return_value=(True, "", {})) as tool:
            self.assertEqual(preparation.prepare_step(self.job, [FIRST], signs=False), "done")
            tool.assert_not_called()
            self.assertEqual(preparation.prepare_step(self.job, [FIRST]), "busy")
            tool.assert_called_once()


if __name__ == "__main__":
    unittest.main()
