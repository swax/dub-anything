"""The cores a process may use: a rented container's share, not the host's count."""

import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.runtime import cpus


class CoreTests(unittest.TestCase):
    def test_the_fewest_of_the_machine_its_affinity_and_its_container(self):
        with (
            patch("dubbing.runtime.cpus.sys.platform", "linux"),
            patch("dubbing.runtime.cpus.os.cpu_count", return_value=64),
            patch("dubbing.runtime.cpus.os.sched_getaffinity", return_value=set(range(32)), create=True),
            patch("dubbing.runtime.cpus.Path.read_text") as quota,
        ):
            for value, expected in (("max 100000", 32), ("2048000 100000", 20), ("50000 100000", 1)):
                quota.return_value = value
                with self.subTest(quota=value):
                    self.assertEqual(cpus.available(), expected)

    def test_v1_cpu_limit_on_separate_and_combined_controller_mounts(self):
        for controller in ("cpu", "cpu,cpuacct"):
            with self.subTest(controller=controller), tempfile.TemporaryDirectory() as folder:
                root = pathlib.Path(folder)
                cpu = root / controller
                cpu.mkdir()
                (cpu / "cpu.cfs_period_us").write_text("100000\n")
                for quota, expected in (("860000", 8), ("50000", 1), ("-1", None)):
                    (cpu / "cpu.cfs_quota_us").write_text(quota + "\n")
                    self.assertEqual(cpus.container_limit(root), expected)
