"""qa.py transcribe: which words of a finished mix belong to which line."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.qa import mix


def lines(*rows):
    return [{"start": start, "end": end, "text": text} for start, end, text in rows]


def word(start, end, text):
    return SimpleNamespace(start=start, end=end, word=text)


def words(*stamped):
    """(start, text) phrases as Whisper's words, 0.2 s apart."""
    return [
        word(start + n * 0.2, start + n * 0.2 + 0.2, f" {text}")
        for start, phrase in stamped
        for n, text in enumerate(phrase.split())
    ]


class ByLineTests(unittest.TestCase):
    def test_a_first_word_stamped_early_goes_to_its_own_line(self):
        script = lines((1, 2, "Mind the step."), (2.3, 3.4, "How far is it?"), (3.6, 4.4, "Not far."))
        heard = words((1.1, "Mind the step. How"), (2.4, "far is it? Not"), (3.8, "far."))
        self.assertEqual(mix.by_line(script, heard), ["Mind the step.", "How far is it?", "Not far."])

    def test_a_line_that_is_not_there_does_not_borrow_the_same_words(self):
        script = lines((1, 1.6, "Yes."), (1.8, 2.6, "Yes, I do."), (2.8, 3.2, "Yes."))
        self.assertEqual(mix.by_line(script, words((1.7, "Yes, I do."))), ["", "Yes, I do.", ""])

    def test_misheard_words_go_to_the_nearest_line_between_their_neighbours(self):
        script = lines((1, 2, "Mind the step."), (4, 5, "Lovely weather."), (6, 7, "Good night."))
        heard = words((1.1, "Mine the step."), (4.1, "Lively whether."), (6.1, "Good night."))
        self.assertEqual(mix.by_line(script, heard), ["Mine the step.", "Lively whether.", "Good night."])

    def test_a_first_word_stamped_long_before_its_line_goes_with_the_words_after_it(self):
        script = lines((1, 2, "Mind the step."), (14, 15, "Did you call?"), (20, 21, "Yes."))
        heard = words((1.1, "Mind the step. Did"), (14.1, "you call?"), (20.1, "Yes."))
        self.assertEqual(mix.by_line(script, heard), ["Mind the step.", "Did you call?", "Yes."])

    def test_words_far_from_every_line_are_nobodys(self):
        script = lines((1, 2, "Mind the step."), (30, 31, "Good night."))
        heard = words((1.1, "Mind the step."), (15, "Good"), (30.1, "Good night."))
        self.assertEqual(mix.by_line(script, heard), ["Mind the step.", "Good night."])

    def test_lines_out_of_order_and_words_without_spaces(self):
        script = lines((3, 4, "そうですね"), (1, 2, "いい天気"))
        heard = [word(1.1, 1.4, "いい"), word(1.4, 1.9, "天気"), word(2.0, 3.2, "そう"), word(3.2, 3.8, "ですね")]
        self.assertEqual(mix.by_line(script, heard), ["そうですね", "いい天気"])

    def test_an_unknown_word_goes_by_where_it_ends(self):
        script = lines((1, 2, "Mind the step."), (2.3, 3.4, "Aw, that's no good."))
        heard = [*words((1.1, "Mind the step.")), word(1.7, 2.5, " Oh,"), *words((2.5, "that's no good."))]
        self.assertEqual(mix.by_line(script, heard), ["Mind the step.", "Oh, that's no good."])

    def test_nothing_said_or_nothing_heard(self):
        self.assertEqual(mix.by_line([], words((1, "Hello?"))), [])
        self.assertEqual(mix.by_line(lines((1, 2, "Hello?")), []), [""])


class DiffersTests(unittest.TestCase):
    def test_a_line_heard_whole_among_its_neighbours_words_is_fine(self):
        for tgt, text, heard in (
            ("en", "Hello there.", "And then he left. Hello there! What now?"),
            ("en", "It's ready.", "Yes. It's ready"),
            ("es", "¿Está listo?", "Bueno, está listo. Vamos"),
            ("ja", "そうですね", "はい、そうですね。じゃあ"),
        ):
            with self.subTest(text=text):
                self.assertFalse(mix.differs(tgt, text, heard))

    def test_a_word_that_only_starts_or_ends_like_the_line_s_is_another(self):
        for text, heard in (
            ("Yes, you can.", "Yes, you can't."),
            ("I'm six.", "I'm sixty."),
            ("Three hundred of them.", "Open it."),
            ("Open it.", ""),
        ):
            with self.subTest(text=text):
                self.assertTrue(mix.differs("en", text, heard))


class LoadingTests(unittest.TestCase):
    def test_the_cpu_hears_a_mix_in_int8_like_the_takes(self):
        for on_gpu, compute_type in ((False, "int8"), (True, "default")):
            with (
                self.subTest(on_gpu=on_gpu),
                patch.object(sys, "argv", ["qa.py transcribe", "sample-01"]),
                patch.object(sys, "stdout"),
                patch.object(mix, "langs", return_value=("ja", "en")),
                patch.object(mix, "mix_file", return_value=Path("mix.mp4")),
                patch.object(mix, "load_json", return_value={"lines": []}),
                patch.object(mix, "subprocess"),
                patch.object(mix, "review"),
                patch("dubbing.audio.whisper_safe.whisper_on_gpu", return_value=on_gpu),
                patch("dubbing.audio.whisper_safe.hold_gpu_for_whisper"),
                patch("dubbing.audio.whisper_safe.WhisperModel") as model,
            ):
                mix.main()
                self.assertEqual(model.call_args.kwargs["compute_type"], compute_type)


if __name__ == "__main__":
    unittest.main()
