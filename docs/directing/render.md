# Render

Part of [directing a dub](README.md): read its file formats and workflow overview first.

## 4. Render

Use [voice modes](voice-modes.md) to choose an engine and accent.
Set up [per-line references](references.md) before generating dialogue.
The [short-take experiment](shorttakes.md) is optional.

For a new recurring speaker, [audition the fallback](references.md#audition-the-fallback)
before the first production render. For missing nonverbal sounds, see
[restore background sound](ambience.md).

```powershell
& $py scripts\dub.py generate episode-01 --match-level
```

### First pass and failed takes

For repeated take or timing repairs that do not yet need a new video, add
`--no-export`. This still generates takes and the backend mix. Run once without
that flag before reviewing the finished part, assembling or delivering: the
previous MP4 and subtitles remain stale until a fresh export. Each export
creates another timestamped video under the VoiceStudio job's `exports/`, even
when the downloaded part MP4 is overwritten. Include those backend copies in
the job's eventual storage cleanup.

When the first render fails its timing check before any takes are published,
the backend's reported line still needs revision. There is no current take to
measure or re-time. The runner blocks on that line without an unchanged retry;
shorten its text or adjust a justified window, then run again.

If a line overflows, VoiceStudio stops at the first one. `dub.py` then prints
every line that doesn't fit, using VoiceStudio's exact rule: the whole clip
against the window, plus up to 0.25 s of the following gap, plus the 0.3 s
overflow budget. Fix them all in one pass. `qa.py fit` prints the same table
anytime. `generate` also warns about lines ending in "…", which tend to swallow
their last word.

### Check boundaries and reuse

The following gap is measured against the next dubbed line. When retained
original speech starts sooner (including a `captions` entry), check the actual
take's end against that start; the allowed overflow does not prove that the
reply stays clear. These lengths include trimmed edge silence. For a small
nominal crossing, inspect the generated speech end and the next original
voice's actual onset before rewriting; put any remaining uncertain handoff
on the listen list.

Account for the backend's leading-silence trim when placing raw take timestamps.
For retained speech, compare the source and actual export at the onset itself.
A correlation check that excludes a generous cloned-audio mask cannot establish
that the excluded beginning survived. Conversely, quiet padding can cross a
nominal boundary while the actual reply remains intact; check the waveform
before requesting another take.

Some OmniVoice takes open with a breath or click just above the level the
backend trims at, followed by up to a second of silence. `generate` silences
that start before it measures and mixes the take, prints each line it brought
forward, and leaves soft first words alone. When a rendered line still starts
well after the actor, compare the take's first sounds with its words.

Check the next generated English voice's onset too. A take can fit the overflow
budget yet collide with the next English line. Compare both speech boundaries
with the original exchange: shorten the outgoing line if the dub turns a
source pause into overlapping speech. A source interruption can be kept as a
directing choice.

After a successful render, unchanged published takes are reused; changing timing
or level alone is a quick re-mix. New takes from a failed or cancelled render
are not published. The integrated fork keeps upstream's atomic publication
safeguard, so the former patch's reuse of a failed first render's new takes is
retired. Resolve predicted overflows before starting the first render.

A clone can take longer than a very brief source reaction even for two words.
Group adjacent fragments by the same speaker when they form one turn and no
other voice is inside the combined window. This gives the performance room
without widening it across somebody else's reply.

### Match level and processing

`--match-level` sets each line's gain from the original actor's level. How loud a
take came out is chance (about 2 dB either way) and is undone in full. How far
the line lies from the actors' typical level counts by half, so whispers stay
quieter than shouts and can still be heard. Without it, dialogue comes out about
10 dB louder than the film mix.

The gain also makes up for what the mix takes off. VoiceStudio copies its mono speech
track into both channels with ffmpeg's own step for that, which costs 3 dB, and gives
0.8 dB back. Until the gains allowed for it, every dub's dialogue was 2.2 dB below the
actors. `qa.py mix` and `qa.py hearings --levels` print the typical line's difference:
more than about 1 dB over a whole film means something in the chain changed. No gain
lifts a take's peak over full scale, where that track would clip it.

When several distant lines all hit the automatic minimum gain of 0.05,
listen for an abrupt entrance where the original voice rose gradually.
With `--match-level`, a line's optional `"attenuate_db": 6` reduces that
line by a further 6 dB after matching. Start with the measured change in
level across the scene, then listen to the mixed result with the picture.
Use nonnegative decibels. The setting affects the mix and leaves the cached
speech intact. The log reports the actual gain after limiting and adjustment.

When testing a different gain rule, keep the take and background fixed and
listen in context at the same playback volume. Compare the active speech
levels as well as RMS over the whole source window and take. A long pause in
one language can make the two measurements suggest opposite changes. Check
peaks after adding the background and listen across both neighboring lines
before changing a gain. A quiet gap can also be a missing breath or room
sound. Raising the whole line will leave that gap in place.

`--steps` defaults to 32, OmniVoice's quality preset; VoiceStudio's own default
is 16. `--effect` picks the voice processing. The default is `broadcast`;
compare alternatives on your source. `dub.py` records what each line was made
with (`<part>/rendered.json`), so changing steps, effect or instruct
re-synthesizes exactly the affected lines.

### Fill and speed prediction

Check [the source reference](references.md) before diagnosing a timing problem.

**Fill** (`fill`). After a successful baseline render, `generate` finds each actor's
last sound in the window (Silero VAD on the vocals). It then re-renders every
take ending more than 0.25 s away from it, at the OmniVoice speed that lands it
there, within 0.8–1.25. OmniVoice sets the take's length from the speed;
nothing is time-stretched. With published takes to measure, two passes usually
converge. Fill only aligns where a line ends, not pauses inside it. For a
meaningful internal beat, direct separate complete phrases at the source's
phrase starts, keeping their own clean source references where enabled.
Check every generated phrase and its following onset: segmentation alone
does not make a take fit. Preserve complete words and nonverbal responses;
do not cut a word or add meaning to manufacture a pause. The engine's prompt
and output silence processing can shorten gaps, so supplying the original
recording does not guarantee the same pauses in English.

A `SHORT?` prediction is evidence to review, not proof of undertranslation.
Very quiet references are a particular hazard: OmniVoice raises their level
before silence removal, while the empirical duration predictor omits that
gain. The two preparations can retain quite different amounts of speech.
Check source words, pauses and a measured take before expanding a complete
translation or replacing a clean reference. Applying the gain to every
prediction has not established a general improvement; keep actual fit and
protected onsets as the delivery gates. The first render does allow for it:
a line with a quiet reference starts fast enough to fit even at the gained
estimate plus 0.3 s, because one overflowing first take publishes nothing for the
whole part, and fill re-times the take afterwards. A first take that still runs
past its room is asked for again at the pace its measured length calls for, up to
twice a line and for at most four lines. One a hair too long at 1.25 already gets
another roll at that pace, since takes of one line differ by a few tenths of a second.
When a take stays too long, or runs more than 0.2 s past its room even at 1.25, the part
stops ("backend rejected timing", `BLOCKED`); shorten the line faithfully, and
note that its reference was probably quiet or slowly spoken.

A matching controlled audition can supply an actual duration before the
whole part renders. Use that evidence when the predictor is clearly wrong,
keeping the engine, wording, reference and generation settings in view.
Shorten an overlong translation faithfully or choose a justified pace; leave
the earlier trial and its failed fit unchanged. Another engine's duration
does not establish how this engine will fit.

For lines stuck at 0.8, check whether the English omits meaning or needs a
more natural full expression before writing fuller text; do not pad a
complete translation to satisfy `SHORT`. Listen to slowed lines for drawl. A take asked
for at 0.8 often isn't slower at all: OmniVoice says the words at its own
pace and leaves the extra time silent, and the silence is trimmed. A complete
translation may legitimately leave a source pause; expand it only when the
meaning or natural phrasing calls for more. With a published baseline, fill also absorbs most natural-pace
overflows, which otherwise stop the render and each need a reword or a wider
window. A take that still overflows at 1.25 gets a fresh take on the next
pass, since takes of one line differ by a few tenths of a second. If it
overflows after the last pass, `generate` stops and lists it. In the
integrated backend, an unsuccessful pass leaves the last published takes
intact. `qa.py fit` can therefore show those older takes fitting even when the
rejected pass overflowed. For an automatic OmniVoice pace adjustment, the
client can reuse the published pace when the reference and other settings
still match and the take fits the current room. It resubmits the mix for
backend validation. If different rejected adjustments consume every fill
pass, one final assembly can reuse the complete published set, with no
synthesis, only when every take still matches its requested conditioning
and quality and fits its current room. That assembly must itself succeed;
a failed attempt is never an exportable success. Explicit paces and forced regenerations are never
replaced with an older cached success. If recovery is unavailable, use the
reported line number to revise its text or checked window. After reviewing a
fitting natural take, `"speed": 1.0` can keep its pace fixed for later passes.
In the `"american"` voice a slowed take really is slower (see [voice modes](voice-modes.md)), so there
fill can make up for English somewhat short of the actor.

A requested word re-roll must publish fresh audio before a cached assembly can
finish it. If another line's automatic pace change is rejected, that unrelated
line may keep its fitting published pace while the requested word re-roll
stays due on the next pass. This preserves the good take without silently
cancelling the requested repair. A re-roll that itself runs past its room is
rolled up to twice more, at the pace its measured length calls for, before the
part stops.
`"predict_speed": true` in the `render` block (or `--predict-speed`) renders
each new line at the speed predicted by `qa.py fit` instead of at
natural pace first. A prediction can speed up a new take, but slowing waits
until a published take supplies its measured length. Use it for a new part when its natural-rate takes may
overflow: atomic publication leaves no new takes for fill to measure after
a failed first pass. With no published baseline, fill repeats the pass only for
the line the backend measured, as above, and otherwise stops at that failure.
The earlier comparison halved re-renders with similar
timing (see [timing experiments](../research/timing.md)); it remains an explicit render option.
With it on, a take nobody has measured also starts with a margin for a wrong
estimate: when the line would overflow its room if it ran as long as such
estimates have been wrong (0.4 s, or half again for a line estimated under
1.3 s), it starts at the speed that keeps it inside, up to fill's fastest,
whether or not the actor's end is known. In one episode three first renders
were lost to overflows of 0.03–0.15 s on two- to four-word lines whose
estimates fit; with the margin the remaining parts rendered first time. The
fill passes then re-time each published take against the actor as usual, so
a line started faster than it needed comes back to the actor's pace.

`--no-line-ref` and `--no-fill` (or `--line-ref`, `--fill`, `--predict-speed`)
override the script for one run, e.g. for an A/B job. Both change takes, so try them on a copy of an
approved part rather than on the part itself.

After generation, [verify the takes and compare both mixes](qa.md).
