"""What a draft keeps for the director."""

import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.audio import draft


class RecoveryTests(unittest.TestCase):
    def test_repeated_onset_does_not_truncate_the_sentence(self):
        sentence = draft.phrase([(1, 1.3, "Hey,"), (1.3, 2, " wait!")])
        repeat = dict(draft.phrase([(1.02, 1.28, "Hey")]), start=1.4, end=2, recovered=True)
        self.assertEqual(draft.settle([repeat, sentence]), [sentence])
        self.assertEqual(sentence["end"], 2)

    def test_recovered_suffix_does_not_steal_the_next_turn(self):
        phrase = dict(draft.phrase([(1, 1.4, "待っ"), (1.4, 1.6, "て！")]), recovered=True)
        repeat = dict(draft.phrase([(1.41, 1.59, "て")]), start=2, recovered=True)
        reply = draft.phrase([(2, 3, "はい")])
        self.assertEqual(draft.settle([phrase, repeat, reply]), [phrase, reply])

    def test_keep_real_repetition_and_alternative_hearings(self):
        first = draft.phrase([(1, 1.5, "Go")])
        second = dict(draft.phrase([(1.45, 2, "Go!")]), recovered=True)
        third = dict(draft.phrase([(1.5, 2, "No!")]), recovered=True)
        self.assertEqual(draft.without_repeated_words([first, second, third]), [first, second, third])


class SavedDraftTests(unittest.TestCase):
    def suggest(self, phrases):
        with tempfile.TemporaryDirectory() as folder:
            work = pathlib.Path(folder)
            with patch.object(draft, "langs", return_value=("ja", "en")), contextlib.redirect_stdout(io.StringIO()):
                (work / "segments.json").write_text('{"subtitles_only": true}', encoding="utf-8")
                draft.suggest("clip-01", work, np.zeros(draft.SR), phrases, [], None, None)
            return json.loads((work / "draft.json").read_text(encoding="utf-8"))["lines"]

    def test_word_times_are_saved_with_their_phrase(self):
        phrase = {
            "start": 1.0,
            "end": 2.0,
            "said": "こんにちは",
            "words": [(0.704, 1.2, "こん"), (1.2, 1.796, "にちは")],
        }
        [line] = self.suggest([phrase])
        self.assertEqual(line["words"], [[0.7, 1.2, "こん"], [1.2, 1.8, "にちは"]])
        self.assertEqual((line["ja"], line["text"]), ("こんにちは", ""))

    def test_a_phrase_from_an_older_draft_has_no_words(self):
        [line] = self.suggest([{"start": 1.0, "end": 2.0, "said": "こんにちは"}])
        self.assertNotIn("words", line)


if __name__ == "__main__":
    unittest.main()
