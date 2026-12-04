"""cloud_watchdog.sh: the dead man's switch that stops a rented box left alone.

Each test steps the script through simulated time (WATCHDOG_NOW) against a fake
/proc and /sys, a stub nvidia-smi and a stub curl that records its calls."""

import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "cloud_watchdog.sh"
T0 = 1_000_000
KEY = "instance-key-not-for-logs"


def find_bash():
    if os.name == "nt":  # Git's bash, not the WSL launcher in System32
        git = shutil.which("git")
        found = [pathlib.Path(git).resolve().parents[1] / "bin" / "bash.exe"] if git else []
        found.append(pathlib.Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe")
        return next((str(p) for p in found if p.is_file()), None)
    return shutil.which("bash")


BASH = find_bash()
TCP_HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
LISTENING = "   0: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1\n"
CONNECTED = "   1: 0200000A:0016 0100000A:D431 01 00000000:00000000 02:000A 00000000     0        0 2\n"
OUTBOUND = "   2: 0200000A:D432 0100000A:0016 01 00000000:00000000 02:000A 00000000     0        0 3\n"

CURL_STUB = r"""#!/usr/bin/env bash
# Records each call; answers from $WATCHDOG_TEST_STUB/<METHOD>.body and .code.
args=("$@") out='' method=GET
for ((i = 0; i < ${#args[@]}; i++)); do
  case ${args[i]} in
    -o) out=${args[i + 1]} ;;
    -X) method=${args[i + 1]} ;;
  esac
done
stdin=$(cat)
printf '%s %s | args: %s | stdin: %s\n' "$method" "${args[-1]}" "$*" "$stdin" >> "$WATCHDOG_TEST_STUB/calls"
cat "$WATCHDOG_TEST_STUB/$method.body" > "$out"
cat "$WATCHDOG_TEST_STUB/$method.code"
"""

NVSMI_STUB = """#!/usr/bin/env bash
cat "$WATCHDOG_TEST_STUB/gpu"
"""


@unittest.skipUnless(BASH, "needs bash (Git's bash on Windows)")
class CloudWatchdogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.dir = self.tmp / "workspace"
        self.root = self.tmp / "root"
        self.stub = self.tmp / "stub"
        for d in (
            self.dir,
            self.root / "proc" / "net",
            self.root / "proc" / "1",
            self.root / "sys/fs/cgroup",
            self.stub,
        ):
            d.mkdir(parents=True)
        self.environ(CONTAINER_ID="4242", CONTAINER_API_KEY=KEY, DUB_LABEL="dub-anything/test-job")
        self.ssh(False)
        (self.root / "proc/net/tcp6").write_text(TCP_HEADER)
        self.cpu(1000)
        self.gpu(0)
        self.answer("GET", 200, '{"instances": {"id": 4242, "machine_id": 7, "label": "dub-anything/test-job"}}')
        self.answer("PUT", 200, '{"success": true}')
        for name, text in (("curl", CURL_STUB), ("nvidia-smi", NVSMI_STUB)):
            (self.stub / name).write_text(text, newline="\n")
            (self.stub / name).chmod(0o755)

    def environ(self, **values):
        (self.root / "proc/1/environ").write_bytes(b"".join(f"{k}={v}\0".encode() for k, v in values.items()))

    def ssh(self, connected):
        (self.root / "proc/net/tcp").write_text(TCP_HEADER + LISTENING + OUTBOUND + (CONNECTED if connected else ""))

    def cpu(self, usec):
        (self.root / "sys/fs/cgroup/cpu.stat").write_text(f"usage_usec {usec}\nuser_usec 0\nsystem_usec 0\n")

    def gpu(self, percent):
        (self.stub / "gpu").write_text(f"{percent}\n")

    def answer(self, method, code, body):
        (self.stub / f"{method}.code").write_text(str(code))
        (self.stub / f"{method}.body").write_text(body)

    def run_script(self, command, at, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith(("WATCHDOG_", "CONTAINER_", "DUB_LABEL"))}
        base.update(
            WATCHDOG_DIR=self.dir.as_posix(),
            WATCHDOG_ROOT=self.root.as_posix(),
            WATCHDOG_NVIDIA_SMI=(self.stub / "nvidia-smi").as_posix(),
            WATCHDOG_CURL=(self.stub / "curl").as_posix(),
            WATCHDOG_TEST_STUB=self.stub.as_posix(),
            WATCHDOG_NOW=str(at),
            **env,
        )
        done = subprocess.run([BASH, SCRIPT.as_posix(), command], env=base, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def step(self, at, **env):
        self.run_script("step", at, **env)

    def calls(self, method=None):
        path = self.stub / "calls"
        lines = path.read_text().splitlines() if path.exists() else []
        return [line for line in lines if method is None or line.startswith(method + " ")]

    def log(self):
        path = self.dir / "watchdog.log"
        return path.read_text() if path.exists() else ""

    def test_stops_after_half_an_hour_alone_and_quiet(self):
        self.ssh(True)
        self.step(T0)
        self.ssh(False)
        self.step(T0 + 60)
        self.step(T0 + 1799)
        self.assertEqual(self.calls(), [])
        self.step(T0 + 1800)
        get, put = self.calls()
        self.assertTrue(get.startswith("GET https://console.vast.ai/api/v0/instances/4242/?owner=me "))
        self.assertTrue(put.startswith("PUT https://console.vast.ai/api/v0/instances/4242/ "))
        self.assertIn('{"state":"stopped"}', put)
        for call in (get, put):
            args, stdin = call.split(" | stdin: ")
            self.assertNotIn(KEY, args)
            self.assertEqual(stdin, f"Authorization: Bearer {KEY}")
        self.assertIn(
            "stopping instance 4242 (dub-anything/test-job): no SSH connection and nothing running", self.log()
        )
        self.assertNotIn(KEY, self.log())

    def test_an_open_connection_keeps_it_running(self):
        self.ssh(True)
        for minutes in range(0, 600, 60):
            self.step(T0 + minutes * 60)
        self.assertEqual(self.calls(), [])

    def test_a_busy_gpu_keeps_it_until_six_hours_alone(self):
        self.ssh(True)
        self.step(T0)
        self.ssh(False)
        self.gpu(97)
        for at in range(T0 + 1000, T0 + 21600, 2000):
            self.step(at)
        self.assertEqual(self.calls(), [])
        self.step(T0 + 21600)
        self.assertEqual(len(self.calls("PUT")), 1)
        self.assertIn("no SSH connection for 6h00m", self.log())

    def test_a_busy_cpu_counts_as_running(self):
        self.step(T0)
        self.cpu(1000 + 600_000_000)  # 0.6 core-seconds a second over 1000 s
        self.step(T0 + 1000)
        self.cpu(1000 + 1_200_000_000)
        self.step(T0 + 2000)
        self.step(T0 + 3799)
        self.assertEqual(self.calls(), [])
        self.step(T0 + 3800)
        self.assertEqual(len(self.calls("PUT")), 1)

    def test_a_hold_defers_the_stop_until_its_time(self):
        (self.dir / "watchdog.hold").write_text(f"{T0 + 5000}\n")
        self.step(T0)
        self.step(T0 + 1800)
        self.assertEqual(self.calls(), [])
        self.assertIn("held until", self.log())
        self.step(T0 + 5000)
        self.assertEqual(len(self.calls("PUT")), 1)

    def test_never_stops_another_projects_box(self):
        self.answer("GET", 200, '{"instances": {"id": 4242, "label": "other-project/batch-1"}}')
        self.step(T0)
        self.step(T0 + 1800)
        self.assertEqual(self.calls("PUT"), [])
        self.assertIn("cannot stop the box: its label on Vast is 'other-project/batch-1'", self.log())

    def test_never_stops_a_box_relabelled_since_rental(self):
        self.answer("GET", 200, '{"instances": {"id": 4242, "label": "dub-anything\\/other-job"}}')
        self.step(T0)
        self.step(T0 + 1800)
        self.assertEqual(self.calls("PUT"), [])
        self.assertIn("but it was rented as 'dub-anything/test-job'", self.log())

    def test_never_stops_when_vast_describes_another_instance(self):
        self.answer("GET", 200, '{"instances": {"id": 42420, "label": "dub-anything/test-job"}}')
        self.step(T0)
        self.step(T0 + 1800)
        self.assertEqual(self.calls("PUT"), [])
        self.assertIn("cannot stop the box: Vast's record is not instance 4242", self.log())

    def test_uses_the_rental_label_when_the_key_cannot_read_the_instance(self):
        self.answer("GET", 403, '{"msg": "forbidden"}')
        self.step(T0)
        self.step(T0 + 1800)
        self.assertEqual(len(self.calls("PUT")), 1)

    def test_without_any_label_to_check_it_does_not_stop(self):
        self.answer("GET", 403, '{"msg": "forbidden"}')
        self.environ(CONTAINER_ID="4242", CONTAINER_API_KEY=KEY)
        self.step(T0)
        self.step(T0 + 1800)
        self.assertEqual(self.calls("PUT"), [])
        self.assertIn("cannot stop the box: DUB_LABEL", self.log())

    def test_reads_the_instance_variables_from_its_own_environment_first(self):
        self.environ()
        env = dict(CONTAINER_ID="4242", CONTAINER_API_KEY=KEY, DUB_LABEL="dub-anything/test-job")
        self.step(T0, **env)
        self.step(T0 + 1800, **env)
        self.assertEqual(len(self.calls("PUT")), 1)

    def test_a_failed_request_is_retried_every_five_minutes(self):
        self.answer("PUT", 500, '{"msg": "try later"}')
        self.step(T0)
        self.step(T0 + 1800)
        self.step(T0 + 1860)
        self.step(T0 + 2099)
        self.assertEqual(len(self.calls("PUT")), 1)
        self.assertIn('failed (HTTP 500) "msg": "try later"', self.log())
        self.step(T0 + 2100)
        self.assertEqual(len(self.calls("PUT")), 2)

    def test_dry_run_checks_but_does_not_stop(self):
        self.step(T0, WATCHDOG_DRY_RUN="1")
        self.step(T0 + 1800, WATCHDOG_DRY_RUN="1")
        self.assertEqual(len(self.calls("GET")), 1)
        self.assertEqual(self.calls("PUT"), [])
        self.assertIn("dry run: would stop instance 4242", self.log())

    def test_status_counts_only_connections_into_sshd(self):
        self.ssh(True)
        out = self.run_script("status", T0)
        self.assertIn("NOT running", out)
        self.assertIn("SSH connections: 1;", out)


class CloudOnstartTests(unittest.TestCase):
    def test_the_startup_script_fits_vasts_limit_and_starts_the_watchdog(self):
        text = (REPO / "scripts" / "cloud_onstart.sh").read_text(encoding="utf-8")
        self.assertLess(len(text), 4048)  # Vast's cap on a startup script
        self.assertIn("/workspace/dub-anything/scripts/cloud_watchdog.sh", text)
        self.assertIn("raw.githubusercontent.com/swax/dub-anything/main/scripts/cloud_watchdog.sh", text)
        self.assertIn('bash "$W"', text)


if __name__ == "__main__":
    unittest.main()
