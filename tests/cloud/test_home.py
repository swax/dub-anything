"""Bringing a finished dub home: its name, its checks, and what a second run does again."""

import contextlib
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))
from dubbing import core
from dubbing.cloud import home
from dubbing.cloud.transfer import TransferError


def sha(data):
    return hashlib.sha256(data).hexdigest()


class HomeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.library = self.root / "films"
        self.library.mkdir()
        self.source = self.library / "Parcel (1990) - 小包 (Digital Remaster).mp4"
        self.source.write_bytes(b"the original")
        self.film = self.library / "Parcel (1990) - 小包 (dubbed).mkv"
        self.jobs = self.root / "work" / "cloud" / "jobs"
        self.there = {"/box/films/parcel (dubbed).mkv": b"the dub", "/box/parcel-archive.tar": b"packed"}
        self.job = {
            "slug": "parcel",
            "voices": ["actor"],
            "original_sha256": sha(b"the original"),
            "delivered": {"path": "/box/work/parcel (dubbed).mkv", "published": self.receipt()},
        }
        self.fetched = []
        self.log = io.StringIO()
        for p in (
            patch.object(core, "WORK", self.root / "work"),
            patch.object(home.transfer, "get", self.get),
            patch.object(home.job_archive, "install", self.unpack),
            contextlib.redirect_stdout(self.log),
        ):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def receipt(self):
        films = [name for name in self.there if "archive" not in name]
        return {"path": films[0], "files": [{"path": n, "sha256": sha(self.there[n])} for n in films]}

    def run_there(self, script, check=False):
        if script.startswith("cat "):
            said = json.dumps(self.job)
        else:
            self.assertIn("scripts/cloud.py archive pack parcel", script)
            said = f"9 parts, 80 lines\n12 files, 1 MB\n{sha(self.there['/box/parcel-archive.tar'])}  /box/parcel-archive.tar\n"
        return subprocess.CompletedProcess([], 0, said.encode(), b"")

    def get(self, box, there, here):
        self.fetched.append(there)
        Path(here).write_bytes(self.there[there])
        return sha(self.there[there])

    def unpack(self, slug, archive, digest):
        self.assertEqual(sha(Path(archive).read_bytes()), digest)
        (self.jobs / slug / "job.json").write_text(json.dumps(self.job), encoding="utf-8")
        said = f"Delivered: `{self.job['delivered']['published']['path']}`\n"
        (self.jobs / slug / "report.md").write_text(said, encoding="utf-8")

    def bring(self, source=None):
        box = type("Box", (), {"run": staticmethod(self.run_there)})
        home.bring_home(box, "parcel", source or self.source)

    def test_brings_the_film_and_the_job_and_leaves_the_input(self):
        self.bring()
        self.assertEqual(self.film.read_bytes(), b"the dub")
        self.assertEqual(self.source.read_bytes(), b"the original")
        self.assertEqual(sorted(p.name for p in self.library.iterdir()), sorted([self.film.name, self.source.name]))
        done = json.loads((self.jobs / "parcel" / "job.json").read_text(encoding="utf-8"))["delivered"]
        self.assertEqual(done["remote_published"], self.job["delivered"]["published"])
        self.assertEqual(done["published"]["path"], str(self.film))
        self.assertEqual(done["published"]["files"], [{"path": str(self.film), "sha256": sha(b"the dub"), "size": 7}])
        self.assertIn(str(self.film), (self.jobs / "parcel" / "report.md").read_text(encoding="utf-8"))
        self.assertEqual(list((self.jobs / "parcel" / "scratch").iterdir()), [])
        self.assertIn("for you to retire", self.log.getvalue())

    def test_a_second_run_fetches_only_the_job(self):
        self.bring()
        self.source.unlink()
        self.fetched.clear()
        self.bring()
        self.assertEqual(self.fetched, ["/box/parcel-archive.tar"])

    def test_a_new_delivery_replaces_the_one_brought_before(self):
        self.bring()
        self.there["/box/films/parcel (dubbed).mkv"] = b"the dub, better"
        self.job["delivered"]["published"] = self.receipt()
        self.bring()
        self.assertEqual(self.film.read_bytes(), b"the dub, better")
        self.film.write_bytes(b"cut by somebody")
        with self.assertRaisesRegex(TransferError, "is another file"):
            self.bring()

    def test_stops_before_the_first_download(self):
        self.film.write_bytes(b"somebody's own")
        with self.assertRaisesRegex(TransferError, "is another file"):
            self.bring()
        self.film.unlink()
        self.source.write_bytes(b"another cut")
        with self.assertRaisesRegex(TransferError, "changed since"):
            self.bring()
        self.source.unlink()
        with self.assertRaisesRegex(TransferError, "^no "):
            self.bring()
        self.job["delivered"].pop("published")
        with self.assertRaisesRegex(TransferError, "isn't delivered"):
            self.bring()
        self.assertEqual((self.fetched, list(self.library.iterdir())), ([], []))

    def test_a_film_that_changed_on_the_box_gets_no_name_here(self):
        self.there["/box/films/parcel (dubbed).mkv"] = b"cut short"
        with self.assertRaisesRegex(TransferError, "isn't the file its receipt names"):
            self.bring()
        self.assertFalse(self.film.exists())
        self.assertFalse((self.jobs / "parcel" / "job.json").exists())

    def test_an_input_with_the_final_name_is_replaced_and_known_again(self):
        self.source.rename(self.film)
        self.bring(self.film)
        self.assertEqual(self.film.read_bytes(), b"the dub")
        self.bring(self.film)
        self.assertEqual(self.fetched.count("/box/films/parcel (dubbed).mkv"), 1)
        self.assertNotIn("for you to retire", self.log.getvalue())

    def test_subtitles_keep_their_name_and_their_sidecar(self):
        self.there = {
            "/box/films/parcel (subtitled).mkv": b"the film",
            "/box/films/parcel (subtitled).en.srt": b"1",
            "/box/parcel-archive.tar": b"packed",
        }
        self.job.update(voices=[], delivered={"published": self.receipt()})
        self.job.pop("original_sha256")
        self.bring()
        stem = "Parcel (1990) - 小包 (Digital Remaster) (subtitled)"
        self.assertEqual((self.library / f"{stem}.mkv").read_bytes(), b"the film")
        self.assertEqual((self.library / f"{stem}.en.srt").read_bytes(), b"1")


if __name__ == "__main__":
    unittest.main()
