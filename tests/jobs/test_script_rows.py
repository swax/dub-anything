"""dub.py write: a script as rows of text, to and from script.json."""

import argparse
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing import core
from dubbing.jobs import script_rows
from dubbing.rendering import cli

PAIR = ("ja", "en")
CAST = {
    "anna": {"ref_text": "Identity."},
    "anna_fb": {"ref_text": "Plain talk.", "register_of": "anna", "register": "conversation"},
    "anna_calm": {"ref_text": "Quiet talk.", "register_of": "anna", "register": "calm"},
    "ben": {"ref_text": "Identity."},
}
ROWS = """
# Anna comes home
4.5 6 ben | おかえり | Welcome back! | listen=said off screen; could be the neighbour
1 2.25 anna | ただいま | I'm home!
7 8 anna | ただいま。 | I'm home. | line_ref=false; speed=1.1; attenuate_db=6
cap 9 10 | ハロー | Hello
sign 11 14.5 0.2,0.1,0.8,0.3 | 春の\\n市 | Spring\\nFair | place=below; box_end=[0.1, 0.1, 0.7, 0.3]
free 20 30 0.4
layout 11 14.5 | top=0.6
render predict_speed=false
"""


class BuildTests(unittest.TestCase):
    def test_rows_become_a_script_in_order_with_settings_from_the_cast(self):
        script = script_rows.build(ROWS, PAIR, CAST)
        self.assertEqual([line["start"] for line in script["lines"]], [1, 4.5, 7])
        self.assertEqual(
            script["lines"][0], {"start": 1, "end": 2.25, "voice": "anna", "ja": "ただいま", "text": "I'm home!"}
        )
        self.assertEqual(script["lines"][1]["listen"], "said off screen; could be the neighbour")
        self.assertEqual(script["lines"][2]["take"], 2)  # the same words from the same voice
        self.assertIs(script["lines"][2]["line_ref"], False)
        self.assertEqual(script["lines"][2]["attenuate_db"], 6)
        self.assertEqual(script["captions"], [{"start": 9, "end": 10, "ja": "ハロー", "text": "Hello"}])
        sign = script["signs"][0]
        self.assertEqual((sign["text"], sign["box"], sign["place"]), ("Spring\nFair", [0.2, 0.1, 0.8, 0.3], "below"))
        self.assertEqual(sign["box_end"], [0.1, 0.1, 0.7, 0.3])
        self.assertEqual(script["voice_free"], [{"start": 20, "end": 30, "fade": 0.4}])
        self.assertEqual(script["subtitle_layout"], [{"start": 11, "end": 14.5, "top": 0.6}])
        self.assertEqual(script["render"]["fallback_voices"], {"anna": "anna_fb"})  # the conversation, not the calm one
        self.assertIs(script["render"]["line_ref"], True)
        self.assertIs(script["render"]["ref_prefix"], False)
        self.assertIs(script["render"]["predict_speed"], False)

    def test_a_fallback_of_another_register_serves_a_voice_without_a_conversation(self):
        calm = {"anna": CAST["anna"], "anna_calm": CAST["anna_calm"]}
        self.assertEqual(script_rows.fallbacks({"anna", "ben"}, calm), {"anna": "anna_calm"})
        self.assertEqual(script_rows.fallbacks({"anna"}, calm | CAST), {"anna": "anna_fb"})

    def test_a_script_without_lines_keeps_the_original_audio(self):
        self.assertEqual(script_rows.build("# promos\n", PAIR, CAST), {"lines": []})

    def test_every_unreadable_row_is_named(self):
        bad = "\n".join([
            "1 2 carl | あ | Hi",
            "1 2 anna | あ | Hi | linref=false",
            "1 two anna | あ | Hi",
            "1 2 anna | あ |",
            "1 2 anna | Hi",
            "cap 1 2 anna | あ | Hi",
            "render fill",
            "3 4 anna | い | Fine.",
        ])  # fmt: skip
        with self.assertRaises(script_rows.RowError) as error:
            script_rows.build(bad, PAIR, CAST)
        said = str(error.exception).splitlines()
        self.assertEqual([line.split(":")[0] for line in said], [f"row {n}" for n in range(1, 8)])
        self.assertIn("no voice 'carl'", said[0])
        self.assertIn("unknown field 'linref'", said[1])
        self.assertIn("no translation yet", said[3])

    def test_take_numbers_skip_the_ones_given(self):
        lines = [
            {"voice": "anna", "text": "Yes."},
            {"voice": "anna", "text": "Yes!", "take": 2},
            {"voice": "anna", "text": "yes"},
            {"voice": "ben", "text": "Yes."},
        ]
        script_rows.number_takes(lines)
        self.assertEqual([line.get("take") for line in lines], [None, 2, 3, None])

    def test_words_stay_words_and_settings_become_values(self):
        found = script_rows.extras("text_us=1984; take=3; note=5; subtitle=true", "line")
        self.assertEqual(found, {"text_us": "1984", "take": 3, "note": "5", "subtitle": "true"})


