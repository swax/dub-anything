"""Independent writers must agree about hashes, lock contention and failed checkpoints."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))
from dubbing import fileops


class FileOperations(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "sample"

    def test_full_and_partial_hashes_match_the_existing_receipts(self):
        data = bytes(range(256)) * 8192
        self.path.write_bytes(data)
        for start, count in [(0, None), (1, None), (18, 0), (31, 1500000), (len(data) - 2, 5)]:
            with self.subTest(start=start, count=count):
                part = data[start:] if count is None else data[start : start + count]
                self.assertEqual(fileops.file_sha256(self.path, start, count), hashlib.sha256(part).hexdigest())
        self.assertEqual(fileops.take_fingerprint(self.path), hashlib.sha1(data).hexdigest()[:16])

    def test_failed_checkpoint_leaves_only_the_previous_receipt(self):
        previous = {"phase": "running", "text": "día"}
        fileops.save_checkpoint(self.path, previous)
        with patch.object(Path, "replace", side_effect=PermissionError), patch("time.sleep"):
            with self.assertRaises(PermissionError):
                fileops.save_checkpoint(self.path, {"phase": "finished"})
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(
            self.path.read_text(encoding="utf-8"), json.dumps(previous, ensure_ascii=False, indent=2) + "\n"
        )

    def test_lock_excludes_another_writer_and_releases_after_failure(self):
        with self.assertRaisesRegex(ValueError, "interrupted"):
            with fileops.exclusive_lock(self.path):
                with self.assertRaises(BlockingIOError), fileops.exclusive_lock(self.path, wait=False):
                    self.fail("two writers entered at once")
                raise ValueError("interrupted")
        with fileops.exclusive_lock(self.path, wait=False):
            pass

    def test_unrelated_io_error_is_not_treated_as_contention(self):
        with patch.object(fileops, "try_lock", side_effect=OSError("disk error")), patch("time.sleep") as sleep:
            with self.assertRaisesRegex(OSError, "disk error"), fileops.exclusive_lock(self.path):
                self.fail("lock should have failed")
            sleep.assert_not_called()
