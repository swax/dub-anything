"""say.txt: how a job's voices should say words they would misread."""

import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing import core
from dubbing.jobs import directed_script, fingerprints, say_list, script_rows

PAIR = ("ja", "en")
CAST = {"anna": {"ref_text": "Identity."}}
SAY = {"Miné": "Mee-neh", "Mine": "Mee-nay", "Anneke": "Ah-neh-keh", "Anneke Vos": "Ah-neh-keh Foss"}


class ListTests(unittest.TestCase):
    def test_rows_name_a_word_and_how_it_is_said(self):
        self.assertEqual(say_list.read("# names\n\nMiné | Mee-neh\n Anneke Vos |Ah-neh-keh Foss "),
                         {"Miné": "Mee-neh", "Anneke Vos": "Ah-neh-keh Foss"})  # fmt: skip
        self.assertEqual(say_list.read(None), {})
        for bad in ("Miné", "Miné |", "| Mee-neh", "Miné | Mee-neh | a name"):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "say.txt row 2"):
                say_list.read(f"# names\n{bad}")

    def test_only_whole_words_as_they_are_capitalised(self):
        for text, said in (
            ("Miné's here, Anneke.", "Mee-neh's here, Ah-neh-keh."),
            ("Anneke Vos? Anneke-san!", "Ah-neh-keh Foss? Ah-neh-keh-san!"),  # the longer entry first
            ("That's mine. Mined. Annekes.", "That's mine. Mined. Annekes."),
            ("Mine\u0301!", "Mee-neh!"),  # an accent typed as a character of its own
        ):
            with self.subTest(text):
                self.assertEqual(say_list.respelled(text, SAY), said)
        self.assertEqual(say_list.used("Anneke Vos and Mined", SAY), {k: SAY[k] for k in ("Anneke", "Anneke Vos")})


class RowTests(unittest.TestCase):
    ROWS = "1 2 anna | あ | Hi, Miné!\n3 4 anna | い | Hello.\n5 6 anna | う | Miné? | say=Mee-nay?\n"

    def test_lines_with_a_listed_word_get_a_spelling_for_the_voice(self):
        script = script_rows.build(self.ROWS, PAIR, CAST, SAY)
        self.assertEqual([line.get("say") for line in script["lines"]], ["Hi, Mee-neh!", None, "Mee-nay?"])
        self.assertEqual(script["lines"][0]["text"], "Hi, Miné!")
        rows = script_rows.rows_of(script, PAIR, CAST, SAY)
        self.assertEqual(rows.splitlines(), self.ROWS.splitlines())  # the list's own spelling isn't written out
        self.assertEqual(script_rows.build(rows, PAIR, CAST, SAY), script)

    def test_a_spelling_changes_the_render_but_not_the_american_wording(self):
        line = {"start": 1, "end": 2, "voice": "anna", "text": "Hi, Miné!", "say": "Hi, Mee-neh!"}
        plain = {k: v for k, v in line.items() if k != "say"}
        shas = {fingerprints.script_sha({"lines": [each]}) for each in (line, plain)}
        self.assertEqual(len(shas), 2)
        own = directed_script.derived_script({"lines": [{**line, "text_us": "Hey there!"}]}, "american")["lines"][0]
        self.assertEqual((own["text"], "say" in own), ("Hey there!", False))
        self.assertIn("lines[0].say", directed_script.ready_problems({"lines": [{**line, "say": " "}]}, CAST)[0])

    def test_a_new_spelling_leaves_the_parts_without_the_word_as_they_are(self):
        root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        job = root / "jobs" / "sample"
        for part, text in (("01", "Hi, Miné!"), ("02", "That's mine.")):
            (job / "parts" / part).mkdir(parents=True)
            (job / "parts" / part / "script.txt").write_text(f"1 2 anna | あ | {text}\n", encoding="utf-8")
        (job / "job.json").write_text(json.dumps({"source_lang": "ja"}), encoding="utf-8")
        self.enterContext(patch.object(core, "WORK", root))
        self.enterContext(patch.dict(core._job, {"slug": None}))
        self.enterContext(patch.object(script_rows, "load_voices", return_value=CAST))
        self.enterContext(patch.object(script_rows, "pair_of", return_value=PAIR))

        def stale():
            scripts = {name: core.load_json(core.part_dir(name) / "script.json") for name in ("sample-01", "sample-02")}
            return [name for name, script in scripts.items() if script_rows.unwritten(name, script)]

        for name in ("sample-01", "sample-02"):
            script_rows.write(name)
        self.assertEqual(stale(), [])
        (job / "say.txt").write_text("Miné | Mee-neh\n", encoding="utf-8")
        self.assertEqual(stale(), ["sample-01"])
        self.assertEqual(script_rows.write("sample-01")["lines"][0]["say"], "Hi, Mee-neh!")
        self.assertEqual(stale(), [])
        (job / "say.txt").write_text("Miné\n", encoding="utf-8")
        script = core.load_json(core.part_dir("sample-01") / "script.json")
        self.assertIn("say.txt row 1", script_rows.unwritten("sample-01", script)[0])
        with self.assertRaisesRegex(script_rows.RowError, "say.txt row 1"):
            script_rows.write("sample-01")


if __name__ == "__main__":
    unittest.main()
