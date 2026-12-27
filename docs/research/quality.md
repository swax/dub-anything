# Transcription, QA and controlled trials

[Research index](README.md#findings) · [Comparison method](README.md#how-the-variants-were-compared)

<a id="finding-12"></a>
## 12. Burned-in captions

**Burned-in captions are the best transcript, and a casting signal.** A
fourth show, an animated series, was recorded with the broadcaster's closed
captions burned into the picture. Read by OCR (`media.py subs`), they were on
screen for nine dubbed lines in ten. Whisper's draft was more than a quarter
wrong on about one line in eight: names swapped for other names, a key word
heard as a similar-sounding one, slang it didn't know, and three stock
"thank you for watching" phrases over silence. The captions had most of
those right. They also carried the cast: the lead's lines were in a colour
of their own on most of them, bit parts too short for speaker embeddings
had their name in brackets, and an off-screen or inner voice was marked.
Where the embeddings' first choice and the final cast disagreed (under one
line in ten), the captions usually decided. In one gag, the colour showed
that a line the context gave to the lead was the other character's. The OCR
misreads a character now and then, so captions and Whisper are read side by
side, and window timing still comes from the VAD.

<a id="finding-22"></a>
## 22. When to stop rerolling

**QA rounds cost more than they fix: hear each take once, and stop after
one fresh take.** On a 90-minute film (28 parts, one voice) the three QA
rounds after each part's render took 139 checks averaging 52 s (about two
hours) and 92 rounds of fresh takes; most parts used all three rounds, and
the lines still flagged at the end were names and near-misses. Two changes,
tried on the next film of the same length:
- `qa.py lines` keeps what Whisper heard in each take, keyed by the take's
  hash, and loads Whisper only when a take is new. A check after a round
  heard 1-5 takes instead of the part's 11-34, and one after a re-mix
  loaded nothing (5 s). The film's 56 checks took 32 s each on average (30
  minutes in all, against two hours); hearing itself was 136 s for 311
  takes, and the rest was waiting for the GPU behind directors' tools and
  loading the model, so what remains to win is in the queue, not in
  Whisper.
- A flagged line gets one fresh take; if that fails too, it is *settled*:
  listed for the report and the director, with no further rolls
  (`SETTLE_TAKES` in `qa.py lines`). On the first parts rendered with three
  rounds, the first fresh take fixed 5 of the 7 lines it re-rolled, and
  rounds 2-3 fixed none of the other 2: one, a common noun, came out garbled
  differently on every take, a word the voice can't say, which a stricter
  "heard the same way twice" rule would have kept re-rolling. Rewording such
  a line fixes it; another roll doesn't. With the rule on, the film took 22
  rounds (18 first rounds; the 4 later ones before or at the switch)
  against the earlier film's 92, and 13 lines settled; the director
  reworded the garbled ones after delivery (each re-render about 20 s, QA
  about 10 s, once the GPU was free) and left names and fillers ("Aw"
  heard as "Oh") to the listener.
Two kinds of flag were the check's own: Whisper writes a letter grade
"B-minus" as "B-" and "eighth" as "8th" (both now normalised,
[languages/en.md](../languages/en.md)). A filler "nah" heard as "now", on the
other hand, is a real flip worth rewording.

<a id="finding-23"></a>
## 23. Short-line candidates

**Seeded short-line candidates can improve QA scores; keep them optional.** A
prospective actor-voice trial compared the normal full render and its
conditional fresh take against the same natural baseline plus fixed seeded
alternatives. Wording, voice, references and render rules stayed fixed
within each comparison. Actual speech timing, protected onsets, audible
tails and cached transcription determined eligibility; endpoint gains alone
could not excuse garbled words or an unsafe handoff.

Some alternatives improved automatic validity or ended closer to the source.
Others all failed, and ordinary production still needed rephrasing or source
boundary review. A correctly aligned spoken phrase can also have an effect
tail that prevents assembly. A baseline window repair is a separate protocol
amendment, not a candidate benefit; preserve its original failed attempt and
cost. Keep failed native requests in the trial rather than replacing them
with extra attempts.

Generating alternatives for every selected line required substantially more
generation work than the control's conditional fresh takes. `qa.py shorttakes`
therefore remains an explicit optional workflow; the normal runner does not
call it. It preserves immutable candidates and matching settings, reuses
hearing caches, and supports separate measurement and application. Current
production audio must still pass ordinary QA after later fill or remix.

