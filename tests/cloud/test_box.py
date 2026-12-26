"""Showing and destroying a job's rented box, on a simulated account."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing import core
from dubbing.cloud import box
from dubbing.fileops import file_sha256


def instance(id_, label, **extra):
    return {"id": id_, "label": label, "actual_status": "running", "gpu_name": "RTX 3090", "dph_total": 0.25,
            "start_date": 1000.0, "ssh_host": "relay.example", "ssh_port": 22, "public_ipaddr": "203.0.113.7",
            "ports": {"22/tcp": [{"HostPort": "40000"}]}, "instance_api_key": "SECRET", **extra}  # fmt: skip


class BoxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = io.StringIO()
        self.account = [instance(1, "dub-anything/parcel"), instance(2, "dub-anything/parcels"), instance(3, None)]
        self.stuck = False
        for p in (
            patch.object(core, "WORK", self.root / "work"),
            patch.object(box, "vastai", side_effect=self.vastai),
            patch.object(box.time, "sleep"),
            contextlib.redirect_stdout(self.log),
        ):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def vastai(self, *args):
        if args[:2] == ("show", "instances"):
            return "a notice\n" + json.dumps(self.account)
        self.assertEqual((args[:2], args[3]), (("destroy", "instance"), "-y"))
        if not self.stuck:
            self.account = [b for b in self.account if str(b["id"]) != args[2]]
        return ""

    def bring_home(self):
        film = self.root / "parcel (dubbed).mkv"
        film.write_bytes(b"film")
        home = self.root / "work" / "cloud" / "jobs" / "parcel"
        home.mkdir(parents=True)
        published = {"files": [{"path": str(film), "sha256": file_sha256(film)}]}
        (home / "job.json").write_text(json.dumps({"delivered": {"published": published}}), encoding="utf-8")
        return film

    def left(self):
        return [b["id"] for b in self.account]

    def test_shows_only_the_job_s_own_box_and_none_of_its_keys(self):
        found = box.boxes("parcel")
        self.assertEqual([b["id"] for b in found], [1])
        said = box.row(found[0], now=1000.0 + 2 * 3600)
        self.assertIn("$0.2500/h for 2.0 h: about $0.50", said)
        self.assertIn("203.0.113.7:40000, relay.example:22 (relay)", said)
        self.assertNotIn("SECRET", said)

    def test_destroys_it_once_the_film_is_home(self):
        self.bring_home()
        box.destroy("parcel", False)
        self.assertEqual(self.left(), [2, 3])
        self.assertIn("gone from the account", self.log.getvalue())

    def test_keeps_it_while_the_job_is_only_there(self):
        with self.assertRaisesRegex(SystemExit, "hasn't run"):
            box.destroy("parcel", False)
        film = self.bring_home()
        film.write_bytes(b"cut short")
        with self.assertRaisesRegex(SystemExit, "isn't the film that was delivered"):
            box.destroy("parcel", False)
        film.unlink()
        with self.assertRaisesRegex(SystemExit, "isn't on this machine"):
            box.destroy("parcel", False)
        self.assertEqual(self.left(), [1, 2, 3])
        box.destroy("parcel", True)
        self.assertEqual(self.left(), [2, 3])

    def test_leaves_a_choice_between_boxes_to_the_director(self):
        self.account.append(instance(4, "dub-anything/parcel"))
        for slug, found in (("parcel", 2), ("letter", 0)):
            with self.assertRaisesRegex(SystemExit, f"{found} boxes are labelled"):
                box.destroy(slug, True)
        self.assertEqual(self.left(), [1, 2, 3, 4])

    def test_says_so_when_the_box_stays(self):
        self.stuck = True
        with self.assertRaisesRegex(SystemExit, "still on the account"):
            box.destroy("parcel", True)


if __name__ == "__main__":
    unittest.main()