class ShortRowTests(unittest.TestCase):
    """Rows that name a line of the draft by its start."""

    DRAFT = [
        {"start": 1.0, "end": 2.25, "ja": "ただいま", "voice": "ben"},
        {"start": 4.5, "end": 6.0, "ja": "おかえり"},
        {"start": 7.12, "end": 8.0, "ja": "寒かった"},
        {"start": 8.2, "end": 9.4, "ja": "でしょ"},
        {"start": 11.0, "end": 12.0, "ja": "ハロー"},
        {"start": 13.0, "end": 13.4, "ja": "ふふ"},
    ]
    ROWS = """
1 anna | I'm home!
4.5 4.4- ben | おかえり。 | Welcome back! | listen=off screen
7.12+8.2 -9.6 ben | Cold out, wasn't it?
11 cap | Hello
13 -
"""

    def test_take_the_window_and_the_original_from_the_draft(self):
        script = script_rows.build(self.ROWS, PAIR, CAST, draft=self.DRAFT)
        whole = """
1 2.25 anna | ただいま | I'm home!
4.4 6 ben | おかえり。 | Welcome back! | listen=off screen
7.12 9.6 ben | 寒かったでしょ | Cold out, wasn't it?
cap 11 12 | ハロー | Hello
"""
        self.assertEqual(script, script_rows.build(whole, PAIR, CAST))
        spanish = [{**line, "es": "hola"} for line in self.DRAFT]
        merged = script_rows.build(self.ROWS, ("es", "en"), CAST, draft=spanish)["lines"][2]
        self.assertEqual(merged["es"], "hola hola")

    def test_no_line_of_the_draft_is_forgotten(self):
        rows = self.ROWS.replace("4.5 4.4- ben", "4.4 5.3 ben").replace("13 -\n", "")
        with self.assertRaises(script_rows.RowError) as error:
            script_rows.build(rows, PAIR, CAST, draft=self.DRAFT)
        self.assertEqual(str(error.exception), "no row for the draft's 13 13.4 | ふふ")  # half of 4.5 has a whole row
        whole = "1 2.25 anna | ただいま | I'm home!"
        self.assertEqual(len(script_rows.build(whole, PAIR, CAST, draft=self.DRAFT)["lines"]), 1)

    def test_what_cannot_be_read_or_found_is_named(self):
        for short, reason in (
            ("4.6 ben | Hi", "no line of the draft starts at 4.6"),
            ("4.5 | Hi", "expected one voice"),
            ("4.5 ben anna | Hi", "expected one voice"),
            ("4.5 cap ben | Hi", "expected no voice beside cap"),
            ("4.5 - | Hi", "no text"),
            ("4.5 ben", "expected | text"),
            ("4.5 ben | おかえり | Hi | listen=x | y", "expected | text"),
            ("4.5 ben | おかえり |", "no translation yet"),
            ("1 ben | Hi", "has a row already"),
            ("8.2+4.5 ben | Hi", "4.5 comes before 8.2"),
        ):
            rows = self.ROWS.replace("4.5 4.4- ben | おかえり。 | Welcome back! | listen=off screen", short)
            with self.subTest(short), self.assertRaises(script_rows.RowError) as error:
                script_rows.build(rows, PAIR, CAST, draft=self.DRAFT)
            self.assertIn(reason, str(error.exception))
        with self.assertRaisesRegex(script_rows.RowError, "no draft"):
            script_rows.build("4.5 ben | Hi", PAIR, CAST)


