# French

What differs when French is the source. Everything in
[directing guide](../directing/README.md) applies; read this beside it, and the other
language's notes ([en.md](en.md)). The code is `scripts/dubbing/languages/fr.py`.

## As the source: French → English

- **The job.** `scripts/dub_anything.py new <video> --source fr` (the target is
  English; by hand, `scripts/dub.py prep <video> --source fr`). Each part's
  `segments.json` records the pair: Whisper listens in French, a line keeps
  its original in `fr` (captions too), and the delivered file carries the
  French transcript (`.fr.srt`).
- **Whisper's stock phrases.** Over music and silence Whisper writes subtitle
  credits ("Sous-titres réalisés para la communauté d'Amara.org",
  "Sous-titrage Société Radio-Canada") and "Merci d'avoir regardé cette
  vidéo !", as it writes "ご視聴ありがとうございました" in Japanese.
  `HALLUCINATIONS` leaves out the words around an apostrophe, since Whisper
  writes either kind ("d'avoir", "d’avoir"). A lone "Merci." or "Au revoir." is
  only flagged in a recovered phrase: real ones are common. Whisper writes both,
  and "C'est parti !", on quiet stretches and effects in the first pass too, with no
  flag. When such a phrase stands alone and no voice scores above 0.2 for it,
  check the picture and the loudness before giving it a line.
- **Per-line references** are on, as from Spanish: the French originals
  carried the actors' delivery into the takes and no heavier accent
  ([finding 29](../research/languages.md#finding-29)). Without them the takes
  hardly followed the actors.
- **Shouts, sobs and one-word replies** are where lines lose their own
  reference. Whisper tags a short or shouted French phrase as another
  language or writes other words, and the window's word check then sends the line to
  the character's fallback, calm in the middle of a chase. Join a speaker's
  neighbouring short lines into one window where nobody else speaks between them.
  Give the rest a `fallback_voice` cut from a complete phrase the same actor
  shouts, sobs or murmurs nearby (`cast.py voices add <key> ... --fallback-of
  <voice>`; [references](../directing/references.md#choose-a-conversational-fallback)).
  A one-word line that does keep its own reference can say the French word
  before the English one: give it `"line_ref": false`.
- **"Tu" and "vous"** settle who is being addressed, and how well the speakers
  know each other, when the picture doesn't. English drops the difference, so
  carry it in the wording where it matters ("sir", a first name).
- **Second opinions.** `audio.py second` runs NVIDIA's Parakeet TDT 0.6B v3 and
  Canary 180M Flash in French, as for Spanish. Transcripts are compared word
  by word, accents and ligatures aside ("cœur", "coeur"), and split at the
  apostrophe: an elided article or pronoun ("l'homme", "j'ai") is a word of
  its own, so missing it counts one word and not the noun with it.
- **Captions and signs.** `media.py subs` and `media.py signs` read French with
  PP-OCRv5's Latin recogniser, which knows the accents. Capitals on a title
  card or a sign often have none in the picture either ("MUSEE FERME"): write
  them in `fr` as French spells them.
- **Subtitles.** French puts a space before "?", "!", ":" and ";" and inside
  « ». The transcript track makes those spaces unbreakable, so that no line of
  a subtitle starts with the mark alone.

## As the target

Not built: nothing dubs into French yet (`PAIRS`). `fr.py` has what a dub into
it would need to start from, untested on takes: QA word by word with accents
aside (`compare`, with numbers spelled out in French and "ne" left out of the
negations, since speech drops it), Arial for styled subtitles, and track names in
French.
