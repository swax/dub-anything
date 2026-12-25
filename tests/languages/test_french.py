"""French source support: what two transcripts are compared by, QA and subtitles."""

import pathlib
import sys
import unittest

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.languages import ISO3, LANGUAGES, NAMES, OTHERS, pair_of

fr = LANGUAGES["fr"]


class FrenchSourceTests(unittest.TestCase):
    def test_module_replaces_the_captioned_only_entry(self):
        self.assertNotIn("fr", OTHERS)
        self.assertEqual((NAMES["fr"], ISO3["fr"]), ("French", "fra"))
        self.assertEqual(pair_of({"source_lang": "fr", "target_lang": "en"}), ("fr", "en"))
        self.assertEqual(len(fr.SECOND_OPINIONS), 2)

    def test_units_ignore_accents_ligatures_and_apostrophe_style(self):
        self.assertEqual(fr.units("Ma sœur, l’été !"), fr.units("ma soeur l'ete"))
        self.assertEqual(fr.units("MUSÉE FERMÉ"), ["musee", "ferme"])
        self.assertNotEqual(fr.units("je veux"), fr.units("je peux"))

    def test_a_missed_elision_costs_one_word(self):
        from dubbing.audio.second import dist

        self.assertAlmostEqual(dist("j'ai vu l'homme", "j'ai vu homme", "fr"), 1 / 5)

    def test_reference_window_check_ignores_french_punctuation(self):
        from dubbing.casting.references import bare

        self.assertEqual(bare("« Où es-tu ? » L’été, là-bas…"), bare("ou es tu l'ete la bas"))

    def test_stock_phrases_are_flagged_and_dialogue_is_not(self):
        from dubbing.audio.draft import hallucination

        for text in (
            "Sous-titres réalisés para la communauté d'Amara.org",
            "Sous-titrage Société Radio-Canada",
            "Sous-titrage ST' 501",
            "Merci d'avoir regardé cette vidéo !",
            "Merci d’avoir regardé cette vidéo !",
        ):
            with self.subTest(text=text):
                self.assertTrue(hallucination(text, "fr"))
        self.assertFalse(hallucination("Merci, monsieur.", "fr"))
        self.assertFalse(hallucination("Merci.", "fr"))
        self.assertFalse(hallucination("Au revoir.", "fr"))
        for text in ("Merci.", "Au revoir."):
            with self.subTest(text=text):
                self.assertTrue(hallucination(text, "fr", recovered=True))


class FrenchCompareTests(unittest.TestCase):
    def test_numbers_match_in_digits_or_words(self):
        for written, digits in (
            ("vingt et un", "21"),
            ("soixante-dix", "70"),
            ("quatre-vingt-onze", "91"),
            ("cent cinquante mille", "150 000"),
            ("deux virgule cinq", "2,5"),
        ):
            with self.subTest(digits=digits):
                self.assertEqual(fr.compare(f"il en a {written} chez lui", f"il en a {digits} chez lui"), ([], 1))

    def test_changed_numbers_and_negations_are_flagged(self):
        notes, _ = fr.compare("Nous avons soixante chaises ici", "Nous avons seize chaises ici")
        self.assertTrue(any("number differs" in n for n in notes))
        self.assertIn("negation differs", fr.compare("Je sais où il est.", "Je sais pas où il est.")[0])

    def test_a_dropped_ne_is_not_a_changed_meaning(self):
        notes, _ = fr.compare("Je ne sais pas où il est parti.", "Je sais pas où il est parti.")
        self.assertNotIn("negation differs", notes)

    def test_abbreviated_titles_and_the_elided_pronoun(self):
        self.assertEqual(fr.words("M. Dupont m'appelle"), ["monsieur", "dupont", "m", "appelle"])
        self.assertEqual(fr.compare("Madame Petit est là", "Mme Petit est là"), ([], 1))


class FrenchSubtitleTests(unittest.TestCase):
    def test_a_break_never_strands_a_mark(self):
        text = "Est-ce que tu es vraiment sûr de toi ? Je ne crois pas que ce soit lui !"
        shown = fr.subtitle(text)
        self.assertEqual(shown.count("\n"), 1)
        self.assertEqual(shown.replace("\n", " ").replace("\u00a0", " "), text)
        self.assertFalse(any(line[0] in "?!:;»" for line in shown.split("\n")))

    def test_quotation_marks_keep_their_words(self):
        self.assertEqual(fr.subtitle("« Bonjour »"), "«\u00a0Bonjour\u00a0»")


if __name__ == "__main__":
    unittest.main()
