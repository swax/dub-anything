"""Renting a box for a job, on a simulated account."""

import contextlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing import core
from dubbing.cloud import box, rent
from dubbing.cloud.transfer import TransferError

KEY = "0123456789abcdef" * 4
OFFER = {"id": 7, "dph_total": 0.29, "geolocation": "Oregon, US", "public_ipaddr": "203.0.113.7"}
LOOKED = "RTX 3090, 24576 MiB\n880000 100000\n64\n270000000000\n34359738368\n{speed}\n"


class FakeBox:
    """Answers the commands a new box is given."""

    def __init__(self, speed=90e6, refuses=0):
        self.speed, self.refuses, self.ran, self.sent = speed, refuses, [], {}
        self.config, self.setting_up = "config", False

    def run(self, script, attempt=0, check=False, **kw):
        if "pgrep" in script:
            return subprocess.CompletedProcess(script, 0 if self.setting_up else 1, b"", b"")
        self.ran.append(script)
        if self.refuses:
            self.refuses -= 1
            if check:
                raise TransferError("refused")
            return subprocess.CompletedProcess(script, 255, b"", b"refused")
        if "input" in kw:
            with tarfile.open(fileobj=io.BytesIO(kw["input"])) as tar:
                self.sent.update({name: tar.extractfile(name).read() for name in tar.getnames()})
        looked = LOOKED.format(speed=self.speed) if script == rent.LOOK else ""
        return subprocess.CompletedProcess(script, 0, looked.encode(), b"")


class RentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log, self.calls = io.StringIO(), []
        self.offers, self.account, self.taken, self.country = [dict(OFFER)], [], False, "US"
        self.there = FakeBox()
        folder = self.root / "work" / "cloud"
        folder.mkdir(parents=True)
        (folder / "model-terms.txt").write_text("maker/model=v2:" + "a" * 64, encoding="utf-8")
        for p in (
            patch.object(core, "WORK", self.root / "work"),
            patch.object(rent, "vastai", side_effect=self.vastai),
            patch.object(box, "vastai", side_effect=self.vastai),
            patch.object(rent, "locate", side_effect=lambda ip: {"country": self.country}),
            patch.object(rent, "own_key", side_effect=lambda folder: folder.mkdir(exist_ok=True) or "ssh-ed25519 AAAA"),
            patch.object(rent, "Box", side_effect=lambda config: self.there),
            patch.object(rent, "ahead", return_value=0),
            patch.object(rent.time, "sleep"),
            contextlib.redirect_stdout(self.log),
        ):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def vastai(self, *args):
        self.calls.append(args)
        if args[:2] == ("search", "offers"):
            return "a warning\n" + json.dumps(self.offers)
        if args[:2] == ("show", "instances"):
            return json.dumps(self.account)
        if args[:2] == ("create", "instance"):
            state = {"intended_status": "stopped"} if self.taken else {"actual_status": "running"}
            self.account.append({"id": 41, "label": args[args.index("--label") + 1], "dph_total": 0.29,
                                 "ssh_host": "relay.example", "ssh_port": 22, "public_ipaddr": "203.0.113.7",
                                 "ports": {"22/tcp": [{"HostPort": "40000"}]}, **state})  # fmt: skip
            return "Started. " + json.dumps({"success": True, "new_contract": 41, "instance_api_key": KEY})
        if args[:2] == ("destroy", "instance"):
            self.account = [b for b in self.account if str(b["id"]) != args[2]]
        return ""

    def rent(self, *extra, price="0.40"):
        with patch.object(sys, "argv", ["rent", "parcel", "7", "--max-price", price, *extra]):
            rent.main()

    def rented(self):
        return any(call[0] == "create" for call in self.calls)

    def test_rents_under_the_job_s_label_and_says_what_it_got(self):
        self.rent()
        created = next(call for call in self.calls if call[0] == "create")
        self.assertIn("dub-anything/parcel", created)
        self.assertIn("-e DUB_LABEL=dub-anything/parcel", created)
        self.assertIn(("attach", "ssh", "41", "ssh-ed25519 AAAA"), self.calls)
        said = self.log.getvalue()
        self.assertIn("8.8 cores, 32 GB of memory; Hugging Face at 90 MB/s", said)
        self.assertNotIn(KEY, said)
        self.assertNotIn("setup", said)

    def test_writes_ssh_settings_for_the_direct_port_and_the_relay(self):
        self.rent()
        folder = self.root / "work" / "cloud" / "parcel"
        config = (folder / "config").read_text(encoding="utf-8")
        self.assertIn("Host box\n  HostName 203.0.113.7\n  Port 40000\n", config)
        self.assertIn("Host relay\n  HostName relay.example\n  Port 22\n", config)
        self.assertFalse(any(KEY in path.read_text(encoding="utf-8") for path in folder.iterdir()))
        self.account[0].pop("ports")
        rent.write_config(folder, self.account[0])
        self.assertIn("Host box\n  HostName relay.example\n", (folder / "config").read_text(encoding="utf-8"))

    def test_refuses_what_was_not_agreed_before_renting(self):
        with self.assertRaisesRegex(SystemExit, "over the .0.20 agreed"):
            self.rent(price="0.20")
        self.country = "CN"
        with self.assertRaisesRegex(SystemExit, "Hugging Face is blocked"):
            self.rent()
        self.country, self.offers = "US", []
        with self.assertRaisesRegex(SystemExit, "has gone"):
            self.rent()
        self.offers = [dict(OFFER)]
        self.account = [{"id": n, "label": "dub-anything/parcel", "dph_total": 0.2} for n in (5, 6)]
        with self.assertRaisesRegex(SystemExit, "has a box already"):
            self.rent()
        self.assertFalse(self.rented())

    def test_goes_on_with_the_box_an_interrupted_call_left(self):
        with patch.object(rent, "wait", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.rent("--setup")
        self.assertFalse((self.root / "work" / "cloud" / "parcel" / "config").exists())
        self.offers, self.calls = [], []  # rented, so no longer on offer
        with self.assertRaisesRegex(SystemExit, "more than the .0.20 agreed"):
            self.rent(price="0.20")
        self.rent("--setup")
        self.assertFalse(self.rented())
        self.assertIn(("attach", "ssh", "41", "ssh-ed25519 AAAA"), self.calls)
        self.assertTrue((self.root / "work" / "cloud" / "parcel" / "config").exists())
        self.assertIn("cloud_setup.sh", self.there.sent)
        self.there.setting_up, self.there.sent = True, {}
        self.rent("--setup")
        self.assertEqual(self.there.sent, {})

    def test_never_destroys_a_stopped_box_that_may_hold_the_job(self):
        self.rent()
        self.account[0]["intended_status"] = "stopped"
        with self.assertRaisesRegex(SystemExit, "41 is stopped"):
            self.rent()
        self.assertEqual(len(self.account), 1)

    def test_destroys_a_box_whose_gpu_somebody_else_took(self):
        self.taken = True
        with self.assertRaisesRegex(SystemExit, "never started and is destroyed"):
            self.rent()
        self.assertEqual(self.account, [])

    def test_a_reply_without_a_box_is_not_shown(self):
        with patch.object(rent, "vastai", side_effect=lambda *a: f"odd {KEY}"):
            with self.assertRaises(SystemExit) as stopped:
                rent.create("parcel", 7, 150)
        self.assertNotIn(KEY, str(stopped.exception))

    def test_waits_for_the_key_to_arrive(self):
        self.there.refuses = 3
        self.rent()
        self.assertIn("Hugging Face at", self.log.getvalue())

    def test_a_slow_box_is_not_set_up(self):
        self.there.speed = 5e6
        with self.assertRaises(SystemExit) as stopped:
            self.rent("--setup")
        self.assertEqual(stopped.exception.code, 3)
        self.assertEqual(self.there.sent, {})

    def test_starts_the_setup_with_the_saved_terms_and_its_options(self):
        self.rent("--setup", "--eager-tts")
        self.assertEqual(set(self.there.sent), {"cloud_setup.sh", "model-terms.txt"})
        self.assertIn("bash /workspace/cloud_setup.sh --eager-tts", self.there.ran[-1])

    def test_commits_github_lacks_go_up_before_the_setup(self):
        with patch.object(rent, "ahead", return_value=2), patch.object(rent.sync, "push_code") as push:
            self.rent("--setup")
        push.assert_called_once_with(self.there)
        self.assertIn("git clone", self.there.ran[-3])


if __name__ == "__main__":
    unittest.main()
