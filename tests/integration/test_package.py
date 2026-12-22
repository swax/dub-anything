"""The runnable commands and their package must agree on paths in every environment."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing import SCRIPTS, core
from dubbing.qa import trials
from dubbing.runtime import backend, gpulock


class PackageLayoutTests(unittest.TestCase):
    def test_repo_paths_dont_depend_on_module_depth(self):
        self.assertEqual(SCRIPTS, Path(__file__).resolve().parents[2] / "scripts")
        self.assertEqual(core.HERE, SCRIPTS)
        self.assertEqual(core.ROOT, SCRIPTS.parent)
        self.assertEqual(backend.ROOT, core.ROOT)
        self.assertEqual(gpulock.LOCK, core.ROOT / "work" / "gpu.lock")

    def test_lightweight_commands_work_outside_the_repo_without_site_packages(self):
        with tempfile.TemporaryDirectory() as cwd:
            for script in ("setup.py", "transfer.py", "cloud_offers.py", "job_archive.py", "backend.py"):
                with self.subTest(script=script):
                    result = subprocess.run(
                        [sys.executable, "-S", str(SCRIPTS / script), "--help"],
                        cwd=cwd,
                        capture_output=True,
                        timeout=30,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(b"usage:", result.stdout)

    def test_trial_fingerprint_tracks_split_implementation_files(self):
        baseline = trials.implementation_hash()
        original_hash = trials.sha
        for relative in ("rendering/planning.py", "rendering/renderer.py", "qa/scoring.py", "qa/trial_store.py"):
            path = SCRIPTS / "dubbing" / relative
            with (
                self.subTest(relative=relative),
                patch.object(trials, "sha", side_effect=lambda p: "changed" if p == path else original_hash(p)),
            ):
                self.assertNotEqual(trials.implementation_hash(), baseline)