class RoundTripTests(unittest.TestCase):
    def test_exported_rows_build_the_same_script(self):
        script = script_rows.build(ROWS, PAIR, CAST)
        rows = script_rows.rows_of({**script, "ready": True, "rows": "stamp"}, PAIR, CAST)
        self.assertEqual(script_rows.build(rows, PAIR, CAST), script)
        self.assertNotIn("take=", rows)  # numbered again on the way back
        self.assertNotIn("fallback_voices", rows)
        self.assertIn("render predict_speed=false", rows)


class DraftTests(unittest.TestCase):
    def test_draft_shows_other_hearings_only_where_they_differ(self):
        draft = {"lines": [
            {"start": 1.0, "end": 2.0, "ja": "ただいま", "voice": "anna", "score": 0.71, "alt": "ben", "alt_score": 0.4},
            {"start": 3.0, "end": 4.0, "ja": "おかえり", "recovered": True},
            {"start": 5.0, "end": 6.0, "ja": "変わった"},
        ]}  # fmt: skip
        second = {"lines": [
            {"start": 1.0, "end": 2.0, "ja": "ただいま", "heard": {"one": ["ただいま", 0.0], "two": ["ただ今日", 0.4]}},
            {"start": 5.0, "end": 6.0, "ja": "an older draft", "heard": {"one": ["x", 1.0]}},
        ]}  # fmt: skip
        self.assertEqual(
            script_rows.draft_rows(draft, second, "ja").splitlines(),
            [
                "1 2 anna | ただいま | ",
                "#   voice 0.71, ben 0.40  two: ただ今日",
                "3 4 ? | おかえり | ",
                "#   recovered",
                "5 6 ? | 変わった | ",
            ],
        )

    def test_draft_shows_pauses_shots_and_speech_no_line_holds(self):
        draft = {"lines": [
            {"start": 1.0, "end": 4.0, "ja": "ただいま おかえり"},
            {"start": 6.0, "end": 7.0, "ja": "どうだい"},
        ]}  # fmt: skip
        spans = [(1.0, 1.9), (2.05, 2.4), (2.9, 4.05), (4.6, 5.2), (5.5, 5.6), (6.0, 7.0), (8.0, 9.5)]
        self.assertEqual(
            script_rows.draft_rows(draft, None, "ja", spans, [0.0, 2.62, 4.02, 6.95, 8.4]).splitlines(),
            [
                "1 4 ? | ただいま おかえり | ",
                "#   speech 1.00-2.40, 2.90-4.05  shot 0.0, 2.6",
                "#   speech 4.60-5.20 is in no line  shot 4.0",
                "6 7 ? | どうだい | ",
                "#   shot 4.0",
                "#   speech 8.00-9.50 is in no line  shot 7.0, 8.4",
            ],
        )

    def test_draft_shows_how_long_a_translation_to_write(self):
        draft = {"lines": [
            {"start": 1.0, "end": 2.0, "ja": "ただいま", "voice": "anna", "score": 0.71},
            {"start": 3.0, "end": 4.0, "ja": ""},
        ]}  # fmt: skip
        self.assertEqual(
            script_rows.draft_rows(draft, None, "ja", budgets=[(14, 22), None]).splitlines(),
            ["1 2 anna | ただいま | ", "#   fits 14 letters, at most 22  voice 0.71", "3 4 ? |  | "],
        )


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.part = self.root / "sample-01"
        self.part.mkdir()
        (self.part / "segments.json").write_text(json.dumps({"job_id": "x", "source_lang": "ja"}), encoding="utf-8")
        self.rows, self.script = self.part / "script.txt", self.part / "script.json"
        self.rows.write_text("1 2 anna | ただいま | I'm home!\n", encoding="utf-8")
        self.enterContext(patch.object(core, "WORK", self.root))
        self.enterContext(patch.object(script_rows, "load_voices", return_value=CAST))
        self.enterContext(patch.object(script_rows, "pair_of", return_value=PAIR))

    def write(self, **options):
        args = argparse.Namespace(
            **{"parts": ["sample-01"], "draft": False, "export": False, "force": False, **options}
        )
        with contextlib.redirect_stdout(io.StringIO()) as printed, self.assertRaises(SystemExit) as stop:
            script_rows.cmd_write(args)
        return stop.exception.code, printed.getvalue()

    def load(self):
        return json.loads(self.script.read_text(encoding="utf-8"))

    def test_rebuilds_over_its_own_script_but_not_over_edits_by_hand(self):
        self.assertEqual(self.write()[0], 0)
        moved = self.load()
        moved["ready"] = True
        moved["lines"][0]["start"] = 1.12  # audio.py edges moved a window
        self.script.write_text(json.dumps(moved), encoding="utf-8")
        self.rows.write_text("1 2 anna | ただいま | Hello, I'm home!\n", encoding="utf-8")
        self.assertEqual(self.write()[0], 0)
        self.assertEqual(self.load()["lines"][0]["text"], "Hello, I'm home!")
        self.assertNotIn("ready", self.load())  # to be checked again

        edited = self.load()
        edited["lines"][0]["text"] = "Hi, I'm home!"
        self.script.write_text(json.dumps(edited), encoding="utf-8")
        code, said = self.write()
        self.assertEqual(code, 1)
        self.assertIn("edited by hand", said)
        self.assertEqual(self.load()["lines"][0]["text"], "Hi, I'm home!")
        self.assertEqual(self.write(export=True)[0], 1)  # nor over the rows unasked
        self.assertEqual(self.write(export=True, force=True)[0], 0)
        self.assertEqual(self.rows.read_text(encoding="utf-8"), "1 2 anna | ただいま | Hi, I'm home!\n")
        self.assertEqual(self.write(force=True)[0], 0)

    def test_new_signs_keep_the_dialogue_as_it_was_checked(self):
        line, sign = "1 2 anna | ただいま | I'm home!\n", "sign 1 3 0.4,0.1,0.6,0.2 | 駅 | Station\n"
        self.write()
        checked = self.load()
        checked["ready"] = True
        checked["lines"][0]["start"] = 1.12  # audio.py edges moved a window
        self.script.write_text(json.dumps(checked), encoding="utf-8")
        for rows, signs in ((line + sign, 1), (line + sign.replace("Station", "The station"), 1), (line, 0)):
            self.rows.write_text(rows, encoding="utf-8")
            code, said = self.write()
            self.assertEqual((code, "still ready" in said), (0, True))
            self.assertEqual(self.load()["lines"], checked["lines"])
            self.assertEqual(len(self.load().get("signs", [])), signs)
        self.rows.write_text(line.replace("1 2", "0.9 2"), encoding="utf-8")  # a window moved in the rows
        self.write()
        self.assertEqual(self.load()["lines"][0]["start"], 0.9)
        self.assertNotIn("ready", self.load())

    def test_what_no_row_writes_stays_in_the_script(self):
        line = "1 2 anna | ただいま | I'm home!\n"
        self.rows.write_text(line + "render dips=false\n", encoding="utf-8")
        self.write()
        sign = {"start": 1, "end": 2, "text": "Station", "box": [0.1, 0.1, 0.3, 0.2]}  # as media.py signs --set
        added = {"notes": "quiet", "room_tone": [], "signs": [sign]}
        script = {**self.load(), **added, "ready": True}
        script["render"] |= {"predict_speed": False, "ambience": []}
        self.script.write_text(json.dumps(script), encoding="utf-8")
        self.rows.write_text(line.replace("home", "back"), encoding="utf-8")
        for _ in range(2):
            self.assertEqual(self.write()[0], 0)
            built = self.load()
            self.assertEqual({name: built.get(name) for name in added}, added)
            self.assertEqual((built["render"]["ambience"], built["render"]["predict_speed"]), ([], False))
            self.assertTrue(built["render"]["dips"])  # its row is gone
            self.assertNotIn("ready", built)
        self.rows.write_text(line + "render predict_speed=true\n", encoding="utf-8")  # the default, said by a row
        self.write()
        self.assertTrue(self.load()["render"]["predict_speed"])
        self.rows.write_text(line + "sign 1 2 0.1,0.1,0.3,0.2 | 駅 | Stop\n", encoding="utf-8")
        code, said = self.write()
        self.assertEqual((code, "edited by hand" in said), (1, True))  # rather than one of the two signs lost

    def test_rows_that_never_reached_the_script_are_noticed(self):
        self.write()
        self.assertEqual(script_rows.unwritten("sample-01", self.load()), [])
        rows = self.rows.read_text(encoding="utf-8")
        self.rows.write_text("# a remark\n" + rows.replace(" | ", "  |  "), encoding="utf-8")
        self.assertEqual(script_rows.unwritten("sample-01", self.load()), [])
        self.rows.write_text(rows.rstrip() + " | sped=1\n", encoding="utf-8")
        self.assertEqual(self.write()[0], 1)  # refused, so script.json still holds the old wording
        self.assertIn("scripts/dub.py write sample-01", script_rows.unwritten("sample-01", self.load())[0])
        self.assertEqual(script_rows.unwritten("sample-01", {**self.load(), "rows": "a b"}), [])  # written before this
        self.rows.unlink()
        self.assertEqual(script_rows.unwritten("sample-01", self.load()), [])

    def test_short_rows_are_written_again_when_the_draft_hears_otherwise(self):
        draft, line = self.part / "draft.json", {"start": 1, "end": 2, "ja": "ただいま", "voice": "ben"}
        draft.write_text(json.dumps({"lines": [line]}), encoding="utf-8")
        self.rows.write_text("1 anna | I'm home!\n", encoding="utf-8")
        self.assertEqual(self.write()[0], 0)
        self.assertEqual(
            self.load()["lines"], [{"start": 1, "end": 2, "voice": "anna", "ja": "ただいま", "text": "I'm home!"}]
        )
        draft.write_text(json.dumps({"lines": [{**line, "voice": "anna", "score": 0.7}]}), encoding="utf-8")
        self.assertEqual(script_rows.unwritten("sample-01", self.load()), [])  # the cast grew
        draft.write_text(json.dumps({"lines": [{**line, "end": 2.4}]}), encoding="utf-8")
        self.assertEqual(len(script_rows.unwritten("sample-01", self.load())), 1)

    def test_an_unreadable_row_writes_nothing(self):
        self.rows.write_text("1 2 anna | ただいま | I'm home! | sped=1\n", encoding="utf-8")
        code, said = self.write()
        self.assertEqual(code, 1)
        self.assertIn("row 1: unknown field 'sped'", said)
        self.assertFalse(self.script.exists())

    def test_a_backwards_window_is_refused_before_it_is_written(self):
        self.rows.write_text("3 2 anna | ただいま | I'm home!\n", encoding="utf-8")
        self.assertEqual(self.write()[0], 1)
        self.assertFalse(self.script.exists())

    def test_writing_never_waits_for_the_gpu(self):
        with (
            patch.object(cli, "hold_gpu") as hold,
            patch.object(sys, "argv", ["dub.py", "write", "sample-01", "--draft"]),
            contextlib.redirect_stderr(io.StringIO()),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.suppress(SystemExit),
        ):
            cli.main()
        hold.assert_not_called()

    def test_names_the_voices_without_a_fallback(self):
        self.rows.write_text("1 2 anna | ただいま | I'm home!\n3 4 ben | おう | Hey.\n", encoding="utf-8")
        code, said = self.write()
        self.assertEqual(code, 0)
        self.assertIn("2 lines", said)
        self.assertIn("no fallback voice in the cast for ben", said)


if __name__ == "__main__":
    unittest.main()
