# Voice modes

[Rendering](render.md) · [References](references.md) · [Models and installation](../setup/models.md)

**Voice** (the `render` block's `"voice"`, or `--voice`) is how the English
sounds. Use the actor's native accent by default; use American English or both
when the user requests it.

- `"actor"` (the default): OmniVoice clones each actor, so the English carries
  the actor's accent. Timing is tightest and the sound cleanest, and per-line
  references give each take the actor's delivery.
- `"american"`: IndexTTS 2.5 speaks native American English, following each
  line's original as an emotion reference (below), and `audio.py convert` then converts
  every take to the actor's timbre with Chatterbox's voice converter.
  `generate` does both. Fill judges timing on IndexTTS's own takes (kept as
  `src_en_<id>.wav` in the job); once the timing has settled, the new takes
  are converted and the part re-mixed. Fill is exact here: speed reaches
  IndexTTS as its duration factor, which stretches a take without changing
  its pitch, and each take keeps its seed, so a re-timed take is the same
  performance and one pass lands it on the actor (with the pinned fork). It
  is slower (about 5 s a line, plus conversion), and conversion re-generates
  some of the intonation, a little lower in pitch. Per-line references don't
  apply.

When requested, `scripts/dub_anything.py new --voices both` renders
every part in each voice and delivers both tracks, the actor's playing by
default. In trials, `"american"` came out closer to the actors than the clones on an
animated series. On a live-action drama it stayed less like the actors than the
clones, and conversion cost some of the native accent. Record the choice in
the job's `NOTES.md`; the job and each part's `render` block keep it, so later parts
follow it and approved parts don't change. Two things that look like options
aren't. OmniVoice's `american accent` instruct tag doesn't change the accent
while the reference carries the actor's, which per-line references always do.
IndexTTS without the conversion speaks American English but doesn't sound like
the actors.

`--engine indextts2 --emo-alpha 0.9` alone renders with IndexTTS 2.5 instead of
OmniVoice, without the conversion. Each line gets the actor's own line from the separated
vocals as an emotion reference, and the voice still comes from `voices.json`.
The engine is VoiceStudio's global setting: `dub.py` switches it for the render
and switches back afterwards. It needs the pinned fork, which adds the
per-line reference, and it's slow, about 8 s a line against OmniVoice's 1 s.
The reference carries the actor's pacing as well as their delivery: without
it, IndexTTS runs well past the actor and overflows many windows. On a scene
with a wide emotional range, its takes followed the actors' delivery more
closely than any OmniVoice approach. On a quiet scene there was little to
follow and no gain. The costs are likeness, which is lower than OmniVoice's,
and the accent. OmniVoice keeps the actor's accent from the reference, while
IndexTTS speaks its own native English. Whisper's language confidence on the
takes measures this cheaply: clones of non-native actors score well below
native speech. A listener may find the actor's own accent more authentic, so
render it as a separate job and compare by ear.

How these were chosen, and what else was tried, is in
[the voice experiments](../research/voice-cloning.md).
