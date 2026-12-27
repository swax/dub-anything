# QA

Part of [directing a dub](README.md): read its file formats and workflow overview first.

## 5. QA

### Verify the rendered parts

Run `python scripts/dub_anything.py verify sample` while delivery is held.
The runner also checks before assembly. For each spoken part and voice it
checks the script, cast, current WAVs against QA, and one successful timing
result per line. New exports include the ordered take IDs, take hashes and
the hash of the downloaded MP4. A changed take can require a new mix even
when line QA clears it. A mismatch stops delivery. Investigate it before
rendering again with `dub.py generate <part> --match-level` and resuming
the runner. Use the normal export path without a tag.

Older parts without export records are counted separately. The automatic
check leaves legacy parts with no take receipts alone. A manual audit
reports missing QA evidence. Run this on the machine that rendered the
film before cleaning up its working files. Verification cannot establish
whether the speaker, translation or performance is right.

### Review speech

For the optional observation-only triage workflow, see the
[QA pilot](../plans/qa-triage-pilot.md). Keep raw hearings, machine flags and
director decisions separate. A second recognizer agreeing with the first is
evidence, not proof; disputed numbers, negation, missing words and turn boundaries
still need review. A review decision belongs to the current audio, wording,
voice and occurrence window, and must be revisited when those inputs change.

Set `DUB_QA_OBSERVATIONS` to an ignored study directory before the normal runner
starts, or give `qa.py lines --observations DIR`. This archives the first checked
audio and contextual mix before ordinary repair or restoration, along with
settings, raw readings, comparisons and control actions. It leaves the normal
repair policy in charge. After primary QA finishes, freeze the declared sample
with `scripts/qa.py triage enroll DIR --freeze`; use `--allow-incomplete` only
at the final freeze when a stratum is genuinely sparse. Then run
`scripts/qa.py triage hear DIR --reader sensevoice` in the environment for `audio.py second`
and `scripts/qa.py triage report DIR` with VoiceStudio's Python. Secondary
hearings are unprompted, bounded and cached. The report is a review queue: it
cannot queue synthesis, restore takes, mark readiness or approve delivery.

The normal runner records exact current-take hashes after QA. A re-mix can
regenerate audio while fitting, so it is final only when those checked hashes
still match; changed takes return to ordinary QA. After two such rechecks,
another changed re-mix blocks for a timing/reference review instead of cycling.
Missing takes also block. New final receipts are checked again before delivery;
older final jobs without these receipts stay unchanged until reopened or revised.

- `scripts/qa.py transcribe episode-01` transcribes the finished MP4 in English and lines
  it up with the script. Whisper stamps many a line's first word with the sentence before
  it, so words go to the line that says them, not by their times alone.
  Whisper also invents words on background noise; check `audio.py energy` before
  worrying.
  A mix retaining source-language speech can make full-clip ASR omit whole
  stretches that pass the per-line checks. Extract a short stretch of the
  assembled MP4 and check it with `audio.py words <wav> <offset> --lang en`
  (or the target language), without VAD. Narrowing the context helps distinguish
  a transcription miss from masked speech; check this before raising the gain
  or replacing a good take.
  With `--retry-missing`, each line that comes out differently gets another hearing
  by itself, without voice detection, with 0.2 seconds before and 0.3
  after the window where available. The `crop` row is independent of
  `got`. A nearby voice may be included. Listen before drawing conclusions.
  `--save` keeps the hearings with the mix's hash, for `qa.py hearings`.
  `scripts/qa.py watch sample --wait` does both for every part of a job as it
  becomes final, beside the renders, and hears a part again when it is rendered
  again. Run it before the job's bulk files are deleted.
