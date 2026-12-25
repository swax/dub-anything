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
  writes either kind ("d'avoir", "d’avoir"). A lone "Merci." is only flagged
  in a recovered phrase: real thanks are common.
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