Cost records distinguish action wall time from queue wait, held GPU
reservations, backend task time and recognizer work. These layers overlap;
reservation wall time is not active GPU compute. Source-specific counts,
measurements, failed attempts and protocol strata stay in ignored `work/`
files.

A small blind follow-up favored the normal control whenever the listener
expressed a preference. Identical pairs were judged ties. Improvements in
automated validity or endpoint alignment did not predict preference. This
does not prove a transcription alarm was false: overall preference and word
correctness are different judgments. Acting, clarity and voice likeness were
not rated separately, and the limited listener sample cannot establish a
general ranking.

Retain the usual pipeline. The next experiment is evidence-based QA triage:
record why a line is flagged, compare unprompted isolated and contextual
readings, and retain uncertainty when the evidence conflicts. Sample passing
lines too, so fewer flags cannot conceal missed defects. The
[QA pilot plan](../plans/qa-triage-pilot.md) keeps the new checks observational
while measuring their decisions, costs and private listening outcomes.

<a id="finding-24"></a>
## 24. Observing QA decisions

**Observe QA before changing its repair policy.** `qa.py triage` now archives
immutable first-check audio, contextual mixes, settings, raw hearings and
ordinary repair actions through optional `qa.py lines` capture. Its frozen
sample includes both flagged and passing lines. Bounded, unprompted isolated
and contextual readings produce a director review queue; they cannot queue
synthesis, restore audio or approve delivery. Physical defects and possible
meaning changes remain visible even when another recognizer passes. A
reviewed passing control records only that the bounded checks found no
defect, not that its acting or likeness is approved. A prospective frozen
sample has received bounded reviews, including passing controls; a cached
resume reused all hearings without new inference or production changes.
Unresolved words and timing stay visible, and listener outcomes remain
pending. The default repair policy is unchanged. Retry logs are retained
rather than overwritten.

<a id="finding-28"></a>
## 28. Sharing separated stems

**Separate each part once, and share it with the second voice.** VoiceStudio
separated every upload with htdemucs, and `audio.py separate` then replaced those
stems with Roformer's, so the htdemucs pass only spent GPU time; the
American voice's job uploaded and extracted the part again. The pinned fork
now uploads without separating, takes the client's stems, and forks a job
over the same hard-linked media. VoiceStudio's transcription and
diarisation run on the Roformer vocals. On a 35-second test clip, prep took
35 s with the Roformer pass at 3 s, and a fork took no GPU time. Prep's
models no longer need a backend restart: unloading them leaves about
0.8 GB reserved, unchanged after four preps in a row. A render over attached
stems mixed their background in as before.

<a id="finding-30"></a>
## 30. Takes in somebody else's pitch

**A clone sometimes says its line right in somebody else's voice, and the
pitch shows it.** Transcribing a take can't: the words are correct. On a
film with 20 cloned voices, 881 takes were measured against their actors.
Most were within 2 semitones of either the actor's own line or the pitch the
actor usually speaks at, whichever was nearer (median 1.4); 47 (5%) were 6 or
more from both, a mother's line in a man's voice or a call an octave up.
- *Why 6 semitones.* The speaker embeddings, which know nothing of the limit,
  score takes up to 6 semitones away about as they score the closest ones
  (0.42-0.47 against the actor). Beyond it they fall to 0.35, which that many
  ordinary takes would do by chance once in 10,000 draws. The embeddings
  alone can't do the job: most lines are one or two seconds, where a good
  take is often nearer another character.
- *A fresh take changes the pitch.* Between two takes of the same line it
  moved a median 2.8 semitones, and over 5 in a quarter of them, so most of these
  are bad rolls rather than voices the engine can't do. `qa.py lines` gives
  them a fresh take, as it does wrong words, and keeps the nearer
  of the two when both say the line. Over the film that mended 40 of 61.
- *After two, something else has to change.* A second fresh take from the same
  reference mended 7 of the 13 lines that got one. A clip of the character's
  ordinary speech, in place of the actor's own muttered second, then mended 3 of
  the 6 it was tried on, so the third take is now made from the voice's clips.
- *A wide gap in the embeddings is rare, and worth a fresh take.* In an episode
  with two hosts of one age, 28% of 485 takes lay nearer to another voice of the
  cast than to their own actor's, but only about 1% by more than 0.2. Six lines
  beyond that got one fresh take from the same reference. Four came back to 0.12
  or less, one lost its first words, and one stayed as it was: its actor murmurs
  it 6 semitones under her usual pitch. Five of the six first takes had been 4-7
  semitones above that pitch, inside the limit or beside a high line of the
  actor's own, so nothing flagged them. No tool looks for this yet.