- **Check each rendered line on its own too:** `scripts/qa.py lines episode-01`. The
  full-mix QA hid these problems:
  - junk at the start of lines (reference leakage, in [gotchas](gotchas.md))
  - dropped words in fast lists
  - meaning flips like "can" heard as "can't" (any change in negation is flagged)
    or "seventy" as "forty" (so is any number heard as another), and in English a
    rude word the line doesn't have ("sit", "sheet" or "beach" in an accent): reword it
    if a fresh take says it too
  - words a voice can't say
  - lines that came out silent
  - a take that says it right in somebody else's voice: its pitch is 6
    semitones or more from both the actor's line and the actor's usual pitch
    ([finding 30](../research/quality.md#finding-30)). It gets up to
    two fresh takes, the second from the voice's own clips if the first two came
    from the actor's line. A hurried line may not fit at the clips' pace: it keeps
    its take and is settled, for you to shorten. When the fresh takes fail too, reword the line: a musing "I
    wonder" is often murmured low from any clip and a one-word exclamation shouted
    high, where a direct question or a full stop comes out at the usual pitch. If other lines on the
    same clip go the same way, it's the clip: excited speech pulls every take made
    from it along. An actor putting on a voice can trip it too; leave those to the listener

  Numbers, units, contractions and "Dr." are normalized, so formatting doesn't
  count as a failure. In an English hearing, a price like `¥50` is read as
  yen or yuan if only one of the two occurs in the line's script. The symbol
  alone cannot tell you which currency the actor actually said. Listen for
  the unit where it matters. Skim the cached per-line hearings even when no lines are
  flagged: a high overall match can hide an omitted short name or clause, or
  a pronoun substitution that changes whom the actor means.
  Check disputed words in the actual mixed movie too: an isolated take can
  transcribe correctly while music or effects reduce its clarity. Compare
  narrow and contextual crops without prompting the expected words, and use a
  second recognizer. Context can recover words that isolated transcriptions
  missed; record both readings before judging a substitution. When these checks
  recover the intended words, record any remaining clarity question for the
  listener. Repeated unwanted profanity readings need rewording.
  If repeated takes lose a short setup clause, check it with a second recognizer.
  When both omit it, try folding its meaning into the main sentence instead of
  another separate lead, then check the whole line and its actual timing again.
  Triage each flag. A random glitch (a dropped word, a
  mangled first word) usually clears with a fresh take:
  `scripts/qa.py lines episode-01 --reroll` queues the flagged lines, and the next
  `generate` re-rolls them.
  A word the voice can't say needs rewording. Every take is a new roll of the
  dice, so re-check after each render. A fresh take can also come out worse
  than the one it replaced: `--reroll` keeps each replaced take
  (`takes/` in the part's bulk folder), and the next check puts the best one back when the
  new take transcribes worse. The next `generate` then only re-mixes. What
  Whisper heard in each take is kept by the take's hash
  (`<part>/heard.json`), so the check after a round listens only to the
  re-rolled takes, and one after a re-mix loads no model at all: on a film's
  first parts a 34-line check after a round heard one take, and one after a
  re-mix took 5 s instead of about 50-200 s per check before. A line that
  fails on its fresh take too is *settled*: it gets no more rolls (later
  rounds almost never fixed one, [finding 22](../research/quality.md#finding-22)) and
  goes to the report for rewording or the listener. In the
  `"american"` voice most flags come from the conversion rather than from
  IndexTTS, so when IndexTTS's own take of a flagged line says it right,
  `--reroll` queues that take to be converted again instead (conversion is
  random too), keeping its performance and timing; after two failed
  conversions it gets a fresh take. Judge each flag against the intended
  text and the audio. Names and specialist vocabulary can confuse QA even when the take is
  correct; flag uncertain cases for the listener. On a feature film, the first
  round cleared the real glitches; later rounds mostly re-rolled names and
  dropped fillers ("Hmm", "huh") that ended up accepted anyway. So reword a line
  that fails twice rather than waiting on another roll: a one-word line
  misheard on every take ("Fine." heard as "Find.") usually clears with one
  more word of context ("That's fine."). Leave names to the listener. Reword
  at once a line QA hears as profanity or a slur, even if the take is probably
  right: a listener can hear it the same way. A
  hesitation ("Um...", "Well...") or a one-word answer that fails twice goes
  back to the original audio, with a caption if it says anything. A take that
  starts with the line's own Japanese (QA's "leading extra" in Japanese, the
  same on every take) is the per-line reference leaking: give the line
  `"line_ref": false`. A leaked ending can also look like an English syllable
  in the recogniser's output. Compare repeated extras with the reference's
  last words, then verify the new take's prefix with the checked character
  reference. In English and Spanish, `trailing extra` means the recognizer
  heard the full normalized line plus more words. Listen through the end
  of the take, especially after a question. Compare the reaction with the
  source before deciding whether the extra sound belongs there. An ASR
  guess in a breath or a pause can also trigger this warning.

  A recognizer can omit stray syllables even with voice detection off.
  For a quick listening pass after rendering, run
  `scripts/qa.py starts episode-01 episode-02` on final parts of one job.
  It checks the takes against their QA hashes, then collects short, quiet
  sounds separated from the main speech by a pause. Listen to `starts.wav`
  in the printed scratch folder. `cues.json` maps reel seconds to the part,
  line and part-relative start. The excerpts are peak normalized for
  listening. Check the full mix before acting. Most are intentional breaths,
  hesitations or short words. A fragment matching the end of the reference
  merits a new take with a clean fallback. The scan leaves QA unchanged
  and can miss speech joined to the first word.

  When the American voice's conversion keeps garbling a
  line that IndexTTS said right, other words in `text_us` usually clear it.
- Give the listener specific moments where delivery or the mix needs a judgment.

### Read the hearings beside the script

`scripts/qa.py hearings episode-01 episode-02` prints only the lines that the
recognizer heard differently from the script, in the take (`qa.py lines`), in the
finished mix (`qa.py watch`) or both, with a `*` on what line QA flags and on a rude word
heard only in the mix. It loads no model, so it is quick to run over a whole film. A hearing belongs to its audio:
one of an older take or mix is reported as missing, not shown. Names,
homophones and split compounds differ too (the common English homophones count as
equal: `HOMOPHONES` in `languages/en.py`), and most rows need nothing. Look for
a changed meaning, a word that comes out differently each time, and a line heard
well alone but lost in the mix. A line the mix's hearing gets wrong is heard again by
itself; the report shows both, and only the lines that differ in both. `--levels` adds each window whose level is far from the original's, by the
thresholds of [the comparison below](#compare-levels-in-the-finished-mix),
part by part and before the film is assembled. A one-word reply far softer than the
original is often better kept as the actor said it, with a caption.

`scripts/audio.py edges episode-01 episode-02 --outside` lists what the dub leaves of the
original voice. It shows where a voice goes on for 100 ms or more past a window's edge, up to the next window or
caption, with how loud it gets beside the line and where it begins or stops. It also shows the speech
in no line or caption at all (`SAID?`, see [Pauses and handoffs](translate.md#pauses-and-handoffs)) and ends with
the command that hears all of that again. `qa.py
check` prints the same places as `LEFT?` and `SAID?` while you write a part, when moving a window
costs no render: deal with them there, and run the list over the finished film for the
windows that moved since. Those moments play in the original language. Some are laughs, crowds and
breaths that belong there. Others are a phrase that needs its own line or a
window that closes early. It differs from the edges `qa.py check` leaves alone: it
follows the voice further and also finds one that pauses for a moment at the
edge. On one film it listed 80 places; 17 weren't among those `qa.py check` had
printed then. It needs the separated vocals, so run it before cleanup.

Look at the vocals' loudness and pitch past the edge every 0.1 s to tell them
apart. A held last syllable stays loud on one steady pitch, straight on from the
word, and Whisper gives it no word of its own. Its English has finished by then,
so the actor's vowel comes back after it: extend the window to where the voice
stops. A soft first word ("ah", "sorry") left before the window needs the same at the
start. To see whether a word is there, transcribe the line from both times:
`audio.py second <part> 60.36:62.45 60.57:62.45`. A laugh, a sigh or a crowd comes in
bursts, on a changing pitch or after a dip, and a slap or a door starts at its loudest
and dies away evenly: leave it. Where the next line starts at once, put the shared edge on the
quietest moment between them. A voice held across a part cut can't be covered from one
side, so move the cut or keep that line original. In a lively film more than half
the places listed can need a wider window. It's timing only, so the approved
takes stay.

When a cached take appears in several windows, review each occurrence's timing
and handoffs separately. Persist approvals by occurrence as well as take hash so
one occurrence cannot overwrite another.

### Check the finished film

After packaging a dub the runner runs `scripts/qa.py film <film> <job-dir>` and puts the result in
`report.md`: what it finds under "Needs attention", the rest under "Numbers". It never
holds a delivery up, so read it before you hand the film over. Where no line plays the dub
is the original sound, and the check compares the two tracks there. It lists

- a part more than 5 ms out of step. One AAC frame is 21 ms, and an earlier second delivery had
  moved a whole dub by that much;
- silence of 3 ms or more, or a click, where two parts meet. `scripts/media.py mend` [puts those
  right](package.md#where-parts-meet) in the finished film;
- a dub that is silent for 0.3 s or more while the original isn't;
- clipping, a part that doesn't match the original at all, and a track that ends early.

It reads both tracks from start to end, under two minutes for a two-hour film, and needs
no model or stems: give it the archived job directory after teardown. It can't tell whether
a line is right, and it leaves out half a second around every window.

### Compare levels in the finished mix

When the export carries both mixes, check the audio indices with ffprobe.
Run this optional check on the complete, aligned movie before discarding
the split manifest. For a dub followed by the original, use

```sh
python scripts/qa.py mix film.mkv work/jobs/sample --dub 0 --original 1
```

The job supplies the dialogue windows and actual split offsets. For an
archived job, pass `--manifest path/to/parts.json` if you kept a separate
copy. For one part with both tracks, give its `script.json` in place of the
job directory and use a video starting at the same time as the script.
Audio indices and line numbers start at zero. Check the printed track names.
Use the same cut, from the same revision, with both tracks on one timeline.

The tool uses ffmpeg and NumPy, without a backend. It compares mono levels
in 64 ms frames every 16 ms. The 90th percentile describes louder moments
and the 10th describes quieter ones. It lists windows with a change of at
least 8 dB at the loud end, or a drop of at least 20 dB at the quiet end
to −65 dBFS or below when the original was above −75 dBFS. These are
exploratory thresholds. Speech, music and effects all contribute.

- For louder lines, check camera distance and the surrounding voices. A row
  of identical minimum gains in the generation log can flatten a fade into
  the distance. Look for deliberate attenuation before proposing a change.
- For softer lines, check delivery and reference choice before gain. A calm
  reading of a shout still sounds calm when amplified.
- For quieter gaps, first see whether `scripts/audio.py room <part>` lists the
  window: assembly [puts the room back](package.md#room-tone) there, after this check. Otherwise
  compare the timing of breaths, background voices and other room sounds. A new pause can also be a good performance choice.

Without playback, report the measured difference, location and uncertainty.
Check the picture, source activity, gain log and transcription. Save short
pairs for the listener. With playback, include some unflagged exchanges,
especially the turns before and after a change between a line reference and
a fallback in `rendered.json`. Pitch alone can follow music. Neither this
list nor a passing transcript establishes voice continuity. Keep these checks
advisory and never apply the measured difference as an automatic gain.

### Listening with the picture

When your tools deliver audio, hear a disputed phrase in the mix before reading
the proposed words. Include the lead-in and the next reaction. Watch who starts
to speak and who is listening. Note the first hearing separately from any
revision after checking the script, stems and other recognizers. In a quiet
exchange a breath or a laugh may do the work of a spoken reply.

Use `scripts/media.py clip` with seconds in the input and a new output path
in the job's scratch folder. Check audio stream order with ffprobe first.
Audio indices start at zero and count audio tracks only. For example, with
one dub followed by the original, this plays the original first and repeats
the picture with the dub.

```sh
python scripts/media.py clip film.mkv 25.5 33 work/jobs/sample/scratch/check.mp4 --audio 1 --then 0
```

Omit `--then` for a single pass on a source or part export. The copy omits soft
subtitles and uses stereo AAC without loudness normalization. Review what is
audible in context, including entrances, pauses, speech under music and tails.
Use the actual tracks for precise measurements and the packaged movie to check
subtitle placement. Keep a record of the input version, track order and times.
Only report listening observations for audio you could actually hear.

### Review on another device

Build a short review in a new scratch directory. Check the zero-based audio
track order first. The two MP4s per scene are subtitle-free and keep their
relative levels. Open `index.html` locally to switch tracks or jump to a scene.

```sh
python scripts/media.py preview make film.mkv work/jobs/sample/scratch/review --dub 0 --original 1 --scene 12 32 "At the station" --scene 74 90 "On the bus"
python scripts/media.py preview serve work/jobs/sample/scratch/review --minutes 60
```

Before assembly, give the rendered MP4 as the input and use
`--original-video <split.mp4>` with part-local times. The first audio
track of each file is used by default. Build the clips on the rental and
download the review folder to the directing machine before serving.

By default the server listens only on loopback. For a requested remote
review add `--ngrok` to `serve` on a machine with ngrok configured.
This sends the review through a third party. Share the HTTPS URL and
eight-digit code privately. Access expires in 60 minutes by default.
The server limits failed attempts and serves only the player and the
numbered clips. Keep the machine awake and the process running. Ctrl+C
ends the session early. Keep the code out of logs and job notes.
