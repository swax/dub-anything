"""Directing a box from here: running its scripts, and sending changed rows for it to check.

The box is a local shell here, so these need bash and coreutils (Linux, macOS, or
Git for Windows' usr/bin on PATH)."""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.cloud import remote, sync, transfer

# On Windows, bash can be WSL's launcher in System32. Git's sh is bash too.
BASH = "sh" if os.name == "nt" else "bash"


class LocalBox(transfer.Box):
    """Runs each script in a local shell."""

    def command(self, script, attempt=0):
        return [BASH, "-c", script]


class CommandTests(unittest.TestCase):
    def run_on(self, *args, code=0):
        with (
            patch.object(sys, "argv", ["cloud.py on", "-F", "config", *args]),
            patch.object(remote, "Box", LocalBox),
            patch.object(
                remote.Box, "run", return_value=subprocess.CompletedProcess([], code, b"", b"no route")
            ) as run,
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            try:
                remote.main()
                ended = None
            except SystemExit as stop:
                ended = stop.code
        return run.call_args.args[0], ended, out.getvalue()

    @unittest.skipUnless(shutil.which(BASH), "needs bash")
    def test_arguments_arrive_as_they_were_given(self):
        command, ended, _ = self.run_on("scripts/cast.py", "voices", "--text", "it's おはよう", "--ready", code=2)
        self.assertEqual(ended, 2)
        self.assertTrue(command.startswith("cd /workspace/dub-anything && source ~/.bashrc && vendor/VoiceStudio/"))
        said = subprocess.run([BASH, "-c", "printf '%s|' " + command.split("scripts/cast.py ")[1]], capture_output=True)
        self.assertEqual(said.stdout.decode("utf-8"), "voices|--text|it's おはよう|--ready|")

    def test_detached_names_its_log(self):
        command, ended, out = self.run_on("--detach", "scripts/qa.py", "watch", "sample")
        self.assertIsNone(ended)
        self.assertRegex(out, r"/workspace/qa-\d{6}\.log")
        self.assertIn("setsid -f nohup bash -c", command)
        _, ended, _ = self.run_on("--detach", "scripts/qa.py", "watch", "sample", code=255)
        self.assertEqual(ended, "no route")


@unittest.skipUnless(shutil.which(BASH) and shutil.which("sha256sum") and shutil.which("tar"), "needs bash")
class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.here, self.repo = Path(tmp.name) / "here", Path(tmp.name) / "box"
        self.job = self.repo / "work" / "jobs" / "sample"
        (self.job / "parts" / "05").mkdir(parents=True)
        self.write("cast.txt", "anna")
        self.write("parts/05/script.txt", "1 2 anna | ねえ | Say!")
        for p in (patch.object(remote, "REPO", self.repo.as_posix()), patch.object(sync, "Box", LocalBox)):
            p.start()
            self.addCleanup(p.stop)

    def write(self, name, text, folder=None):
        path = (folder or self.here) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def there(self, name):
        return (self.job / name).read_text(encoding="utf-8")

    def sync(self, *args, code=0):
        out = io.StringIO()
        with (
            patch.object(sys, "argv", ["cloud.py sync", "sample", "-F", "config", "--folder", str(self.here), *args]),
            patch.object(sync, "check", return_value=code) as check,
            contextlib.redirect_stdout(out),
            self.assertRaises(SystemExit) as stop,
        ):
            sync.main()
        return stop.exception.code, out.getvalue(), [call.args[1:3] for call in check.call_args_list]

    def test_only_what_changed_is_sent_and_checked(self):
        code, out, checked = self.sync(code=2)
        self.assertEqual((code, checked), (2, [("sample", ["05"])]))
        self.assertIn("sent cast.txt, parts/05/script.txt", out)
        self.assertIn("voices build <cast.txt> on the box (--replace", out)
        self.assertEqual(self.there("parts/05/script.txt"), "1 2 anna | ねえ | Say!")
        self.assertFalse((self.job / ".incoming").exists())

        code, out, checked = self.sync()
        self.assertEqual((code, checked), (0, []))
        self.assertIn("sent nothing", out)

        self.write("parts/06/script.txt", "1 2 anna | ねえ | Hey!")
        self.assertEqual(self.sync("--no-check")[2], [])
        self.assertEqual(self.there("parts/06/script.txt"), "1 2 anna | ねえ | Hey!")

    def test_rows_changed_on_the_box_are_not_replaced(self):
        self.sync()
        self.write("parts/05/script.txt", "theirs", self.job)
        self.write("cast.txt", "anna and ben")
        code, _, checked = self.sync()
        self.assertIn("nothing sent: changed on the box since the last sync: parts/05/script.txt", code)
        self.assertEqual((checked, self.there("cast.txt")), ([], "anna"))
        self.assertEqual(self.there("parts/05/script.txt"), "theirs")
        self.sync("--force")
        self.assertEqual(self.there("parts/05/script.txt"), "1 2 anna | ねえ | Say!")
        self.assertEqual(self.there("cast.txt"), "anna and ben")

    def test_a_word_spelled_otherwise_checks_the_parts_that_have_it(self):
        self.write("parts/06/script.txt", "1 2 anna | ねえ | Hey, Miné!")
        self.write("parts/07/script.txt", "1 2 anna | ねえ | Mine, Anneke.")
        self.sync()
        self.write("say.txt", "Miné | Mee-nay\nAnneke | Ah-neh-keh\n")
        _, out, checked = self.sync()
        self.assertIn("sent say.txt", out)
        self.assertEqual(checked, [("sample", ["06", "07"])])
        self.write("say.txt", "# names\nMiné | Mee-neh\nAnneke | Ah-neh-keh\n")
        self.assertEqual(self.sync()[2], [("sample", ["06"])])
        self.assertIn("Mee-neh", self.there("say.txt"))
        self.write("say.txt", "Miné\n")
        self.assertIn("say.txt row 1", self.sync()[0])

    def test_a_folder_without_rows_is_a_mistake(self):
        code, _, _ = self.sync("--folder", str(self.here / "parts"))
        self.assertIn("no cast.txt or parts/NN/script.txt", code)

    def test_a_job_the_box_does_not_have(self):
        shutil.rmtree(self.job)
        self.assertIn("sync failed", self.sync()[0])

    @unittest.skipUnless(shutil.which("setsid"), "needs setsid")
    def test_the_check_runs_there_and_its_report_comes_back(self):
        (self.job / "bulk").mkdir()
        python = self.repo / "python"
        python.write_text('#!/bin/bash\necho "== $*"\necho "! fix"\nexit 2\n', encoding="utf-8", newline="\n")
        python.chmod(0o755)
        out = io.StringIO()
        with patch.object(remote, "PYTHON", "./python"), contextlib.redirect_stdout(out):
            self.assertEqual(sync.check(LocalBox("config"), "sample", ["05", "06"]), 2)
        self.assertIn("== scripts/qa.py check sample-05 sample-06 --ready\n! fix\n", out.getvalue())
        self.assertNotIn("exit 2", out.getvalue())
        self.assertEqual(len(list((self.job / "bulk" / "logs").glob("check-*.log"))), 1)

    def test_code_goes_to_a_branch_the_box_fast_forwards_to(self):
        with patch.object(sync.subprocess, "run") as run, patch.object(LocalBox, "run") as box:
            box.return_value.stdout = b"abc1234 A change\n"
            with contextlib.redirect_stdout(io.StringIO()) as out:
                sync.push_code(LocalBox("my box/config"))
        self.assertEqual(run.call_args.args[0][-2:], [f"box:{self.repo.as_posix()}", "HEAD:refs/heads/pc"])
        self.assertRegex(run.call_args.kwargs["env"]["GIT_SSH_COMMAND"], r"^ssh -F '.*/my box/config'$")
        self.assertIn("git merge -q --ff-only pc", box.call_args.args[0])
        self.assertIn("abc1234 A change", out.getvalue())


if __name__ == "__main__":
    unittest.main()
