# Languages

The directing notes for each language, on what differs with it as the source
and as the target, are beside this file: [ja.md](ja.md), [en.md](en.md),
[es.md](es.md), [fr.md](fr.md), [ko.md](ko.md), [zh.md](zh.md), [yue.md](yue.md). Read the job's two alongside the
[directing guide](../directing/README.md).

## Supported dubs

The [language registry](../../scripts/dubbing/languages/__init__.py) records
the tested pairs in `PAIRS`. The last column says whether each line normally
uses the original performance as a voice reference.

| Source | Target | Direction | `line_ref` |
|---|---|---|---|
| `ja` | `en` | Japanese → English | yes |
| `es` | `en` | Spanish → English | yes |
| `ko` | `en` | Korean → English | yes |
| `zh` | `en` | Chinese (Mandarin) → English | yes |
| `en` | `ja` | English → Japanese | no |
| `en` | `es` | English → Spanish | yes |
| `en` | `yue` | English → Cantonese | yes |
| `fr` | `en` | French → English | yes |

For [subtitles only](../directing/subtitles.md), choose any two languages with modules.

What they know about a language is in one module, `scripts/dubbing/languages/<code>.py`,
named for its ISO 639-1 code, or its ISO 639-3 code when it has no two-letter
one (`yue`). A file with a longer name there is a helper, not a language. What
was measured for a pair is its entry in
`PAIRS`. The scripts look a language up by its code (`LANGUAGES["es"]`) and
never branch on it, so a new language is a new module and a new pair is a new
entry, with no change anywhere else unless a tool itself can't handle the
language (see "Adding a language").

## A language's module

Each module defines the names below (`REQUIRED`; the package won't load a
module that lacks one). A module imports only the standard library at its top,
because `audio.py second` and `media.py signs` load it in their own environments. Anything
more is imported inside the function that needs it (num2words in `es.py`,
pykakasi through `kana.py`).

