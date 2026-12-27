# Translate and time

Part of [directing a dub](README.md): read its file formats and workflow overview first.

## 3. Translate and time

### Meaning and windows

- **Translate for meaning, in the character's voice**, not word for word. Keep
  running jokes and motifs consistent across a show, and record the choices in
  the job's `NOTES.md`.
- **Windows must cover all of the original speech.** Anything outside a window
  plays in the original language. Leave pure hums, laughs and eating noises
  (うーん, んー) uncovered: they're language-neutral and the actor's own.
  A drawn-out scream of "No!" or of a name stays original too, with a caption:
  OmniVoice gives one word about a second, so a take can't hold it.
  Sung lines stay original too, captioned if the words matter: an announcement
  over a PA can turn into a sung jingle halfway through, and a clone would
  speak it. Slow lines whose pitch holds steady notes give it away.
- **Snap windows to real speech, not Whisper's timestamps.** Whisper's word times
  run about 0.4 s early. Find true onsets with Silero VAD on `vocals.wav`
  (`faster_whisper.vad.get_speech_timestamps`, `min_silence_duration_ms≈120`) or
  with `audio.py contour`. `audio.py onsets` gives a quicker energy-based check, but it hits
  its ±0.6 s search limit on noise; with times (`audio.py onsets <part> 71.5:74`) it lists
  every stretch where the voice sounds between them. A take begins with its window, so one
  that opens in the silence before a phrase puts the English ahead of the lips.
  `qa.py check` marks those that open 250 ms or more early (`EARLY?`). Keep a soft
  first consonant inside the window. A voice off screen can start early if the
  line needs the time. The VAD misses shouted and drawn-out lines
  (an excited "Found one!", a sing-song "so yummy"), even when they're the
  loudest thing in the vocals: `audio.py draft` then drops the line or its end, and `qa.py fit` shows no actor
  end for it. The loudness of `vocals.wav` in 50 ms steps shows where such a
  line really starts and ends: `scripts/audio.py energy <part> <t0> <t1>` charts it
  (`--step 0.1` for a longer stretch). A drawn-out shout can run straight into
  the next speaker's wail with only a 50–100 ms dip between them, and speaker
  scores are no help on shouting (everyone scores low): put the boundary on the
  dip and give the handoff a `listen` note. Some voices it misses altogether: in one anime,
  two soft, high female voices showed no speech spans at all through ordinary
  lines held at the level of everyone else's speech. Draft windows for such a
  character are Whisper's (early), `cast.py voices spans` reports their clips as
  clean however they are bounded, and their reference clips have to be cut by
  loudness too. Dialogue heard from a distance, 15-20 dB below the scene's
  other voices, is better kept original with captions.

### Pauses and handoffs

- **Split long lines at the actor's pauses** so the English lands where the lips
  move. Write each piece so it stands on its own. A take whose text starts
  mid-sentence ("goes well with the rice") can come out with a subject added
  ("It goes well...").
- **Compare changes to delivery by ear.** For adjacent clauses from one speaker,
  a grouped take is worth comparing with separate takes when no other voice
  intrudes. Preserve deliberate calls and long pauses as distinct beats unless
  listening supports joining them. Grouping changes reference use and fill speed
  as well as phrasing; record those settings with the comparison. A brief source
  clip passing its reference check does not establish that it sounds better than
  the character's reference. One fresh take per condition establishes a preference
  for those takes, without isolating which setting caused it.
- **End each window in a pause, with nobody else inside it.** A line whose
  window is clean gets the actor's own delivery (see [Render](render.md)). One where the
  next speaker starts before the window ends, or the actor is cut mid-sound,
  falls back to the character's reference. In overlapping dialogue, trimming a
  window's end back to the actor's last pause is often enough. Where two lines
  run straight into each other, the voice usually still dips for a moment
  between them; `scripts/audio.py edges --apply` moves the shared boundary onto that dip.
  A quiet dip after someone else's short reply does not make the preceding
  reference single-speaker. Word alignment can also attach a brief response to
  a later sentence across a long quiet gap. When one word appears to span that
  gap, inspect source energy and focused hearings on both sides before placing
  the boundary or assigning the response.
