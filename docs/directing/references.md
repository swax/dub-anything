# Voice references

[Rendering](render.md) · [Cast format](../reference/voice-format.md) · [Script options](../reference/script-format.md)

## Choose the audio for each line

By default (the script's `render` block) each take follows the actor's own
delivery of its line and ends where the actor stops with [fill](render.md#fill-and-speed-prediction).

**Per-line references** (`line_ref`). Each clean line can use its actor's
original audio and matching source transcript as the reference. OmniVoice
copies the reference's delivery and accent. For new Japanese → English actor dubs, set
`"render": {"line_ref": true, "ref_prefix": false, ...}` and use the current
line alone when clean, with a conversational fallback for unsafe lines.
Existing scripts keep the shared prefix by default: the voice's clips from
`voices.json`, a pause, then the current line, with their transcripts joined.
Those clips are intended to stabilize identity, but the engine receives one
combined reference without separate roles. The prefix can compete with the
current line's performance. The original trials established the benefit of
adding per-line speech, not of retaining the prefix versus using the line
alone (see [research finding 6](../research/voice-cloning.md#finding-6)). A line's own
`"ref_prefix": true` can opt back into that combined reference. Generation and
timing prediction use the same choice, and source-only cache identities
include the original audio and transcript. This changes conditioning, so
compare on an isolated job before changing an approved dub.
Dubbing into Japanese it's off by default (see [languages/ja.md](../languages/ja.md)).
A line keeps the character's reference when it has `"line_ref": false`, a
hall or handset effect (`echo`, `pa`, `telephone`), a window too
long to fit OmniVoice's 20 s limit with any enabled prefix, or a window that isn't
clean. A window isn't clean if speech runs on past its end: the reference would
end mid-sound, and OmniVoice finishes that sound at the start of the take.
With `dips` (the `render` block's third switch) that doesn't count where the
voice dips 20 dB below the line's level within 0.15 s of the end, too briefly
for the 50 ms pauses speech detection needs: a turn change in fast dialogue,
or the actor's own tail. The line's original is then cut at the dip. In a
quick family argument this gave 5 of 13 run-on lines their own reference;
the rest overlapped for real. Nor is a window clean if Whisper hears
something other than the line's `ja` (crosstalk) and neither of the second
recognizers heard the line there when the part was drafted (`second.json`):
Whisper alone mishears many short windows
([finding 31](../research/voice-cloning.md#finding-31)). Nor is it clean if the voice is nearer
another character. With `cast_lines` (the `render` block's fourth switch) that
last test needs two votes: the line must be nearer another voice's reference
*and* nearer another character's cast centroid (its clips plus up to 30 lines
cast to it in the show's other parts, as `audio.py draft` scores them; each part keeps
its lines' embeddings in `refs/vectors.json`, so later checks don't compute them
again). A short
reference can miss most of a character's range: in one anime whose young voices
all scored about 0.5 against each other, the references alone sent 45% of the
lines to their fallback, a whole confession included ("nearer" a girl who had
one line in the scene); with both votes, 20%. The decisions are cached in the
part's `refs/clean.json`, and other parts' cast lines are not in the key, so a
decision stays put while the show is directed. A part checked while a
character had only a few lines cast elsewhere keeps decisions made against
that thin centroid: in one film, twelve of a man's lines in a quiet room went
to his fallback as "nearer" the girl he spoke to, whose centroid then came from
one scene. Move the file aside and check the part again once the cast has
grown. In a quiet room the embeddings can still hear the room more than the
voice (his whispered lines "nearer" her, her lines "nearer" him); pitch settles
a man against a girl or a woman (`audio.py pitch`, or the window's median f0). When
pitch gives a window clearly to its own speaker and nothing else speaks in
it, the reference is safe: give the line `"line_ref": "sure"`. That skips only
the comparison of voices; the window's end and its words are still checked, and
a dip is still cut. Shouts and breathless lines often need it in a part where a
minor character's reference is only a second or two of noisy speech. The comparison reads katakana as hiragana, but a word
Whisper writes in kana where `ja` has kanji still counts against it: write
`ja` the way it is said when a short line falls back only for that. `generate` prints each line that
falls back and why. A line whose window overlapped the next speaker came out
as gibberish on every take until this check excluded it, so don't force
one. Snap its window instead (see [Translate and time](translate.md)). A take's reference
depends on its window, so moving a window re-synthesizes that line.

## Compare candidates by ear

For reference comparisons, keep the English, seed, speed, engine and effects
fixed within each pair. Preserve the exact reference audio and transcript,
raw outputs and generation settings. Use level-matched playback copies and
ask the listener to judge delivery and voice likeness separately. Keep these
trials distinct from the preview's fitted takes; different timing or wording
would confound a reference-only comparison.

Record a listener's declared overall preference as one vote per pair, with
delivery and likeness unspecified. Selecting the same take in two controls
does not establish two independent judgments when the listener used both for
overall sound. Preserve the original feedback and annotate its interpretation.

Equal active-speech RMS can still leave perceptual loudness differences. Check
loudness and peaks separately when a listener reports jarring variants, and
keep their report of harsh or projected delivery in the evidence. Preserve the
reviewed audio; any revised playback copies need a separate version so saved
votes remain tied to what the listener heard.

Check a very short original reference with an actual take before choosing its
fallback from duration alone: verify the words, complete source boundaries and
generated handoffs. When the original contains overlapping speakers, use a
checked clean reference from the same speaker's nearby conversation, or retain
the original with a caption. Keep those exceptions explicit so an automatic
fallback cannot silently replace the source-only policy on substantial lines.

Review fallback lines together by reference as well as in their surrounding
dialogue. A clean reference still needs to suit the scene's delivery. Several
jarring takes sharing one fallback are a reason to audition that reference's
register before changing the engine or every line's settings. A source rejection
for speaker mismatch also calls for an attribution check; substituting the
assigned character's reference does not resolve that casting uncertainty.

## Choose a conversational fallback

For fallback duration, OmniVoice recommends starting with
[3–10 seconds](https://github.com/k2-fsa/OmniVoice#voice-cloning) and warns that
longer audio can reduce cloning quality. A duration comparison should use
shorter and longer cuts from the same clean conversational passage; changing
the passage and its length together cannot isolate the effect of duration.

For a conversational fallback, a complete utterance around four seconds is a
useful starting candidate. Preserve natural word boundaries; three to five
seconds is preferable to cutting a word to meet an exact duration. Assess
the voiced span and speech level inside that cut: several seconds of silence or
room noise do not make a useful four-second conversational reference. When a
short source phrase contains a deliberate internal pause, direct its phrases
at their own onsets before interpreting a `SHORT?` prediction; choosing a slower
fallback to fill the pause would erase the original timing. Assess
neutrality relative to that speaker's ordinary conversation and recording
conditions. Screen pitch, pitch variation, level, speaking rate and spectral
balance separately for extremes; quiet whispers and unnaturally flat speech
also need review. The existing register measurements are heuristic screening
features, not a validated neutrality classifier. Audition shortlisted references
through the same small set of translated lines in context, then keep the
approved fallback consistent through the scene. Clean per-line Japanese
references still supply their own original performance.

`qa.py check` and `qa.py fit` warn when a reference is 4 semitones or more above or
below its character's lines in the job: a sales pitch, a scolding or a whisper is easily
taken for ordinary speech while cutting clips, and every short line made from it
comes out that way. From 7 semitones on, off the lines it serves too, `qa.py check`
marks it `!`: mostly somebody else talks in the clip as well, and the takes come out in
that voice. `scripts/cast.py voices fallbacks <voice>` lists the character's
directed lines that last long enough and start and end in a pause, those nearest the
usual pace and pitch of all the others first, as rows for `cast.py voices build`. Read
the words and take a complete, ordinary sentence: one with a hesitation or a laugh in
it can measure as well as any. For a phrase inside a longer line, `audio.py pitch
<part>` prints the pitch of each.

Treat casting and fallback selection as separate decisions. A clean sample that
establishes the speaker's identity still needs a generated audition before it
becomes a recurring fallback. For an unreviewed recurring voice, try a small set
of target-language lines: a statement, a question and a short reply in context.
Check complete words, articulation, perceived pace, pitch and transitions to the
neighboring dialogue. Keep the ordinary conversational sample as the baseline;
choose a different register when the scene supports it. Reserve uncertain
choices for a small post-dub listening page rather than blocking the whole dub.

## Audition the fallback

With the backend running, use a prepped part and zero-based line numbers.
The tool follows the line's fallback override and the render's voice mapping.
It deliberately disables per-line references and fill to let you hear the
chosen reference on its own.

```sh
python scripts/cast.py audition sample-01 --lines 0 4 7 --seed 23
python scripts/cast.py audition sample-01 --phrases work/jobs/sample/scratch/trial.json --seed 23
```

For the second form, give exact voice keys and short target-language phrases.
For example, try the same question on two candidates.

```json
{"speaker_1":["Is this the right stop?"],"speaker_1_fb":["Is this the right stop?"]}
```

The optional seed requires recorded reference clips and uses private clone
profiles. Each trial has its own dub job, even on a film with two dubs.
Allow seven seconds of part length per phrase. As soon as generation finishes,
the tool writes `audition.mp3` and an index of playback offsets, phrases,
reference fingerprints and seeds to a new folder under `scratch/`. Start
listening while line QA runs. Check its results before choosing voices.
The trial records move into that folder even if the check fails.
Compare takes by ear at similar levels and record your choice in the job notes.
Recheck the result at the actual speed in the scene.

Beside each phrase the tool prints how many semitones the take lies from the pitch
its actor usually speaks at, then each reference's median and furthest take. Judge a
candidate by those, not by its own pitch: one clip within half a semitone of its
actor gave short replies 7 semitones too high, and an ordinary-sounding one gave a
man's lines 6 too low. Try the phrases that go wrong, which are mostly replies of
one to three words. Take the candidates you turn down out of the cast with
`cast.py voices drop <key> ...`.

Use a separate VoiceStudio dub job for comparison takes, or copy existing
production takes into the job's `scratch/` for review. The standalone
`/generate` endpoint adds every audition to the user's generation history.
At the configured limit it removes the oldest unstarred entries and can
delete their audio files. Dub-job renders keep their audio with the job.

When comparing candidates, hold the requested text, seed, configured speed,
steps and effects fixed, and match playback loudness. The same speed setting
can still produce different perceived pace and clarity with another reference.
Record an overall listener preference as an overall preference; it does not
separately establish emotion transfer or voice likeness. Keep qualified or tied
preferences qualified, and verify wider changes on more than one line or seed.
Label each trial's reference choice and the delivered line's actual reference:
a preferred fallback audition does not evaluate an own-reference production take.

For narration, choose a complete clean sample in the narrator's register. A
separate three-to-five-second narration fallback can serve a short rejected
line while ordinary dialogue keeps its conversational fallback.

### Rank clean samples

`scripts/cast.py neutral speaker_1 episode-01 episode-02 --out work/jobs/<slug>/scratch/neutral.json`
ranks complete, source-checked three-to-five-second phrases near four seconds.
It needs at least eight clean phrases for a speaker-relative baseline. Pitch,
pitch range, spectral balance, level, level range and a rough source-text rate
contribute separate distances; large outliers receive an extra penalty. An
optional `--benchmark work/jobs/<slug>/voices/approved.wav` compares candidates with a
listener-approved reference instead of treating the statistical center as the
desired performance. The report is a shortlist, not an emotion verdict.

A character with fewer than eight clean phrases so far (a new show's first
parts) can't be ranked. Choose the utterance yourself, check its bounds with
`cast.py voices spans` and its speaker in a frame, and add it with
`scripts/cast.py voices add speaker_1_fb episode-02 '[[18.2, 22.3]]' '<its words>'
--fallback-of speaker_1`: the same kind of entry (`register_of`, `register:
conversation`), written in one locked step. `cast.py voices check` then transcribes
it. Prefer an utterance near the character's usual pace: the `qa.py fit` pace
warning compares a reference with the character's lines.
That warning needs five directed lines of the character, so a fallback chosen
while casting, before any script is written, goes unmeasured: an angry or
excited line is easy to take for an ordinary one. Look for the warning in
the output of `qa.py check` when the first directed parts come in, before you mark
parts ready, and rebuild the fallback with `cast.py voices build <file> --replace`
from a row that `cast.py voices fallbacks` lists (only its lines re-render). A
fallback borrowed from an earlier episode can be off the pace of this one: add the
job's own, which the scripts use from their next `dub.py write` on. Never
build one from a line heard through a telephone or a wall: the effect would come
with every line that falls back to it.

After reviewing the source and complete phrase boundaries, add
`--pick episode-02:18.20:22.30 --key speaker_1_neutral4` to build a separate
reference. The tool verifies its transcript and speaker similarity before
adding the key. In the script, use
`"render": {"line_ref": true, "ref_prefix": false, "fallback_voices":
{"speaker_1": "speaker_1_neutral4"}}` alongside the other render settings.
Clean lines retain their own source audio and cache identity. Fallback takes
include the selected reference's fingerprint, so changing that reference
regenerates those takes and recomputes their pace. `qa.py fit --predict` likewise
estimates from the new reference instead of measuring an incompatible old take.
This fallback routing applies to the actor voice; the American voice keeps its
existing IndexTTS reference path.

### Check routing and pace

After rendering, run `scripts/cast.py register check episode-01 episode-02 --review 8`
to find changes of delivery that can pass a word check. Use a batch with a
range of performances. The tool compares each speaker's pitch, spectral
balance and level relative to that speaker's usual delivery. It needs at least
eight measured pairs per character. The largest differences in either
direction come first, with part times and the references recorded at render.
Finish rendering the latest script before interpreting the list. Background
noise, breaths and intentional changes of emphasis can all affect the scores.

When an outburst sounds calm, check which reference the take actually used.
For a rejected source line, try a complete, clean phrase by the same speaker
in a nearby moment with similar delivery. Audition it as a separate fallback
on the affected lines. Check for repeated intakes of breath, lost words and
changes in pace, then listen through the next speaker's entrance. Without
audio, compare the script, source activity, frames and take timings and leave
the choice on the listen list. A smaller measured shift alone cannot establish
which take sounds better.

Check pace independently of the acoustic ranking. A dense transcript in a short
reference can make the engine assign too little time to faithful translated
speech. Recover a clean own window first; for an unavoidable fallback, compare
another complete conversational phrase near the scene's usual pace. Keep its
reference consistent through the scene. Do not invent dialogue or repeated
words to fill a timing estimate. Inspect whether a long detected source span
includes laughter or another speaker, then check the actual take and both
handoffs before changing its text or pace.

Transcript agreement alone does not establish a useful acting reference. A
complete sentence followed by laughter can pass both the transcript and speaker
checks, yet condition a markedly different voice. Keep laughter outside the
reference where a clean, complete speech boundary permits it; otherwise compare
the same speaker's conversational fallback in context. Preserve deliberate
dramatic delivery rather than treating every expressive line as contamination.

## Review reference boundaries

Borrowed gaps and overflow budgets can carry an English take into an original
laugh even after the reference window is corrected. Check the actual take's end
and its audible tail against the original sound being protected.

New source checks save recognized word margins in `refs/source-review.json` (in the part's bulk folder).
`qa.py fit` and generation print a reference-review prompt when at least 0.8 seconds
and a quarter of the reference follow its last recognized word, with at least
0.35 seconds of audible energy after a 0.25-second alignment allowance. Quiet
window padding does not prompt a review. This adds no transcription pass and
does not trim, reject or reroute the reference. The
untranscribed tail may contain laughter, residual noise, crosstalk or speech the
recognizer missed; inspect it before deciding. Cached checks made before this
report existed have no timing evidence and produce no such prompt.