- *The rest was the wording.* A musing line was murmured 6 semitones low from
  either clip, in two scenes, and came right at once as a direct question. A
  call written with an exclamation mark was shouted 8 semitones high three
  times over, and with a full stop it wasn't.
- *A reference in an unusual pitch is a different fault.* One character's
  fallback clip was a sales pitch, 5 semitones above his conversation, and
  every short line made from it came out that high; rolling again gives the
  same. `qa.py check` compares each reference with the character's lines
  before anything is rendered and warns from 4 semitones.
- *An ordinary pitch doesn't make a good reference either.* Four short phrases
  were cloned from each of nine clips of three voices. One clip 0.2 semitones from
  its actor's usual pitch gave takes 7 above it, another 1.2 below gave
  them on it, and a man's clip in use until then, 4.5 below, gave them 6.5
  below. `cast.py audition` now prints where each take lands, which is the
  test that counts.
- *The tracker.* Normalised autocorrelation in NumPy, 40 ms steps, taking the
  shortest period that fits nearly as well as the best. Against each actor's
  usual pitch it made fewer octave errors than pYIN and five variants of
  YIN on the same lines, and takes about 0.1 s for a line and its take, so
  `audio.py pitch` and `contour` no longer need librosa.

<a id="finding-33"></a>
## 33. Speech that no line covers

**A directed script leaves words behind, and nobody notices them in the
scripts.** One film's 32 dialogue parts were directed, rendered and passed QA
with 31 pieces of dialogue in no line and no caption: replies of a word or
two, first words before a pause, calls from off screen, and phrases the draft
held as nonsense or in another language. QA listens to the lines there are, so it had
nothing to say about them.
- *What finds them.* Draft phrases that lie mostly outside every window, and
  detected speech that no phrase covers. On the scripts as they were,
  the check marked 104 places with `SAID?`, 35 of them dialogue, and listed 143
  fainter or shorter ones on the line below. It missed two of the 31: a word right
  against its window, and one spoken very softly.
- *What marks a place.* Two recognizers agreeing on a real word, or 0.4 s of speech
  the draft has no phrase for, no more than 14 dB below the part's
  lines. A recognizer alone hears words in laughter and music. Grunts and
  hums are agreed on as well, so a word needs three different letters, and a
  kanji counts for two.
- *A softer detector.* The detector that finds the edges of a window leaves out a
  short word by itself. A threshold of 0.4 with pauses from 200 ms finds more of them.
- *What it costs.* Under two seconds a part, with no GPU. The finished film still
  shows about two marked places a part, mostly prayers, laughs and names called
  out. All 73 were heard again, and two of them led to a better script.

<a id="finding-34"></a>
## 34. The sound of the room under a line

**The separator takes the air of a room for part of the voice, so it goes out
at every line.** In one film the background of 426 of 820 windows lay 6 dBA or
more under the quietest moments of the original around them. The room itself
was at about -59 dBA, some 35 dB below the speech, and the English covers most
of the loss. The pauses in the English show it: in 36 windows they were
10 dBA or more quieter than the pauses just outside, in 14 of them 20 dBA, often in
line after line of one scene. Two other finished dubs, measured without
A-weighting, have such holes in 1% and 6% of their lines.
- *What assembly adds.* Noise, shaped band by band to the quietest tenth of the
  original within 6 s of the window, less what the background kept. In the 63
  windows that had been 6 dBA or more under the room, the pauses came to
  its level (median from -10.6 to +0.4 dBA). None is 10 dBA under it any more.
- *Why noise.* A copied stretch repeats what is in it, and a scene full of talk
  seldom has a clean one as long as the line. The moments between syllables are enough
  to measure a spectrum, and noise holds no words.
- *The level.* The quietest tenth of steady noise lies below its mean, by up to
  10 dB in a narrow band. Correcting for that as if every frame were a pause came
  out 1 to 2 dB too loud: speech fills about half of them.
- *What it leaves.* Places louder than -40 dBA, whose floor is a crowd or
  traffic. Four windows there are still 6 dBA or more under.
- *What isn't air.* Under one window the separator had taken a chant, and the first
  version filled the gap with noise 15 dBA above the original's own quietest 0.1 s
  there. In the other 425 windows it was at most 7 dBA above. Beyond 10 dBA nothing
  is added now, and the director is told to carry the sound on.
- *Open.* Levels and spectrograms show an even room. No listener has compared the two
  versions yet.
