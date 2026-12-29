# Japanese

What differs when Japanese is the source or the target. Everything in
[directing guide](../directing/README.md) applies; read this beside it, and the other
language's notes ([en.md](en.md)). The code is `scripts/dubbing/languages/ja.py`.

## As the source

The workflow in [directing guide](../directing/README.md) was developed with Japanese →
English dubs. A line keeps its original in `ja`,
`audio.py second` runs ReazonSpeech k2 v2 and SenseVoice and compares them with the
draft as kana, and `media.py subs` reads burned-in Japanese captions. Into English
there are both voices (the actor's and the American), and per-line references
are on ([finding 6](../research/voice-cloning.md#finding-6) and [finding 8](../research/voice-cloning.md#finding-8)).

The per-line reference check compares written numeric values before its normal
character-error check: `三千六百円`, `3,600円` and full-width digits agree, as do
mixed forms such as `3万6千円` and `三万六千円`. Values keep their order, signs and
leading zeroes; a changed amount is rejected even inside an otherwise matching
long sentence. A single kanji numeral counts as a number before a counter
(`三週間` and `3週間`, `二泊三日`, `二名`); compounds such as `一緒`, `一般` and
`千葉` stay intact. Consecutive wins and losses (`三連勝`, `三連敗`) keep their
counts too, as do scores such as `五対四`. `精一杯` stays a word; its `一杯` is not a cup count.
A numeral that ends a given name before a kana honorific (`勇一さん`, `健二くん`) or a
word (`唯一`, `統一`) is text too: read as a number, a line addressing someone by
such a name lost its own reference whenever Whisper wrote the name in kana. A
bare name with no honorific (`健二。`) is still read as a number and falls back;
write it in kana in `ja` if that line needs its own delivery. Ambiguous `十分` stays written as-is rather than assuming it
means ten minutes. When the written words still differ, the check compares
their kana readings (`kana.readings`, pykakasi in its own environment), so a
line written `南条さん` is not rejected because Whisper wrote `なんじょうさん`;
the threshold is unchanged, so different words still fail. VAD and speaker
checks still apply. The numeric policy is part of the Japanese source-check cache key: old
decisions are rechecked, including the speaker comparison a previous text
rejection may have skipped. This can select a different reference on the next
render; it does not change an already delivered movie by itself.

Reazon can return only the last phrase of a long focused range while SenseVoice
recovers the whole stretch. For disputed words, split the range at pauses and
check one short phrase at a time. Confirm the earlier phrases before relying
on that output.

A Japanese ASR segment can merge an English announcement with a later Japanese
reply. If a simple translation needs substantial padding, or small wording
changes alternate between long and short takes, check the source words and
their actual onsets before changing more English. Decode the earlier stretch
in English as well as Japanese. Preserve speech already in English and give
the presenter only their own utterance window; VAD alone cannot separate
those speakers.
Check retained speech in the rendered video's soundtrack. A dub-only stem
contains silence in those original-speech ranges.

A place name's kanji can have several readings, and Whisper writes the sound
with whatever kanji it knows (one town came back as 日和, "hiyori").
Before the name goes into the English, look for the picture's own reading: a
station nameboard or a sign with romaji or kana (the candidates from `media.py signs` list
the OCR text, so search them for the kanji and the Latin letters). In one film
a guessed reading went into twelve parts' scripts before the signs pass found
the station's romaji sign, and those parts rendered again.

Read a leading `いや` in the context of the preceding turn and the following
clause. It can correct an assumption while confirming the underlying question;
a literal English "No" can reverse that meaning. Use a natural clarification
such as "Actually" when the complete exchange supports it, and preserve an
unclear acknowledgment rather than guessing its polarity.

## As the target: English → Japanese

- **The job.** `scripts/dub_anything.py new <video> --source en --target ja` (by
  hand, `scripts/dub.py prep <video> --source en --target ja`). Each part's
  `segments.json` records the pair and every script reads it from there:
  Whisper listens in English (the draft, `audio.py words`, `cast.py voices check`, the
  window check), takes are made and heard in Japanese (`seg_ja_<id>.wav`), and
  the subtitles, track names and styled signs follow. There is one voice, the
  actor's: each actor speaks Japanese with their own accent, as the Japanese
  actors speak English with theirs. The American voice is English only, and
  no engine for native Japanese is wired in.
- **No per-line references by default.** The actor's English original in a
  line's reference carried their accent into the Japanese: on one sketch, a
  strongly accented actor's takes went from 0.96 to 0.53 on Whisper's
  confidence that they were Japanese, and followed her delivery less closely,
  not more ([finding 16](../research/languages.md#finding-16)). So a part dubbed into Japanese renders
  each take from the character's clips alone (`"render": {"line_ref": false}`,
  written on its first render) and the window check doesn't run. That makes the
  character's reference the register of every line: build it from lines in
  their usual register, and [audition](../directing/references.md#audition-the-fallback)
  another if it sounds wrong. A part can
  still opt in (`"line_ref": true`, for a calmer cast whose accent is light);
  compare by ear.
- **Translate concisely.** Japanese needs more morae than English needs
  syllables for the same meaning, so a faithful first draft runs long. In one
  sketch 14 of 32 first drafts came out 10–35% over the actor's time in
  `qa.py fit`, and only a two-word reply short.
  Cut, don't pad: drop the subjects and pronouns the picture makes clear, and
  prefer the short word (声 over メッセージ). `scripts/qa.py fit` estimates
  Japanese takes as well as English ones: on that sketch's 32 lines, a
  median error of +0.02 s, 84% within 0.2 s and 97% within 0.4 s.
- **Give each character a Japanese voice.** Japanese marks who is talking
  through first-person pronouns (俺, 僕, 私, あたし), sentence endings (だ, です,
  じゃん, よ, ね) and politeness, which English mostly leaves to the delivery.
  Pick them per character once and keep them in the job's `NOTES.md`. Narration
  reads like a Japanese documentary's: plain form, questions in 〜なのか.
  Names go in katakana, spelled as on screen when a caption shows them.
- **Spell numbers in kana** (はちじゅう年, さんじゅう年代). The clones misread
  numbers written in kanji: in one sketch 八十年 was heard as 「1年」 and
  七十年代 as 「40年代」, and both came out right once written in kana. Kana
  also gives a number its real length: a kanji numeral weighs 3 in OmniVoice's
  length rule though it is said in two or three morae. Digits are worse still:
  VoiceStudio leaves them as digits in Japanese. QA checks a number written in
  digits or kanji against the one it hears; one in kana, by its reading only.
- **Mind the accent.** The clone speaks Japanese with the actor's English
  accent, and it shows where Japanese leans on length: a small っ, a long vowel.
  一家 (ikka) was heard as イカ ("squid") on two lines, and 家族 says the same
  without the っ. Others were near-misses a listener may or may not catch
  (暖炉 heard as 難路, 邸 as ディ). QA's reading match lets one mora pass, so
  read the per-line transcripts (`scripts/qa.py lines <part> --all`) for lines
  whose sense hangs on one word, and reword or list them for the user.
- **Short lines.** One-word replies stretch towards 2 s as in English. A
  0.8-s window held 「できない。」 (four morae) at natural pace; anything longer
  needs room or stays original with a caption. Short lines are also where a
  clone garbles most: two of one character's short lines failed QA twice
  (幽霊 heard as ゆで, 真っ暗 as マアン) and passed reworded with plainer words
  (おばけ, 暗い).
- **QA** hears takes in Japanese and compares readings in hiragana
  (`scripts/dubbing/languages/kana.py`, pykakasi in its own uv environment), so kanji or kana,
  katakana or hiragana and digits or kanji numerals don't count as
  differences. A take passes at 80% kana-level agreement (English: 85% of
  words). "negation differs" counts ない, なかっ and ません. "English in the
  take" means Whisper heard Latin letters in a take whose text has none:
  usually the per-line reference leaking the actor's English, so try
  `"line_ref": false` on a line that does it on every take.
- **Subtitles.** Players wrap subtitles only at spaces, which Japanese doesn't
  have, so a cue over 22 characters is broken in two at the punctuation
  nearest its middle. Styled subtitles and signs are set in Yu Gothic (Arial
  has no Japanese).
- **Signs.** Japanese laid over a large English name or title can't be read:
  put it `above` or `below` the original at `size` 1.3–1.5. Lower thirds
  (a name and a role) translate as two lines, the name in katakana.