- **Leave no speech behind by accident.** Under `unscripted`, `qa.py check` lists the
  speech that is in no line and no caption, and so plays in the original language.
  `SAID?` marks words that two recognizers agree on, and speech the draft has no
  phrase for. Shorter, fainter or doubtful sounds follow on one line. Read all of
  them, and hear the marked ones again with the command printed below them. Laughs,
  hums, prayers and names can stay as they are. A word needs a line, an
  earlier start or a caption. The ones a script misses are those the draft shows badly
  or not at all: a short reply in the middle of someone else's speech, a first word before a
  pause, a call from off screen, a phrase taken for another language or for
  nonsense. On one film a third of the marked places held
  dialogue ([finding 33](../research/quality.md#finding-33)).
- **A question and its short answer can be drafted as one line.** A parent
  asks, a child says one word, and Whisper writes a single sentence. Read a
  draft line that names its own answer with that in mind, and compare the pitch
  of its pieces on both sides of the pause.
- A `CAST?` in `qa.py check` gives a draft phrase that fits inside one
  directed turn and strongly favors another speaker. It is rare: three in 147 parts of four
  films and two episodes, and two of the three were lines given to the wrong person. Compare mouth movement
  through the phrase and independent samples of both voices. The person in
  the foreground may be listening to someone behind them. If the disputed
  phrase also supplied a voice reference, check its clip list when correcting
  the assignment. The draft scores reflect the cast when the draft was made.

### Estimate pace and length

- **Size the text:** each clone follows its actor's pace, from about 8 to 16
  letters per second. Short lines cost more than their length suggests: even
  "Really?" takes 0.8–1.2 s. `scripts/qa.py fit <clip>` computes the length
  OmniVoice will give every line not rendered yet, with OmniVoice's own rule and
  the reference the render will use: typically within 0.2 s, nine lines in ten
  within 0.4 s, about as close as two takes of one line are to each other. It
  needs no earlier renders, so it works on a new show's first part. It first
  lists the lines that will fall back to the character's reference (snap those
  windows if you can), then flags `OVER?` and `risk` against the room each line
  has, and `SHORT?` for English that ends well before the actor stops at natural
  pace. Run it before the first render and fix the flags. For `OVER?`: widen short
  windows into following silence, merge them with a neighbour, or cut words.
  Treat `risk` on a window under about 1 s as `OVER?`: short English is
  stretched (see below), so even one word takes 0.9–1.3 s, more than fill's
  fastest speed can recover. The estimate is least reliable for such one-word
  lines. It runs short on two- to four-word lines in windows up to about
  1.3 s too: in one fast-talking comedy, eight parts blocked on lines qa.py fit had
  passed ("Oh. She hung up.", "What is it, <name>?"), whose takes came out
  30–60% longer than estimated. Give such lines a third of slack, or keep a
  one-word reply original with a caption. `qa.py fit` now marks them itself: an
  estimated line is `risk` when a take half again as long as estimated (for a
  line under 1.3 s; 0.4 s longer for others) would overflow even at fill's
  fastest speed. A short line it doesn't mark starts fast enough on its first
  render to absorb such an overrun (`predict_speed`, see [Render](render.md)),
  so shorten the marked ones and leave the rest. Cutting a reply to two
  syllables to be safe costs meaning for nothing.
  `qa.py check` and `qa.py fit` print only the lines that need a look: one predicted
  past its window but inside its room carries no flag. On a feature film,
  first renders blocked on such lines and on lines predicted close to their
  window, often ones that fall back to the character's reference. Before
  marking a long video's parts ready, run `scripts/qa.py check <part> --all` and
  shorten lines predicted beyond about 1.1 times their window.
  For `SHORT?`: first check the separated vocals and source speech spans. The
  actor's first-to-last speech span can include a long internal silence. A VAD
  gap can also hide murmured words: confirm the source before splitting it. If it
  separates utterances, give them separate windows and preserve the pause;
  keep a brief original call with a caption when a clone cannot fit it. Re-run
  `qa.py fit` on those windows before adding words. For continuous speech, write
  fuller English, closer to everything the actor says.
  Don't count on fill to slow a short line down (see [Render](render.md)). In the
  `"american"` voice, `qa.py fit` estimates IndexTTS's length instead, from the
  English syllables and how long the actor speaks in the window (IndexTTS
  follows the pace of its emotion reference). There fill does slow a take, so
  `SHORT?` means the English ends early even at fill's slowest speed. Where
  `qa.py fit` finds no actor end (`-`: a shout the VAD missed), its American
  estimate can run short: three shouted lines of one anime passed it and came
  out 15-25% over their room, blocking the part. Give such lines a fifth of
  slack, or shorter `text_us`; a wail ("Waaah!") is drawn out. Unscripted
  talk (interviews, chat, a host's patter) is full of hedges, restarts and
  restatements. English written as tight as its meaning comes out a third
  short there, so write the first draft closer to all that was said, hedges
  included, rather than fixing it after `qa.py fit`.
- **Write to the draft's length guide.** `scripts/dub.py write <part> --draft` says under
  each line how much English fills it: `fits 36 letters, at most 47`, spaces and
  punctuation counted, about five to a word. The first number ends with the
  actor's last sound, and the second is the most that `qa.py fit` passes without a
  flag. It applies the rule below to the draft's window and transcript, so weigh it
  again when you merge or split lines or correct what was said. A line that falls
  back to its voice's reference takes that clip's pace instead.
- **Why the pace varies.** OmniVoice fixes a take's length before generating it:
  the reference's duration, times the English text's weight, divided by the
  weight of the reference's transcript. A kanji weighs 3, kana 2.2, a digit
  3.5, a Latin letter 1 and a space 0.2 (`omnivoice/utils/duration.py`).
  Anything under 2 s is stretched towards 2 s, which is why short lines run
  long. With per-line references the reference includes the line's own
  original, so a line the actor says quickly, dense in kanji, comes out fast in
  English, and one said slowly comes out slow. The same English can take very
  different times on two lines of one character; `qa.py fit` accounts for this.

### Language switches, narration and names

- **Keep what's already in the target language.** If characters speak English in
  the original, leave it and caption it. `audio.py draft` tags such lines
  `[English]`; `scripts/audio.py words <clip> t0 t1 --lang en` re-listens to them.
  If the video has burned-in Japanese subtitles there, use them for the
  captions' `ja`.
- **Keep a third language too.** Speech in neither Japanese nor English (the
  locals in a film set abroad) stays in the original audio with English
  captions, as an English-language film would subtitle it. `audio.py draft` tags it
  with its language (`[German]`); `scripts/audio.py words ... --lang de` re-listens.
  A Japanese character speaking that language keeps their own voice there too.
- **Voice-over can be freer.** A narrator isn't on screen, so merge clipped
  narration fragments into full sentences. Short sentence fragments can be
  harder to synthesize clearly.
- **Check how the clone says names, before you direct the film.** Speak each
  recurring name in a short line with every voice that says it often
  (`scripts/cast.py audition <part> --phrases`) and listen, or read what the
  recognizer writes. For a name read as another word, audition phonetic
  spellings and put the one that works in the job's `say.txt`, a row a name:
  `Miné | Mee-neh`. Write the name as usual in the rows. `dub.py write` then
  spells it for the voice in every line that has it, while subtitles and QA keep
  the usual spelling ([format](../reference/script-format.md#names-the-voices-misread)).
  A changed row in the list renders only the lines with that name again.
- **When one line has to be said another way,** write the spoken line in `text`
  and what the subtitle shows in `subtitle`: `{"text": "Hi, Kay.", "subtitle":
  "Hi, K."}`. Timing and per-take QA use `text`, previews and delivered
  subtitles use `subtitle`. A separate `text_us` replaces both for the American
  voice. A subtitle-only edit changes delivery without regenerating speech.

### Text in the picture

- **Translate the text in the picture the viewer needs** (`"signs"`, with
  `scripts/dub_anything.py new --signs` or by hand): title cards and disclaimers, the
  labels of a diagram the narration explains, a letter or a screen a character
  reads, a page put up to be read with the pause button. Leave the clutter: shop
  signs in passing, posters, number plates, the channel's logo.
  `scripts/media.py signs <part>` (on the CPU) lists candidates in `signs.json` with times and boxes, draws a sheet
  for each (`<part>/signs/NN.jpg`) and a thumbnail of every shot
  (`shots-N.jpg`). Read the sheets, not the OCR: it misreads stylised writing
  and misses vertical brush lettering, handwriting and arched labels altogether,
  so scan the shot thumbnails for text it missed and take the box from the
  frame. A label that repeats a word of the narration is still a label (only
  longer text matching the dialogue is dropped as a caption). A sign shows from
  cut to cut unless it appears mid-shot, but the cut detector misses a hard cut
  between two similar pictures (two pages on white), so check the times of
  anything that changes in place. When text carries across a part boundary, put
  its translation in both parts with the same placement, and check the frames
  on each side of the splice. Assembly must offset a moving sign's `seen` times
  with its start and end; otherwise a correct part preview can become a label
  that jumps to its final position in the full video. For camera reversals, use adjacent sign entries
  with measured start/end boxes; one move across the whole shot cannot follow
  them. Check the first frame after a sign's shot too: ASS rounds to
  centiseconds, so an end rounded past the cut can leave the label on the new
  shot. End it just before the cut when needed. Diagrams come in stages: a label can appear
  seconds into its shot. `scripts/media.py signs <part> --preview [N ...]` draws the
  part's signs and dialogue into their frames as delivered: check that each sits
  by its text, reads against the picture and covers nothing that matters. A line
  of dialogue that would cover a sign (its English or its original) moves to the
  top, if the top is clear; where both are taken, move the sign's English
  instead (`place`). Lay short labels over their original without a box (the
  user's choice; a player can't switch the box on or off); keep `boxed` for
  sentences over busy writing. A page of text shown for a few seconds can't
  be read live in either language: translate it in full anyway, for the pause
  button. Leave what the original itself cuts off at the edge of the frame.
  A handwritten letter in close-up fills most of the frame: put its English in
  the clear area beside it (`place: "page"` with a `box` drawn over that area
  and `width` to fit), in short lines, rather than over the writing.
  `dub_anything.py` runs `media.py signs` only when no part is waiting to render, so on
  a long video with parts marked ready, delivery waits for it after the last
  render. Run `media.py signs` on the parts yourself while the renders go (it takes
  turns with them on the GPU) and place the signs meanwhile.
  Before delivery, run `scripts/media.py signs <slug> --left`: it lists the large text
  the scan found where the script has no sign, the largest of each shot, and tiles
  those frames in `bulk/signs/left-N.jpg`. A film's scan has over a thousand candidates and can
  finish after its parts are directed. Most of what is left is clutter, but look for
  inserts that carry the story: a card or a page the camera stays on, a stamp that says how far along the work is.
  When somebody else may still be editing a part's lines (a parallel director,
  or you, rewording after QA), don't save the whole script to add its signs:
  write them to a file of their own, a JSON list (or `{"signs": [...],
  "subtitle_layout": [...]}`), and merge it with
  `scripts/media.py signs <part> --set <file>`. It changes those fields alone, keeps
  an edit to the lines saved at the same moment, and refuses a sign that could
  not be drawn (a box in pixels, a missing box, an unknown `place`), which would
  otherwise stop assembly after the last render. `qa.py check` reports the same
  faults in a script's signs.
