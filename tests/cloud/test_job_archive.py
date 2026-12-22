"""Packing a delivered job on the box and installing it at home."""

import contextlib
import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))
from dubbing import core
from dubbing.cloud import job_archive
from dubbing.cloud.transfer import local_sha


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = io.StringIO()
        for p in (patch.object(core, "WORK", self.root / "work"), contextlib.redirect_stdout(self.log)):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)
        self.box = core.job_dir("parcel")
        published = {"files": [{"path": "/films/parcel.mkv", "sha256": "f" * 64}]}
        self.job = {"slug": "parcel", "voices": ["actor", "american"], "delivered": {"published": published}}
        self.script = {"ready": True, "lines": [{"text": "A parcel."}], "captions": [{}], "signs": []}
        self.state = {"stage": "final", "qa_take_hashes": {"a": "1"}}
        self.put("job.json", self.job)
        self.put("bulk/split/parts.json", {"parts": [{"name": "parcel-01"}, {"name": "parcel-02"}]})
        self.put("parts/01/script.json", self.script)
        self.put("parts/01/state.json", self.state)
        self.put("parts/01.us/state.json", self.state)
        self.put("parts/02/script.json", {"lines": []})
        for name in ("report.md", "voices/speaker.wav", "scratch/probe.py", "scratch/big.wav", "bulk/logs/run.log"):
            self.put(name, name)
        for name in ("bulk/media/film.mp4", "scratch/__pycache__/probe.pyc", "run.lock", "parts/01/x.tmp"):
            self.put(name, "left out")
        self.home = self.root / "home" / "parcel"

    def put(self, name, value, root=None):
        path = (root or self.box) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(value, str):
            path.write_text(value, encoding="utf-8")
        else:
            core.save_json(path, value)

    def files(self, root):
        return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}

    def make_tar(self, *entries):
        path = self.root / "made.tar"
        with tarfile.open(path, "w") as tar:
            for entry in entries:
                entry = tarfile.TarInfo(entry) if isinstance(entry, str) else entry
                tar.addfile(entry, io.BytesIO(b"x" * entry.size))
        return path

    def test_round_trip_leaves_out_what_the_job_can_make_again(self):
        archive = job_archive.pack("parcel", ["scratch/*.wav"])
        self.assertIn(local_sha(archive), self.log.getvalue())
        results, stayed = job_archive.install("parcel", archive, local_sha(archive).upper(), self.home)
        self.assertEqual(
            self.files(self.home),
            {"job.json", "report.md", "voices/speaker.wav", "scratch/probe.py", "bulk/logs/run.log"}
            | {"bulk/split/parts.json", "parts/01/script.json", "parts/01/state.json", "parts/01.us/state.json"}
            | {"parts/02/script.json"},
        )
        self.assertEqual((results["new"], stayed), (10, []))
        self.assertIn("2 parts, 1 lines, 1 captions, 0 signs", self.log.getvalue())
        self.assertIn("f" * 64, self.log.getvalue())
        self.assertFalse(list(self.home.glob(".incoming-*")))
        results, _ = job_archive.install("parcel", archive, local_sha(archive), self.home)
        self.assertEqual(results, {"unchanged": 10})

    def test_the_boxs_work_replaces_ours_but_not_our_notes_and_scratch(self):
        self.put("NOTES.md", "the box's")
        for name in ("NOTES.md", "scratch/probe.py", "parts/01/script.json", "scratch/mine.txt"):
            self.put(name, "ours", self.home)
        archive = job_archive.pack("parcel")
        results, stayed = job_archive.install("parcel", archive, local_sha(archive), self.home)
        self.assertEqual(stayed, ["NOTES.md", "scratch/probe.py"])
        self.assertEqual(results["replaced"], 1)
        for name in ("NOTES.md", "scratch/probe.py", "scratch/mine.txt"):
            self.assertEqual((self.home / name).read_text(encoding="utf-8"), "ours")
        self.assertEqual(core.load_json(self.home / "parts/01/script.json"), self.script)

    def test_an_unfinished_job_is_not_packed(self):
        for name, value, reason in (
            ("job.json", {**self.job, "delivered": None}, "isn't delivered"),
            ("job.json", {**self.job, "slug": "other"}, "this is 'other'"),
            ("parts/01/script.json", {**self.script, "ready": False}, "isn't marked ready"),
            ("parts/01.us/state.json", {**self.state, "stage": "rendered"}, "not final in the american"),
            ("parts/01/state.json", {**self.state, "problem": "OVER"}, "not final in the actor"),
            ("parts/01/state.json", {**self.state, "qa_take_hashes": {}}, "checked takes"),
            ("bulk/split/parts.json", {"parts": [{"name": "other-01"}]}, "unexpected part"),
            ("bulk/split/parts.json", {"parts": [{"name": "parcel-03"}]}, "missing script.json"),
        ):
            with self.subTest(reason):
                before = (self.box / name).read_bytes()
                self.put(name, value)
                with self.assertRaisesRegex(ValueError, reason):
                    job_archive.pack("parcel")
                (self.box / name).write_bytes(before)
        self.assertFalse((self.box / "bulk/parcel-archive.tar").exists())
        # Parts from before QA kept receipts, and a job that only subtitles its film.
        self.put("parts/01/state.json", {"stage": "final"})
        job_archive.pack("parcel")
        self.put("job.json", {**self.job, "voices": []})
        (self.box / "parts/01/state.json").unlink()
        job_archive.pack("parcel")

    def test_refuses_entries_that_are_not_plain_files_of_a_job(self):
        link = tarfile.TarInfo("scratch/link")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        folder = tarfile.TarInfo("scratch/folder")
        folder.type = tarfile.DIRTYPE
        for entry in (
            "../job.json",
            "/job.json",
            "scratch/../../x",
            "scratch//x",
            "scratch/a:b",
            "scratch/nul.txt",
            "scratch/dot.",
            "scripts/core.py",
            "bulk/media/film.mp4",
            link,
            folder,
        ):
            with self.subTest(str(entry)):
                archive = self.make_tar("job.json", entry)
                with self.assertRaises(ValueError):
                    job_archive.install("parcel", archive, local_sha(archive), self.home)
        archive = self.make_tar("scratch/a.txt", "scratch/A.txt")
        with self.assertRaisesRegex(ValueError, "two entries"):
            job_archive.install("parcel", archive, local_sha(archive), self.home)
        big = tarfile.TarInfo("scratch/big")
        big.size = 2000
        with patch.object(job_archive, "MAX_BYTES", 1000), self.assertRaisesRegex(ValueError, "unpacks to more"):
            archive = self.make_tar(big)
            job_archive.install("parcel", archive, local_sha(archive), self.home)
        self.assertEqual(self.files(self.home), set())

    def test_a_wrong_hash_or_an_incomplete_archive_installs_nothing(self):
        archive = job_archive.pack("parcel")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            job_archive.install("parcel", archive, "0" * 64, self.home)
        with self.assertRaisesRegex(ValueError, "'parcel'"):
            job_archive.install("other", archive, local_sha(archive), self.home)
        archive = self.make_tar("report.md")
        with self.assertRaisesRegex(ValueError, "missing job.json"):
            job_archive.install("parcel", archive, local_sha(archive), self.home)
        self.assertEqual(self.files(self.home), set())
        self.assertFalse(list(self.home.iterdir()))


if __name__ == "__main__":
    unittest.main()
