"""The drink's pronunciation cue must not change the ordinary English idiom."""

import pathlib
import sys
import unittest

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.languages import en


class BeveragePronunciationTests(unittest.TestCase):
    def test_the_drink_has_two_syllables_without_rewriting_the_idiom(self):
        self.assertEqual(
            en.speakable("Saké, please. For her sake, wait. It costs 150,000 yen."),
            "sah-kay, please. For her sake, wait. It costs 150000 yen.",
        )
        self.assertEqual(en.speakable("Sake\u0301, please."), "sah-kay, please.")

    def test_a_class_number_reaches_the_engine_apart_from_its_letter(self):
        self.assertEqual(en.speakable("A D51 number plate! And a C62 gauge."), "A D 51 number plate! And a C 62 gauge.")
        # Plurals, words and longer codes stay as they were.
        self.assertEqual(en.speakable("The D51s, a 2nd try, the 1999 run."), "The D51s, a 2nd try, the 1999 run.")

    def test_romanized_japanese_macrons_reach_the_engine_as_plain_vowels(self):
        self.assertEqual(en.speakable("Mr. Bōda drove to Tōkyō."), "Mr. Boda drove to Tokyo.")
        self.assertEqual(en.speakable("Mr. Bōda."), "Mr. Boda.")  # a decomposed macron too

    def test_qa_hears_names_with_macrons_as_their_plain_spelling(self):
        self.assertEqual(en.compare("Mr. Bōda is strict.", "Mr. Boda is strict.")[0], [])
        self.assertEqual(en.words("Café Bōda"), ["cafe", "boda"])

    def test_qa_accepts_the_beverage_spellings(self):
        for heard in (
            "Two bottles of sake.",
            "Two bottles of sah-kay.",
            "Two bottles of sa kay.",
            "Two bottles of sake\u0301.",
        ):
            with self.subTest(heard=heard):
                self.assertEqual(en.compare("Two bottles of saké.", heard)[0], [])

    def test_the_pronunciation_alias_does_not_hide_meaning_changes(self):
        self.assertTrue(en.compare("Two bottles of saké.", "Three bottles of sake.")[0])
        self.assertTrue(en.compare("Do not drink saké.", "Do drink sake.")[0])


class EnglishHearings(unittest.TestCase):
    def test_a_word_that_sounds_the_same_is_the_same(self):
        for want, got in [
            ("Say, you two.", "Say you too."),
            ("Me too!", "Me two."),
            ("Not next door, hear?", "Not next door, here."),
            ("I know.", "I no."),
            ("Four days, no more.", "For days know more."),
        ]:
            with self.subTest(got=got):
                self.assertEqual(en.compare(want, got), ([], 1.0))

    def test_a_rude_word_the_line_does_not_have_is_flagged(self):
        want = "Please sit down, all of you, and we'll begin in just a minute."
        self.assertEqual(en.compare(want, want.replace("sit", "shit"))[0], ["rude word: 'shit'"])
        self.assertEqual(en.compare("Oh, shit! Run!", "Oh shit, run!")[0], [])

    def test_another_number_or_a_missing_one_still_shows(self):
        for want, got in [
            ("Four days.", "Five days."),
            ("You two, come in.", "You, come in."),
            ("It takes two hours.", "It takes to do ours."),
        ]:
            with self.subTest(got=got):
                self.assertTrue(any(note.startswith("number differs") for note in en.compare(want, got)[0]))

    def test_currency_symbol_uses_the_requested_unit(self):
        for want, got in [
            ("Thirty yen.", "¥30."),
            ("Nine hundred yuan, please.", "￥ 900, please."),
            ("One thousand yen.", "¥1,000"),
            ("Nine yen.", "¥9 yen."),
            ("I paid six yen and seven yen.", "I paid ¥6 and ¥7."),
        ]:
            with self.subTest(got=got):
                self.assertEqual(en.compare(want, got), ([], 1.0))

    def test_keep_wrong_prices_units_and_extra_words_visible(self):
        for got in ["¥40", "¥30 yuan", "¥30.50", "¥30 now"]:
            with self.subTest(got=got):
                self.assertTrue(en.compare("Thirty yen.", got)[0])
        self.assertTrue(en.compare("Three yen and five yuan", "¥3 and ¥5")[0])

    def test_spelling_of_an_exclamation(self):
        self.assertEqual(en.compare("Damn it, come on!", "Dammit, come on!"), ([], 1.0))
        self.assertEqual(en.compare("All right, I will.", "Alright, I will."), ([], 1.0))
        self.assertTrue(en.compare("Damn it!", "Dammit, no!")[0])


if __name__ == "__main__":
    unittest.main()
