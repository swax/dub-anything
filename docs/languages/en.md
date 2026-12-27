# English

What differs when English is the source or the target. Everything in
[directing guide](../directing/README.md) applies; read this beside it, and the other
language's notes ([ja.md](ja.md), [es.md](es.md), [fr.md](fr.md), [ko.md](ko.md), [zh.md](zh.md), [yue.md](yue.md)). The code is
`scripts/dubbing/languages/en.py`.

## As the source: English → Japanese, English → Spanish, English → Cantonese

- **The script.** A line keeps its original in `en`:
  `{"start": 4.3, "end": 5.9, "voice": "speaker_1", "en": "Hello.", "text": "こんにちは。"}`,
  and so do captions. The draft tags speech already in the target language
  (`[Japanese]`, `[Spanish]`, `[Cantonese]`): keep it and caption it. `audio.py second` runs
  Parakeet TDT 0.6B v2 and SenseVoice in English and compares them with the
  draft word by word.
- **Casting** is as in [directing](../directing/prep-and-cast.md). English drafts come out with clean
  punctuation and phrase-length lines, but Whisper's word times run early here
  too, and the VAD merges quick exchanges into one span: snap turn changes by
  loudness.
- **One voice.** The dub has the actor's voice only, speaking the target
  language with the actor's English accent. The American voice is English
  only. Whether per-line references carry that accent into the takes depends
  on the target: off into Japanese, on into Spanish and Cantonese (see the
  target's notes for measured benefits and remaining speech errors).

## As the target

[directing guide](../directing/README.md) was written for dubs into English, from
Japanese: the actor's voice and the American one, per-line references,
`"text_us"` for a line the American voice needs worded differently. QA
compares takes word by word: numbers spelled out in any reading ("1979" as
"nineteen seventy nine"), contractions expanded, "Dr." as "doctor", letter
grades and ordinals as said (Whisper writes "a B-minus" as "a B-", which once
flagged a quarter of a scene's lines, all of them right, and "eighth" as
"8th"), a take
passing at 85% of words, and "negation differs" and "number differs" catching
a flipped meaning in a close match. Numbers can stay in digits: VoiceStudio
spells them out, and `dub.py` drops a thousands comma ("150,000"), which would
have kept them digits for the clone to read in its reference's language
(`speakable` in `en.py`; [ko.md](ko.md)). From Spanish, see [es.md](es.md), "As
the source"; from French, [fr.md](fr.md); from Korean, [ko.md](ko.md); from
Chinese, [zh.md](zh.md).

Romanized Japanese names keep their macrons in the subtitles (`Bōda`,
`Tōkyō`); `speakable` sends the engine the plain vowels, which it says
reliably, and QA compares words without accents or macrons, so `Bōda` heard
as "Boda" is no flag.

Connected speech can make a short proper name sound like a pronoun or a common
phrase. When the scene supports it, a title before the name can make the boundary
clear without changing the person being discussed. Check the replacement in the
finished mix; leave recognizable names and spelling differences for the listener.

Read what the recognizer wrote for each recurring name in `qa.py hearings`, even
where QA passed the line: it lets near spellings through. A name with two vowels
in a row can come out as an ordinary English word each time. Respell it by
syllable in the job's [`say.txt`](../reference/script-format.md#names-the-voices-misread)
(`Maeda | Mah-eda`): the voice gets that spelling, subtitles and QA keep the usual
one. Then check that the recognizer writes the name.

Names read by English rules go wrong in two more ways. A first I can turn into
"eye", mostly after "to", in one line and not in the next. A last -e can fall
silent. Spell Itoma `Eetoma` and Karane `Karaneh` for the voice. A name that is also
an English word needs an accent in the rows, which the list can tell apart from
the word: `Miné | Mee-neh` leaves "That one's mine" and "Mine's better" alone. The recognizer often
writes the right name over a wrong vowel, so take one odd hearing as a sign to
compare both spellings in every voice that says the name.

A name said right can still sound like a word nobody would want in the scene. The
ending of a Japanese pet name in -kun, said "koon" after a short open syllable, can
be taken for a slur. Use the character's first name instead, and let the rest of the
line carry the affection.

Four more ways a line goes wrong that rewording fixes, seen with an accented
voice:

- **Initials used as a name** can lose or change their last letter. Write them as
  words joined by a hyphen (`"text": "Over here, Kay-Tee!"`), the initials in
  `subtitle`.
- **Words in capitals** can be spelled out letter by letter. Write `text` in
  ordinary case and keep the capitals of a title or a code in `subtitle`.
- **A short name closing a question** can merge with the words before it. Put
  it first.
- **One-word commands** can turn into another word that fits the scene as well,
  such as "start" into "stop". Add a word or two around them, or ask a
  question instead.

`cast.py audition <part> --phrases` speaks a dozen wordings in about a minute.
Try them in every voice that will say them, because a wording one voice manages can fail
in another.

For the Japanese drink, write `saké` in the directed English. The spoken-text
normalizer sends `sah-kay` to the engine while the subtitles keep `saké`; timing
prediction uses that same spoken form. Plain `sake` stays unchanged for phrases
such as "for your sake." Check the actual two-syllable pronunciation in the mix;
ASR spelling agreement alone cannot distinguish it from the one-syllable English
word. QA accepts the accented spelling and the phonetic form as the same word,
but still checks the surrounding meaning and quantities.