| Name | What it is | Used by |
|---|---|---|
| `NAME`, `ISO3`, `NATIVE` | The language's English name (in messages), its ISO 639-2 code (track tags) and its name in itself (subtitle track titles) | everything, `media.py assemble`, `media.py deliver` |
| `HALLUCINATIONS` | Whisper's stock phrases on hums, music and silence when it's told to hear this language, in lowercase | `audio.py draft` |
| `THANKS` | Whole phrases Whisper writes on a breath, a laugh or crowd noise ("thanks"). Real thanks are common, so only a recovered phrase that says nothing else is suspect. May be empty | `audio.py draft` |
| `SECOND_OPINIONS` | Two sherpa-onnx recognisers, `{family: Hugging Face repo}`, the family one that `audio.py second` builds (`parakeet`, `canary`, `sensevoice`, `reazon`, `zipformer`, `zipformer_ctc`). `{}` for none | `audio.py second` |
| `units(text)` | What two transcripts are compared by: a list of words, or a string of characters (the edit distance runs over its items) | `audio.py second` |
| `OCR` | The recogniser that reads captions and signs in the language: RapidOCR's `(OCRVersion, LangRec, ModelType)`, `("PPOCRV6", "CH", "SMALL")` for Chinese, Japanese, English and Spanish, `("PPOCRV5", "LATIN", "MOBILE")` for French, `("PPOCRV5", "KOREAN", "MOBILE")` for Korean | `media.py subs`, `media.py signs` |
| `VOICES` | The render voices a dub into the language can have: `("actor",)`, plus `"american"` for English | `dub_anything.py new`, `dub.py` |
| `JOIN` | What joins Whisper's segments of a take: `" "`, or `""` for a language written without spaces | `qa.py lines` |
| `compare(want, got)` | Only for a language something is dubbed into (`PAIRS`): QA's check of a take's transcript against its line: `(notes, similarity)`, one note per problem (`match 0.71`, `negation differs`, `number differs: ...`, `rude word: 'x'` for one the take says and its line doesn't), none when it passes | `qa.py lines` |
| `TITLES` | Track names in the language: `dub` and `subs` per voice, `signs`, `subtitles` (a subtitle job's translation), `transcript` and `original` | `media.py assemble`, `media.py deliver` |
| `FONT` | A subtitle font that has the language's letters | `ass.py` |
| `subtitle(text)` | A subtitle cue's text, broken in two when it runs past a line: at the space nearest the middle, or by hand where there are no spaces | `media.py assemble`, `media.py signs`, `reading.py` |
| `READING_CPS` | Characters a second a subtitle in the language can be read at in comfort (17 for English, 7 for Japanese). Optional (17); `reading.py` times cues and flags fast ones by it | `reading.py` |
| `CHARACTER_WEIGHT` | What a character of dialogue in the language weighs in OmniVoice's length rule, spaces and punctuation counted (0.83 for English). Optional: a draft in rows says how much of the translation fits each line only with it | `dub.py write --draft` |

Beside them, `latin.py` holds what the languages written in Latin letters with
spaces share: the word units in `audio.py second`, subtitles broken in two at a space, and
`compare_words`, QA's word-by-word check. A module gives `compare_words` its own
normalizer (numbers spelled out in its words in each reading that matters,
abbreviations, contractions), its negations and its number words. `kana.py`
reads Japanese as hiragana for `ja.py`. Korean has spaces, but recognisers place
them differently, so `ko.py` compares transcripts by syllables, as `ja.py` does by kana.
Chinese's `zh.py` compares characters with punctuation, spacing and width aside;
it preserves simplified/traditional variants and homophones for review.
`hanzi.py` has what `ja.py`, `yue.py` and `zh.py` share, written without spaces: a
subtitle broken in two at its punctuation and `compare_characters`, QA's check by
character, besides `yue.py`'s numbers in digits or characters (三點五 as 3.5).

A language that is only a source (`fr.py`, `ko.py`, `zh.py`) defines every name but
`compare`; the package won't load a pair whose target lacks it.

An optional `normalize_source(text)` returns `(text, ordered_number_values)` for
the source-reference check. It must preserve nonnumeric wording; the check
rejects different number lists before comparing the normalized text. Japanese
uses this for written digit/kanji equivalence without a reading model. Languages
without the hook retain the existing character check. A language that changes
this eligibility policy must also change its `SOURCE_CHECK_VERSION`: source
checks are keyed by it, so old decisions never skip newly required checks.

A language a clip only speaks in passing (kept in the original and captioned)
needs no module: its English name and ISO 639-2 code go in `OTHERS`.

## A pair's entry

`PAIRS[(source, target)]` records what was measured for the pair
([research notes](../research/README.md)):

The [pair table](#supported-dubs) shows the default for `line_ref`.
The script can override it. [Per-line references](../directing/references.md)
help where the original performance carries over without an unwanted accent.
The `ref_prefix` setting controls whether the speaker's clips precede the
original. See [findings 16–21 and 29](../research/languages.md) for the comparisons.

A pair goes into `PAIRS` once a video has been dubbed in it end to end and
checked. `dub.py prep`, `dub_anything.py new` and `media.py deliver` refuse any pair that
isn't there.

## Adding a language

1. **The module.** Copy the closest one (`es.py` for a language written in Latin
   letters, `ja.py` for one without spaces, `ko.py` for one whose spacing
   recognisers don't agree on) and fill it in:
   - `HALLUCINATIONS`: run `audio.py draft` over stretches of music and of silence and
     note what Whisper writes there.
   - `SECOND_OPINIONS`: two sherpa-onnx recognisers that know the language. A
     family `audio.py second` doesn't build yet needs its own branch in
     `recogniser()`. With `{}`, `audio.py second` skips the language. Run both over a
     drafted part and read what they write: Korean's Zipformer writes no spaces
     at all, which `units` has to allow for.
   - `OCR`: the RapidOCR recogniser that reads the language's script
     (`rapidocr.OCRVersion`, `LangRec` and `ModelType`; PP-OCRv6's small one
     reads Chinese, kana and Latin letters, and PP-OCRv5 has Korean, Latin,
     Cyrillic, Greek, Thai and others).
   - `compare`, for a language to dub into: normalize both sides so spelling doesn't count. Write numbers
     the way Whisper may hear them, in every reading that matters (English
     reads 1979 in three ways). List the negations and number words, so a
     flipped meaning is still caught in a close match. Then run `qa.py lines` on a
     few rendered takes and read every flag.
   - `TITLES` in the language itself, and a `FONT` that has its letters.
     `media.py deliver` recognises its own tracks in a delivered file by these names,
     so if a name ever changes, add the old one to `LEGACY` there.
2. **The pair.** Dub a short video end to end, twice from the same script: once
   with per-line references, once without. Measure both as findings 16 to 19
   did (`eval/score.py`, `eval/timing.py`): Whisper's confidence that the takes are in the target language, how
   closely they follow the actors' delivery, voice likeness, and timing.
   Record a [research finding](../research/languages.md), link it from the
   [index](../research/README.md) and update `PAIRS` and the [table](#supported-dubs). Check that
   OmniVoice's length rule holds for the pair too (`qa.py fit` against the rendered
   takes).
3. **What the tools can't do yet.** The OCR for burned-in captions and signs
   (`media.py subs`, `media.py signs`) reads the scripts PaddleOCR has a recogniser for,
   Latin letters not always with their accents. The American voice is English
   only. Note anything else that falls short.
4. **The directing notes.** Start `<code>.md` here, with what differs when
   the language is the source and when it's the target, as the notes for the
   languages so far do, and link it from the list at the top.
