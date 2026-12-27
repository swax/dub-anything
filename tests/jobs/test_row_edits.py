"""dub.py edit: one list of changes to several parts' rows, all made or none."""

import contextlib
import io
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.jobs import row_edits
from dubbing.jobs.script_rows import RowError
from dubbing.rendering import cli

ROWS = """# at the door
1 2.25 anna | ただいま | I'm home!
4.5 6 ben | おかえり | Welcome back! | listen=off screen; line_ref=false
cap 4.5 6 | ハロー | Hello
free 20 30 0.4
"""


def change(*edits):
    return row_edits.edited(ROWS, edits).splitlines()


class EditTests(unittest.TestCase):
    def test_words_window_or_both(self):
        self.assertEqual(change(("1", "~ Hello!"))[1], "1 2.25 anna | ただいま | Hello!")
        self.assertEqual(change(("1.0", "@ 1.1 2"))[1], "1.1 2 anna | ただいま | I'm home!")
        self.assertEqual(
            change(("4.5", "@ 4.6 6 ~ There you are."))[2],
            "4.6 6 ben | おかえり | There you are. | listen=off screen; line_ref=false",
        )

    def test_fields_are_set_replaced_and_cleared(self):
        self.assertEqual(change(("1", "+ take=2"))[1], "1 2.25 anna | ただいま | I'm home! | take=2")
        self.assertEqual(
            change(("4.5", "+ listen=; take=2"))[2], "4.5 6 ben | おかえり | Welcome back! | line_ref=false; take=2"
        )
        self.assertEqual(change(("4.5", "+ listen=; line_ref="))[2], "4.5 6 ben | おかえり | Welcome back!")

    def test_a_row_that_is_not_spoken_goes_by_its_kind_too(self):
        rows = change(("cap 4.5", "@ 4.7 6 ~ Hi"), ("free 20", "@ 21 30"))
        self.assertEqual(rows[2], ROWS.splitlines()[2])  # the line that starts with the caption
        self.assertEqual(rows[3:], ["cap 4.7 6 | ハロー | Hi", "free 21 30 0.4"])

    def test_one_row_becomes_two_or_none(self):
        rows = change(("1", "1 1.5 anna | ただ | I'm— // 1.6 2.25 anna | いま | home!"), ("4.5", ""))
        self.assertEqual(rows[1:3], ["1 1.5 anna | ただ | I'm—", "1.6 2.25 anna | いま | home!"])
        self.assertEqual(rows[3], "cap 4.5 6 | ハロー | Hello")

    def test_rows_that_take_the_rest_from_the_draft(self):
        rows = "1 anna | I'm home!\n4.5+7 4.4- ben | おかえり | Welcome back! | listen=off screen\n9 -\n"

        def change(at, new):
            return next(r for r in row_edits.edited(rows, [(at, new)]).splitlines() if r not in rows.splitlines())

        self.assertEqual(change("1", "~ Hello!"), "1 anna |  | Hello!")
        self.assertEqual(change("1", "@ 1.1 2"), "1 1.1-2 anna |  | I'm home!")
        self.assertEqual(change("1", "+ take=2"), "1 anna |  | I'm home! | take=2")
        self.assertEqual(change("4.5", "@ 4.6 7.5 ~ Hi!"), "4.5+7 4.6-7.5 ben | おかえり | Hi! | listen=off screen")
        self.assertEqual(change("9", "9 cap | Heh."), "9 cap | Heh.")
        with self.assertRaisesRegex(RowError, "no words to change"):
            change("9", "~ Heh.")

    def test_rows_that_cannot_be_found_or_read_are_refused(self):
        for edits, reason in (
            ([("3", "~ Hello!")], "no rows start at 3"),
            ([("somewhere", "~ Hello!")], "no rows start at somewhere"),
            ([("4.5", "@ 1 6"), ("1", "~ Hello!")], "2 rows start at 1"),
            ([("1", "@ 1.1")], "expected @ and two times"),
            ([("1", "~")], "no words to change"),
            ([("free 20", "~ Hello!")], "no words to change"),
            ([("1", "+ volume=2")], "unknown field 'volume'"),
            ([("1", "Hello!")], "1: expected a start and an end"),
        ):
            with self.subTest(reason), self.assertRaisesRegex(RowError, reason):
                row_edits.edited(ROWS, edits)

    def test_the_list_names_a_part_then_its_edits(self):
        self.assertEqual(
            row_edits.read("# second pass\n05\n1 => ~ Hello!\n\n12\n4.5 =>\n5\n4.5 => ~ Hi => there\n"),
            {"05": [("1", "~ Hello!"), ("4.5", "~ Hi => there")], "12": [("4.5", "")]},
        )
        for text, reason in (("1 => ~ Hello!", "line 1"), ("05\n1 ~ Hello!", "line 2")):
            with self.subTest(text), self.assertRaisesRegex(RowError, reason):
                row_edits.read(text)


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = pathlib.Path(tmp.name)
        for nn in ("05", "06"):
            (self.folder / "parts" / nn).mkdir(parents=True)
            self.rows(nn).write_text(ROWS, encoding="utf-8", newline="\n")
        self.list = self.folder / "edits.txt"

    def rows(self, nn):
        return self.folder / "parts" / nn / "script.txt"

    def run_edit(self, text, *args):
        self.list.write_text(text, encoding="utf-8")
        out = io.StringIO()
        with (
            patch.object(sys, "argv", ["dub.py", "edit", "show", str(self.list), *args]),
            patch.object(row_edits.core, "job_dir", return_value=self.folder),
            contextlib.redirect_stdout(out),
        ):
            cli.main()
        return out.getvalue()

    def test_edits_every_part_and_names_the_ones_to_check(self):
        out = self.run_edit("05\n1 => ~ Hello!\n4.5 => ~ Hi!\n06\n1 =>\n")
        self.assertIn("3 edits made in parts 05 06", out)
        self.assertIn("scripts/qa.py check show-05 show-06", out)
        self.assertIn("| Hello!\n", self.rows("05").read_text(encoding="utf-8"))
        self.assertNotIn(b"\r", self.rows("05").read_bytes())
        self.assertNotIn("ただいま", self.rows("06").read_text(encoding="utf-8"))

    def test_one_bad_edit_leaves_every_file_alone(self):
        with self.assertRaisesRegex(SystemExit, "(?s)part 06: no rows start at 3.*part 07: no .*nothing changed"):
            self.run_edit("05\n1 => ~ Hello!\n06\n3 =>\n07\n1 =>\n")
        for nn in ("05", "06"):
            self.assertEqual(self.rows(nn).read_text(encoding="utf-8"), ROWS)

    def test_another_folder_is_written_from_somewhere_else(self):
        with tempfile.TemporaryDirectory() as other, patch.object(row_edits.core, "save_text") as save:
            path = pathlib.Path(other) / "parts" / "05" / "script.txt"
            path.parent.mkdir(parents=True)
            path.write_text(ROWS, encoding="utf-8")
            out = self.run_edit("05\n1 => ~ Hello!\n", "--folder", other)
        self.assertEqual(save.call_args.args[0], path)
        self.assertNotIn("next:", out)


if __name__ == "__main__":
    unittest.main()
