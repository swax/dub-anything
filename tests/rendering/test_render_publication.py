"""Failed attempts must not relabel the settings of published takes."""

import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.rendering.pacing import record_published_settings


class PublishedSettingsTests(unittest.TestCase):
    def record(self, rendered, *, published, modified=10, regen=None):
        wav = SimpleNamespace(exists=lambda: True, stat=lambda: SimpleNamespace(st_mtime=modified))
        with patch("dubbing.core.take_wav", return_value=wav):
            record_published_settings(
                rendered,
                {"a": {"speed": 0.8}, "b": {"speed": 1.1}},
                "job",
                "en",
                10,
                regen,
                published=published,
            )

    def test_failed_request_keeps_settings_even_for_recent_files(self):
        rendered = {"a": {"speed": 1.0}}
        self.record(rendered, published=False)
        self.assertEqual(rendered, {"a": {"speed": 1.0}})

    def test_success_records_the_takes_it_published(self):
        rendered = {"a": {"speed": 1.0}}
        self.record(rendered, published=True)
        self.assertEqual(rendered, {"a": {"speed": 0.8}, "b": {"speed": 1.1}})

    def test_success_can_record_reused_old_takes(self):
        rendered = {}
        self.record(rendered, published=True, modified=0, regen=["a"])
        self.assertEqual(rendered, {"b": {"speed": 1.1}})
