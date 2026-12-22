"""Review relative changes in delivery without changing takes or reference routing."""

import contextlib
import io
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.casting import register


class RegisterReviewTests(unittest.TestCase):
    def test_largest_shifts_in_both_directions_use_the_render_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp)
            settings = {"q": {"fallback_voice": "reader_calm"}, "h": {"line_ref": "cut"}, "r": {}}
            (path / "rendered.json").write_text(json.dumps(settings), encoding="utf-8")
            line = dict(voice="reader", text="Over here.", start=1.5, fallback_voice="unrendered")
            rows = [
                ("demo-01", 0, line, "r", 0, 0.4),
                ("demo-01", 1, line, "q", 1.2, -0.2),
                ("demo-01", 2, line, "h", -1.3, 0.5),
                ("demo-01", 3, line, "missing", -0.3, 0.4),
            ]
            with (
                patch.object(register, "part_dir", return_value=path) as folder,
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                register.show_review(rows, 3)
            folder.assert_called_once_with("demo-01")
            report = out.getvalue().splitlines()
            self.assertEqual(len(report), 4)
            self.assertIn("demo-01 L02 1.50 reader source -1.30 -> take +0.50 (+1.80) [own line]", report[1])
            self.assertIn("(-1.40) [fallback reader_calm]", report[2])
            self.assertIn("[unknown]", report[3])
            self.assertNotIn("unrendered", out.getvalue())

    def test_check_uses_only_the_current_pairs_and_is_opt_in(self):
        def feat(i):
            return {"pitch": i, "level": i, "effort": i}

        lines = [("demo-01", i, {"voice": "a", "text": str(i)}, feat(i)) for i in range(10)]
        show = types.SimpleNamespace(
            lines={"a": lines}, norm={"a": register.norms([feat(i) for i in range(10)])}, fam={"a": ["a"]}
        )
        with (
            patch.object(register, "Show", return_value=show),
            patch.object(register, "part_dir", return_value=pathlib.Path(".")),
            patch.object(register, "load_json", return_value={"job_id": "demo"}),
            patch.object(register, "line_id", side_effect=lambda line: line["text"]),
            patch.object(register, "langs", return_value=("ja", "en")),
            patch.object(
                register,
                "take_wav",
                side_effect=lambda job, sid, lang: types.SimpleNamespace(exists=lambda: sid != "4", sid=sid),
            ),
            patch.object(register, "decode_audio"),
            patch.object(register, "features", side_effect=[feat(i) for i in range(9)] * 2),
            patch.object(register, "show_review") as review,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            register.cmd_check(types.SimpleNamespace(clips=["demo-01"], review=0))
            review.assert_not_called()
            register.cmd_check(types.SimpleNamespace(clips=["demo-01"], review=3))
            rows, limit = review.call_args.args
            self.assertEqual(limit, 3)
            self.assertEqual([(i, sid) for _, i, _, sid, _, _ in rows], [(i, str(i)) for i in range(10) if i != 4])
