"""Japanese number spelling must not reject a clean reference or bypass its speaker check."""

import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

import numpy as np
import soundfile as sf

sys.path.insert(1, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from dubbing import audio as audio_package
from dubbing import casting as casting_package
from dubbing import core
from dubbing.casting import references
from dubbing.languages import ja


class JapaneseTakeNumbersTests(unittest.TestCase):
    """ja.compare: a take's transcript against its line, by the readings pykakasi gives them."""

    def compare(self, want, got, *readings):
        with patch.object(ja.kana, "readings", return_value=list(readings)):
            return [n for n in ja.compare(want, got)[0] if n.startswith("number")]

    def test_a_number_written_another_way_is_not_another_number(self):
        for want, got, *readings in (
            ("二人で行く。", "ふたりで来る。", "ふたりでいく。", "ふたりでくる。"),
            ("千葉で会おう。", "ちばで会った。", "ちばであおう。", "ちばであった。"),
            ("十分だよ。", "じゅうぶんだ。", "じゅうぶんだよ。", "じゅうぶんだ。"),
            ("三万六千円です。", "36,000円だ。", "さんまんろくせんえんです。", "さんまんろくせんえんだ。"),
            ("一度だけ。", "いちどだけ。", "いちどだけ。", "いちどだけ。"),
        ):
            with self.subTest(want=want, got=got):
                self.assertEqual(self.compare(want, got, *readings), [])

    def test_another_number_is_noted(self):
        for want, got, *readings in (
            ("二人で行く。", "三人で行く。", "ふたりでいく。", "さんにんでいく。"),
            ("三週間だ。", "2週間だ。", "さんしゅうかんだ。", "にしゅうかんだ。"),
        ):
            with self.subTest(want=want, got=got):
                self.assertEqual(len(self.compare(want, got, *readings)), 1)


class JapaneseSourceNumbersTests(unittest.TestCase):
    def test_equivalent_spellings_have_the_same_text_and_ordered_values(self):
        for want, heard in (
            ("三千六百円です。", "3,600円です。"),
            ("三万六千円です。", "３万６千円です。"),
            ("二〇三一年に三人です。", "２０３１年に３人です。"),
            ("一人で一万円です。", "1人で1万円です。"),
            ("〇三号です。", "03号です。"),
            ("零点五秒です。", "0.5秒です。"),
            ("三点五万円です。", "35,000円です。"),
            ("マイナス三点五度です。", "-3.5度です。"),
            ("本当に三週間だぞ。", "本当に3週間だぞ。"),
            ("一週間で二名様、二泊三日です。", "1週間で2名様、2泊3日です。"),
            ("三点差で四十代の三着です。", "3点差で40代の3着です。"),
            ("三連勝のあと二連敗です。", "3連勝のあと2連敗です。"),
            ("五対四、次は二対零です。", "5対4、次は2対0です。"),
        ):
            with self.subTest(want=want, heard=heard):
                self.assertEqual(ja.normalize_source(want), ja.normalize_source(heard))

    def test_names_and_non_numeric_compounds_stay_written_as_they_are(self):
        text = "一緒に三田さんと千葉で十分な時間をとって精一杯一般の話をする。"
        self.assertEqual(ja.normalize_source(text), (text, []))

    def test_a_numeral_that_ends_a_name_or_a_word_is_not_a_number(self):
        for text in (
            "勇一さん、お知り合いでしょ。",
            "健二くんが来た。",
            "純一ちゃん",
            "唯一の方法だ。",
            "国を統一する。",
        ):
            with self.subTest(text=text):
                self.assertEqual(ja.normalize_source(text), (text, []))

    def test_a_numeral_after_a_number_prefix_or_before_a_counter_is_still_a_number(self):
        for text, values in (
            ("第三の男だ。", ["3"]),
            ("約五キロ先です。", ["5"]),
            ("週三回通う。", ["3"]),
            ("合計三です。", ["3"]),
            ("残り二です。", ["2"]),
            ("五対四、次は二対零です。", ["5", "4", "2", "0"]),
            ("勇一さんは二人で三連勝した。", ["2", "3"]),
        ):
            with self.subTest(text=text):
                self.assertEqual(ja.normalize_source(text)[1], values)

    def test_one_or_two_people_in_kana_are_the_same_counts(self):
        for want, heard in (("一人で行く。", "ひとりで行く。"), ("お二人とも有名人です。", "おふたりとも有名人です。")):
            with self.subTest(want=want):
                self.assertEqual(ja.normalize_source(want), ja.normalize_source(heard))
        self.assertNotEqual(ja.normalize_source("二人で行く。"), ja.normalize_source("ひとりで行く。"))
        self.assertEqual(ja.normalize_source("ひとりごとを言う。"), ("ひとりごとを言う。", []))  # 独り言

    def test_a_real_cup_count_is_preserved_beside_a_non_numeric_compound(self):
        self.assertEqual(ja.normalize_source("精一杯働いて一杯飲む。"), ("精一杯働いて1杯飲む。", ["1"]))

    def test_leading_zeroes_and_changed_signs_remain_distinct(self):
        self.assertNotEqual(ja.normalize_source("03号"), ja.normalize_source("3号"))
        self.assertNotEqual(ja.normalize_source("-3度"), ja.normalize_source("3度"))

    def test_malformed_groups_and_numerals_are_not_guessed(self):
        self.assertNotEqual(ja.normalize_source("1,23円"), ja.normalize_source("123円"))
        self.assertNotEqual(ja.normalize_source("三百二百円"), ja.normalize_source("500円"))
        self.assertNotEqual(ja.normalize_source("零十円"), ja.normalize_source("10円"))

    def test_long_decimal_values_are_compared_without_rounding(self):
        self.assertNotEqual(
            ja.normalize_source("123456789012345678901234567890.1円"),
            ja.normalize_source("123456789012345678901234567890.2円"),
        )


class SourceWindowNumberTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.work = self.root / "sample"
        (self.work / "refs").mkdir(parents=True)
        (self.root / "voices").mkdir()
        job = self.root / "jobs" / "sample"
        job.mkdir(parents=True)
        self.sr = 16000
        self.audio = np.full(2 * self.sr, 0.1, dtype="float32")
        self.audio[self.sr :] = 0.4
        self.source = job / "vocals.wav"
        self.write_source()
        voices = {}
        for key, level in (("speaker_a", 0.1), ("speaker_b", 0.4)):
            voices[key] = {"from": "sample", "clips": [[0, 0.5]], "ref_text": "Reference."}
            sf.write(self.root / "voices" / f"{key}.wav", np.full(self.sr // 2, level), self.sr)
        (self.root / "voices.json").write_text(json.dumps(voices), encoding="utf-8")
        self.lines = [
            {"start": 0.1, "end": 0.9, "voice": "speaker_a", "ja": "三千六百円です。"},
            {"start": 1.1, "end": 1.9, "voice": "speaker_b", "ja": "次です。"},
        ]
        self.heard = "3,600円です。"
        self.model = Mock(return_value=object())
        self.transcribe = Mock(
            side_effect=lambda *args, **kwargs: (
                [{"said": self.heard}] if self.transcribe.call_count % 2 else [{"said": "次です。"}]
            )
        )
        self.embed = Mock(
            side_effect=lambda audio: np.array([1.0, 0.0]) if audio.mean() < 0.25 else np.array([0.0, 1.0])
        )
        self.draft = types.SimpleNamespace(
            SR=self.sr,
            decode_audio=lambda path, sampling_rate: sf.read(path, dtype="float32")[0],
            VadOptions=lambda **kwargs: kwargs,
            get_speech_timestamps=lambda *args: [],
            whisper_on_gpu=lambda: False,
            WhisperModel=self.model,
            transcribe=self.transcribe,
            embedder=lambda: self.embed,
            cast_centroids=lambda *args, **kwargs: {},
        )
        self.enterContext(patch.object(core, "WORK", self.root))
        self.enterContext(patch.object(core, "JOBS", self.root / "jobs"))
        self.enterContext(patch.object(core, "langs", return_value=("ja", "en")))
        # Readings come from pykakasi in its own environment: as written here, unless a test says otherwise.
        self.enterContext(patch.object(ja, "source_reading", side_effect=lambda text: text))
        self.enterContext(patch.object(casting_package, "embeddings", self.draft, create=True))
        self.enterContext(patch.object(audio_package, "whisper_safe", self.draft, create=True))
        self.enterContext(patch.object(audio_package, "draft", self.draft, create=True))
        self.enterContext(
            patch.object(
                audio_package, "edges", types.SimpleNamespace(frames_db=lambda audio: np.zeros(20)), create=True
            )
        )

    def write_source(self):
        sf.write(self.source, self.audio, self.sr)

    def check(self):
        return references.unclean_windows(self.work, "sample", self.lines)

    def legacy_cache(self, first):
        with patch.object(ja, "SOURCE_CHECK_VERSION", "", create=True):
            keys = references.source_check_keys(self.work, self.lines)
        core.save_json(self.work / "refs" / "clean.json", {keys[0]: first, keys[1]: None})
        return keys

    def test_a_check_of_several_parts_loads_its_models_and_voices_once(self):
        with references.keep_models():
            self.check()
            self.lines[0]["end"] = 0.8  # a window not heard yet, as in the next part
            self.embed.reset_mock()
            self.check()
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(self.embed.call_count, 1)  # the moved line, no voice again
        self.lines[0]["end"] = 0.7
        self.check()
        self.assertEqual(self.model.call_count, 2)  # a render keeps nothing

    def test_digits_and_kanji_pass_the_actual_reference_check_in_both_directions(self):
        self.assertEqual(self.check()[0], (None, None))
        self.lines[0]["ja"], self.heard = self.heard, self.lines[0]["ja"]
        self.transcribe.reset_mock()
        self.assertEqual(self.check()[0], (None, None))

    def test_changed_value_is_rejected_even_in_a_long_otherwise_matching_sentence(self):
        prefix = "こちらの説明にある品物の価格をもう一度確認してお伝えします。"
        self.lines[0]["ja"] = prefix + "三千六百円です。"
        self.heard = prefix + "3,700円です。"
        self.assertIn("number differs", self.check()[0][0])

    def test_non_numeric_compounds_do_not_add_a_quantity_to_the_source_check(self):
        self.lines[0]["ja"] = "精いっぱい準備して三連勝です。"
        self.heard = "精一杯準備して3連勝です。"
        self.assertEqual(self.check()[0], (None, None))

    def test_swapped_values_are_rejected_in_their_original_order(self):
        prefix = "図に書いてある大きさをもう一度確認してお伝えします。"
        self.lines[0]["ja"] = prefix + "横三、縦五です。"
        self.heard = prefix + "横5、縦3です。"
        self.assertIn("number differs", self.check()[0][0])

    def test_a_changed_score_is_rejected_in_either_position(self):
        self.lines[0]["ja"] = "こちらの試合は五対四で終了しました。"
        for score in ("6対4", "5対3", "4対5"):
            with self.subTest(score=score):
                self.heard = f"こちらの試合は{score}で終了しました。"
                self.assertIn("number differs", self.check()[0][0])

    def test_wrong_speaker_still_rejects_an_equivalent_number(self):
        self.audio[: self.sr] = 0.4
        self.write_source()
        self.assertEqual(self.check()[0], ("voice nearer speaker_b", None))

    def test_without_the_embedding_model_no_window_passes(self):
        self.draft.embedder = lambda: None
        with self.assertRaisesRegex(SystemExit, "no WeSpeaker model"):
            self.check()
        self.assertFalse((self.work / "refs" / "clean.json").exists())

    def test_a_line_whose_speaker_is_sure_skips_only_the_speaker_comparison(self):
        self.audio[: self.sr] = 0.4
        self.write_source()
        self.assertEqual(self.check()[0], ("voice nearer speaker_b", None))
        self.lines[0]["line_ref"] = "sure"  # decided after the check: the cached rejection must not stand
        self.assertEqual(self.check()[0], (None, None))
        self.lines[0]["ja"] = "価格は三千七百円です。"
        self.transcribe.reset_mock()
        self.assertIn("number differs", self.check()[0][0])

    def test_legacy_rejection_is_rechecked_including_the_previously_skipped_speaker(self):
        keys = self.legacy_cache("heard as digits (60% off)")
        self.audio[: self.sr] = 0.4
        self.write_source()
        self.assertEqual(self.check()[0], ("voice nearer speaker_b", None))
        self.assertEqual(self.transcribe.call_count, 2)
        self.assertEqual(core.load_json(self.work / "refs" / "clean.json")[keys[0]], "heard as digits (60% off)")

    def test_legacy_acceptance_does_not_bypass_the_new_numeric_guard(self):
        self.legacy_cache(None)
        self.heard = "3,700円です。"
        self.assertIn("number differs", self.check()[0][0])

    def test_current_decision_is_reused_without_loading_models(self):
        first = self.check()
        self.model.side_effect = AssertionError("A current cache hit must not load Whisper")
        self.assertEqual(self.check(), first)

    def test_unrelated_words_still_have_to_match(self):
        self.heard = "三千六百円で電車は別の駅から出発しました。"
        self.assertIn("heard as", self.check()[0][0])

    def test_a_window_whisper_mishears_is_clean_when_a_second_recognizer_heard_the_line(self):
        def check(heard, start=0.1, end=0.9, whisper="三千六百円で電車は別の駅から出発しました。"):
            self.heard = whisper
            (self.work / "refs" / "clean.json").unlink(missing_ok=True)  # decisions are kept
            self.transcribe.reset_mock()
            core.save_json(self.work / "second.json", {"lines": [{"start": start, "end": end, "heard": heard}]})
            return self.check()[0]

        right = {"reazon": ["", 1.0], "sensevoice": ["3,600円です", 0.2]}
        self.assertEqual(check(right), (None, None))
        self.assertIn("heard as", check({"reazon": ["電車が出ます", 0.9]})[0])
        self.assertIn("heard as", check({"reazon": ["3,700円です", 0.4]})[0])  # another number
        self.assertIn("heard as", check(right, start=0.8, end=1.9)[0])  # mostly the next line's words
        self.assertIn("number differs", check(right, whisper="3,700円です。")[0])
        self.audio[: self.sr] = 0.4
        self.write_source()
        self.assertEqual(check(right), ("voice nearer speaker_b", None))

    def test_a_window_judged_before_the_second_recognizers_ran_is_judged_again_once_they_have(self):
        self.heard = "三千六百円で電車は別の駅から出発しました。"
        self.assertIn("heard as", self.check()[0][0])
        self.assertIn("heard as", self.check()[0][0])
        self.assertEqual(self.model.call_count, 1)  # until then the decision is reused
        second = {"lines": [{"start": 0.1, "end": 0.9, "heard": {"sensevoice": ["3,600円です", 0.2]}}]}
        core.save_json(self.work / "second.json", second)
        self.transcribe.reset_mock()
        self.assertEqual(self.check()[0], (None, None))
        self.assertEqual(self.transcribe.call_count, 1)  # that window alone

    def test_a_decision_from_before_the_second_recognizers_counted_stays(self):
        self.check()
        keys = references.source_check_keys(self.work, self.lines)
        core.save_json(self.work / "refs" / "clean.json", {keys[0]: "heard as 'x' (60% off)", keys[1]: None})
        core.save_json(self.work / "second.json", {"lines": []})
        self.assertEqual(self.check()[0], ("heard as 'x' (60% off)", None))

    def test_words_split_over_two_draft_lines_are_joined(self):
        second = [
            {"start": 0.1, "end": 0.4, "heard": {"reazon": ["one", 0], "sensevoice": ["uno", 0]}},
            {"start": 0.5, "end": 0.9, "heard": {"reazon": ["two", 0]}},
            {"start": 0.8, "end": 1.9, "heard": {"reazon": ["three", 0]}},
            {"start": 0.3, "end": 0.3, "heard": {"reazon": ["four", 0]}},
        ]
        self.assertEqual(references.second_hearings(second, self.lines[0]), ["one two", "uno"])
        self.assertEqual(references.second_hearings([], self.lines[0]), [])

    def test_kanji_heard_as_kana_reads_the_same_and_keeps_its_reference(self):
        self.lines[0]["ja"], self.heard = "南条弘です。", "なんじょうひろしです。"
        self.assertIn("heard as", self.check()[0][0])  # spelled differently, and no reading to compare
        readings = {"南条弘です。": "なんじょうひろしです。", "なんじょうひろしです。": "なんじょうひろしです。"}
        (self.work / "refs" / "clean.json").unlink()  # the same inputs would reuse that decision
        self.transcribe.reset_mock()
        with patch.object(ja, "source_reading", side_effect=readings.get):
            self.assertEqual(self.check()[0], (None, None))

    def test_reading_is_not_asked_for_when_the_spelling_already_matches(self):
        with patch.object(ja, "source_reading", side_effect=AssertionError("no reading needed")):
            self.assertEqual(self.check()[0], (None, None))

    def test_numeric_equivalence_does_not_override_a_clipped_source_window(self):
        self.draft.get_speech_timestamps = lambda *args: [{"start": 0, "end": self.sr}]
        self.assertEqual(self.check()[0], ("speech runs on past the window's end", None))

    def test_policy_version_changes_japanese_keys_but_not_other_languages(self):
        japanese = references.source_check_keys(self.work, self.lines)
        with patch.object(core, "langs", return_value=("es", "en")):
            spanish = references.source_check_keys(self.work, self.lines)
        with patch.object(ja, "SOURCE_CHECK_VERSION", "ja-numbers-next"):
            self.assertNotEqual(references.source_check_keys(self.work, self.lines), japanese)
            with patch.object(core, "langs", return_value=("es", "en")):
                self.assertEqual(references.source_check_keys(self.work, self.lines), spanish)


if __name__ == "__main__":
    unittest.main()
