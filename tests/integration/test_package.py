"""The runnable commands and their package must agree on paths in every environment."""

import ast
import contextlib
import io
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing import PACKAGE, SCRIPTS, cli, core
from dubbing.jobs import job_tools
from dubbing.qa import trials
from dubbing.runtime import backend, gpulock


class PackageLayoutTests(unittest.TestCase):
    def test_repo_paths_dont_depend_on_module_depth(self):
        self.assertEqual(SCRIPTS, Path(__file__).resolve().parents[2] / "scripts")
        self.assertEqual(core.HERE, SCRIPTS)
        self.assertEqual(core.ROOT, SCRIPTS.parent)
        self.assertEqual(backend.ROOT, core.ROOT)
        self.assertEqual(gpulock.LOCK, core.ROOT / "work" / "gpu.lock")

    def test_tools_import_package_modules_instead_of_other_commands(self):
        commands = {path.stem for path in SCRIPTS.glob("*.py")}
        for path in SCRIPTS.rglob("*.py"):
            with self.subTest(path=path.relative_to(SCRIPTS)):
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Import):
                        for name in node.names:
                            self.assertNotIn(name.name, commands, f"line {node.lineno}")
                    elif isinstance(node, ast.ImportFrom) and not node.level:
                        self.assertNotIn(node.module, commands, f"line {node.lineno}")

    def test_lightweight_commands_work_outside_the_repo_without_site_packages(self):
        with tempfile.TemporaryDirectory() as cwd:
            for command in (
                "setup.py",
                "backend.py",
                "audio.py",
                "cast.py",
                "cloud.py",
                "media.py",
                "qa.py",
                "cloud.py transfer",
                "cloud.py offers",
                "cloud.py archive",
                "media.py clip",
                "media.py preview",
                "media.py subs",
                "cast.py neutral",
                "audio.py separate",
            ):
                with self.subTest(command=command):
                    script, *args = command.split()
                    result = subprocess.run(
                        [sys.executable, "-S", str(SCRIPTS / script), *args, "--help"],
                        cwd=cwd,
                        capture_output=True,
                        timeout=30,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(f"usage: {command} ".encode(), result.stdout)

    def test_workflow_commands_preserve_arguments_and_exit_status(self):
        for script in ("audio.py", "cast.py", "cloud.py", "media.py", "qa.py"):
            path = str(SCRIPTS / script)
            for name, (module, _) in runpy.run_path(path)["COMMANDS"].items():
                with self.subTest(script=script, name=name):
                    source = PACKAGE.joinpath(*module.split(".")).with_suffix(".py")
                    tree = ast.parse(source.read_text(encoding="utf-8"))
                    self.assertTrue(any(isinstance(n, ast.FunctionDef) and n.name == "main" for n in tree.body))
                    args = ["a path with spaces", "--help", "--", "-1"]
                    argv = [path, name, *args]
                    with patch.object(sys, "argv", argv), patch.object(cli, "import_module") as load:

                        def main():
                            self.assertEqual(sys.argv, [f"{path} {name}", *args])
                            return 7

                        load.return_value.main.side_effect = main
                        with self.assertRaises(SystemExit) as stopped:
                            runpy.run_path(path, run_name="__main__")
                        self.assertEqual(stopped.exception.code, 7)
                        self.assertIs(sys.argv, argv)
                        load.assert_called_once_with(f"dubbing.{module}")

    def test_dispatch_rejects_missing_and_unknown_commands_before_import(self):
        for args in ([], ["unknown"]):
            with (
                self.subTest(args=args),
                patch.object(sys, "argv", ["qa.py", *args]),
                patch.object(cli, "import_module") as load,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as stopped,
            ):
                runpy.run_path(str(SCRIPTS / "qa.py"), run_name="__main__")
            self.assertEqual(stopped.exception.code, 2)
            load.assert_not_called()

    def test_a_tool_that_lacks_a_library_runs_again_in_its_own_environment(self):
        def run(script, name, **environment):
            with (
                patch.object(sys, "argv", [f"scripts/{script}", name, "sample-01", "--preview", "2"]),
                patch.object(cli, "import_module") as load,
                patch.object(cli.subprocess, "run") as start,
                patch.dict(os.environ, environment),
            ):
                load.return_value.main.side_effect = ModuleNotFoundError("No module named 'rapidocr'")
                start.return_value.returncode = 3
                try:
                    runpy.run_path(str(SCRIPTS / script), run_name="__main__")
                except (SystemExit, ModuleNotFoundError) as stopped:
                    return stopped, start

        for command in (job_tools.SEPARATE, job_tools.SECOND, job_tools.SUBS, job_tools.SIGNS):
            script, name = command[-2].removeprefix("scripts/"), command[-1]
            again = [*command[:-2], str(SCRIPTS / script), name, "sample-01", "--preview", "2"]
            with self.subTest(name):
                stopped, start = run(script, name)
                self.assertEqual(stopped.code, 3)
                self.assertEqual(start.call_args.args[0], again)
                self.assertIn(cli.OWN, start.call_args.kwargs["env"])
                stopped, start = run(script, name, **{cli.OWN: "1"})  # missing there too: a mistake to see
                self.assertIsInstance(stopped, ModuleNotFoundError)
                start.assert_not_called()
        stopped, start = run("qa.py", "fit")
        self.assertIsInstance(stopped, ModuleNotFoundError)
        start.assert_not_called()

    def test_isolated_runner_commands_pass_workflow_and_action_separately(self):
        self.assertEqual(job_tools.SECOND[-3:], ["python", "scripts/audio.py", "second"])
        self.assertEqual(job_tools.SUBS[-3:], ["python", "scripts/media.py", "subs"])
        self.assertEqual(job_tools.SIGNS[-3:], ["python", "scripts/media.py", "signs"])

    def test_trial_fingerprint_tracks_split_implementation_files(self):
        baseline = trials.implementation_hash()
        original_hash = trials.sha
        for relative in (
            "cli.py",
            "rendering/planning.py",
            "rendering/renderer.py",
            "qa/scoring.py",
            "qa/trial_store.py",
            "qa/shorttakes.py",
        ):
            path = SCRIPTS / "dubbing" / relative
            with (
                self.subTest(relative=relative),
                patch.object(trials, "sha", side_effect=lambda p: "changed" if p == path else original_hash(p)),
            ):
                self.assertNotEqual(trials.implementation_hash(), baseline)
