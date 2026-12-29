"""Copying a big file to and from a box in pieces: resuming, damage, and never replacing a file.

The box is a local shell here, so these need sh and coreutils (Linux, macOS, or
Git for Windows' usr/bin on PATH)."""

import argparse
import contextlib
import hashlib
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
from dubbing.cloud import transfer


class LocalBox(transfer.Box):
    """Runs each script in a local shell, and counts them."""

    def __init__(self):
        super().__init__("config")
        self.scripts = []

    def command(self, script, attempt=0):
        self.scripts.append(script)
        return ["sh", "-c", script]


class PieceTests(unittest.TestCase):
    def test_pieces_cover_the_file_once(self):
        with patch.object(transfer, "PIECE", 10):
            self.assertEqual(transfer.pieces(25), [(0, 0, 10), (1, 10, 10), (2, 20, 5)])
            self.assertEqual(transfer.pieces(20), [(0, 0, 10), (1, 10, 10)])
            self.assertEqual(transfer.pieces(0), [(0, 0, 0)])

    def test_every_third_try_takes_the_relay(self):
        box = transfer.Box("config", "box", "relay")
        self.assertEqual([box.command("x", n)[3] for n in range(4)], ["box", "box", "relay", "box"])
        self.assertEqual(transfer.Box("config").command("x", 2)[3], "box")

    def test_a_host_that_stops_answering_is_left_for_the_relay(self):
        box = transfer.Box("config", "box", "relay")
        asked = []

        def ssh(command, **_):
            asked.append(command[3])
            return subprocess.CompletedProcess(command, 255 if command[3] == "box" else 0, b"none\n", b"timed out")

        with patch.object(transfer.subprocess, "run", side_effect=ssh), patch.object(transfer.time, "sleep"):
            self.assertIsNone(transfer.sha_there(box, "/film.mkv"))
            self.assertEqual(transfer.answer(box, "true", "a script").returncode, 0)
            self.assertEqual(asked, ["box", "relay", "relay"])
            box = transfer.Box("config", "box")  # nothing to turn to
            with self.assertRaisesRegex(transfer.TransferError, "6 times: timed out"):
                transfer.answer(box, "true", "a script")

    def test_a_command_that_names_its_job_finds_the_settings_itself(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("slug")
        transfer.box_options(parser)
        with patch.object(transfer.core, "WORK", Path("work")):
            self.assertEqual(transfer.box_of(parser.parse_args(["sample"])).config, Path("work/cloud/sample/config"))
        self.assertEqual(transfer.box_of(parser.parse_args(["sample", "-F", "mine"])).config, "mine")

    def test_gives_up_with_the_last_reason(self):
        def step(attempt):
            raise transfer.TransferError(f"dropped {attempt}")

        with patch.object(transfer.time, "sleep"), self.assertRaisesRegex(transfer.TransferError, "6 times: dropped 5"):
            transfer.tries(step, "piece 1")


@unittest.skipUnless(shutil.which("sh") and shutil.which("sha256sum"), "needs sh and coreutils")
class PathTests(unittest.TestCase):
    """Git Bash rewrites a path on the box before a Windows program gets it."""

    def typed(self, path, platform="win32", shell="MINGW64", root="C:/Program Files/Git/\n"):
        asked = subprocess.CompletedProcess([], 0, root)
        with (
            patch.object(transfer.sys, "platform", platform),
            patch.dict(os.environ, {"MSYSTEM": shell}),
            patch.object(transfer.subprocess, "run", return_value=asked),
        ):
            return transfer.as_typed(path)

    def test_git_bash_gets_its_folder_taken_off_again(self):
        self.assertEqual(self.typed("C:/Program Files/Git/workspace/a film.mp4"), "/workspace/a film.mp4")
        self.assertEqual(self.typed("c:/program files/git/workspace/x"), "/workspace/x")

    def test_other_paths_stay(self):
        for path in ("/workspace/x", "C:/films/x.mp4", "workspace/x"):
            self.assertEqual(self.typed(path), path)
        rewritten = "C:/Program Files/Git/workspace/x"
        self.assertEqual(self.typed(rewritten, shell=""), rewritten)
        self.assertEqual(self.typed(rewritten, platform="linux"), rewritten)

    def test_without_cygpath_the_path_stays(self):
        with (
            patch.object(transfer.sys, "platform", "win32"),
            patch.dict(os.environ, {"MSYSTEM": "MINGW64"}),
            patch.object(transfer.subprocess, "run", side_effect=FileNotFoundError),
        ):
            self.assertEqual(transfer.as_typed("C:/Program Files/Git/x"), "C:/Program Files/Git/x")


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.box = LocalBox()
        self.data = os.urandom(2_500_000)
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.source = self.root / "it's a film.mkv"  # a name the shell must be given quoted
        self.source.write_bytes(self.data)
        self.target = self.root / "out" / "a copy.mkv"
        self.target.parent.mkdir()
        for p in (
            patch.object(transfer, "PIECE", transfer.BLOCK),
            patch.object(transfer.time, "sleep"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def assert_done(self):
        self.assertEqual(self.target.read_bytes(), self.data)
        self.assertEqual([p.name for p in self.target.parent.iterdir()], [self.target.name])

    def test_get(self):
        self.assertEqual(transfer.get(self.box, self.source.as_posix(), self.target, 2), self.sha)
        self.assert_done()

    def test_send(self):
        self.assertEqual(transfer.send(self.box, self.source, self.target.as_posix(), 2), self.sha)
        self.assert_done()

    def test_get_resumes_and_replaces_a_damaged_piece(self):
        folder = self.target.with_name(self.target.name + ".pieces")
        folder.mkdir()
        (folder / "00000").write_bytes(self.data[: transfer.PIECE])
        (folder / "00001").write_bytes(b"x" * transfer.PIECE)
        transfer.get(self.box, self.source.as_posix(), self.target, 1)
        self.assert_done()
        # Each piece's hash is asked for; only the damaged and the missing one are read again.
        reads = [s for s in self.box.scripts if s.startswith("dd ") and "sha256sum" not in s]
        self.assertEqual(len(reads), 2)

    def test_a_join_that_finished_after_its_connection_dropped_counts(self):
        run, dropped = self.box.run, []

        def drops_once(script, attempt=0, check=False, **kw):
            done = run(script, attempt, check, **kw)
            if ".joining" in script and not dropped:
                dropped.append(script)
                done.returncode = transfer.NO_ANSWER
            return done

        with patch.object(self.box, "run", side_effect=drops_once):
            self.assertEqual(transfer.send(self.box, self.source, self.target.as_posix(), 2), self.sha)
        self.assertEqual(len(dropped), 1)
        self.assert_done()

    def test_send_resumes(self):
        folder = self.target.with_name(self.target.name + ".pieces")
        folder.mkdir()
        (folder / "00001").write_bytes(self.data[transfer.PIECE : 2 * transfer.PIECE])
        (folder / "00009").write_bytes(b"left by a longer file")
        transfer.send(self.box, self.source, self.target.as_posix(), 1)
        self.assert_done()
        self.assertEqual(sum(s.startswith("cat > ") for s in self.box.scripts), 2)

    def test_the_same_file_is_done_and_another_is_never_replaced(self):
        self.target.write_bytes(self.data)
        self.assertEqual(transfer.get(self.box, self.source.as_posix(), self.target), self.sha)
        self.assertEqual(transfer.send(self.box, self.source, self.target.as_posix()), self.sha)
        self.assert_done()
        self.target.write_bytes(b"another film")
        for move in (
            lambda: transfer.get(self.box, self.source.as_posix(), self.target),
            lambda: transfer.send(self.box, self.source, self.target.as_posix()),
        ):
            with self.assertRaisesRegex(transfer.TransferError, "another file"):
                move()
        self.assertEqual(self.target.read_bytes(), b"another film")

    def test_a_missing_file_and_one_that_changes_meanwhile(self):
        with self.assertRaisesRegex(transfer.TransferError, "no file"):
            transfer.get(self.box, (self.root / "none").as_posix(), self.target)
        with patch.object(self.box, "sha", return_value="0" * 64):
            with self.assertRaisesRegex(transfer.TransferError, "hash is wrong"):
                transfer.get(self.box, self.source.as_posix(), self.target)
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
