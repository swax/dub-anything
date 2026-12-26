# Restore background sound

[Rendering](render.md) · [Compare levels](qa.md#compare-levels-in-the-finished-mix) · [Room tone](package.md#room-tone)

When the separator takes a nonverbal sound away with the speech, compare
the source, vocals and background before deciding to restore it. Choose
clean audio from that sound in the same scene. Check both ends for words,
other speakers, music already in the background and abrupt cuts. Add
`ambience` to the existing `render` object of the directed part.

```json
{"ambience":[{"start":10.3,"end":11.1,"source":14.2,"gain":0.7,"attack":0.05,"release":0.08}]}
```

Here the tool copies 0.8 seconds of the part's separated vocals, beginning
at 14.2 seconds, into the background at 10.3. Omit `source` to use the same
moment. Times are part seconds, gain is linear and defaults to 1. The
example shows the default fades. The repair fades at spoken window edges
and leaves pauses between lines alone. No automatic speech filtering is
applied to the donor.

Assembly [puts steady room tone back](package.md#room-tone) by itself. For another
sudden change in it, first listen to both separated stems.
When the vocals contain words throughout, look for clean background in a
nearby stretch of the same shot. Add `"stem":"bed"` and an explicit
`source` to borrow from the untouched background. The default is
`"stem":"vocals"`. Earlier repairs never feed later edits. Check for
repeated clinks or laughter and listen through the transition back to
the original between lines.

## A chant or song that stops under a line

A voice that chants, hums or sings behind the dialogue goes with the speech, so it
breaks off for the length of the line. `scripts/audio.py room <part>` marks such a
window `NOT STEADY`. Carry the sound on:

1. In `vocals.wav`, keep its own end up to where the speaker starts: an entry without `source`.
2. From there, copy an earlier or later phrase. Place it by the sound's own
   breaths, so that a breath falls where the original has one. A stretch that merely resembles the edges can
   put one in the middle of a note.
3. End on a held sound, and set `gain` between the levels on both sides of the window.

```json
{"ambience":[{"start":20.1,"end":20.4},{"start":20.45,"end":22.6,"source":13.7,"gain":0.6}]}
```

Compare spectrograms of the voices and the repaired background when you can't listen.

## Check a repair

Run `python scripts/audio.py ambience sample-01` after moving dialogue edges and
before marking the part ready. Listen to the before/after pairs in the
scratch WAV. For a sequence of sounds, add `--context 1.5` to include
1.5 seconds on either side of each repair. Overlapping previews play as
one continuous pair so you can judge the rhythm across edits. Add
`--scene` to hear the original mix between spoken lines in both halves
of the comparison. This helps catch a sound that stops abruptly when
dialogue begins or repeats when it ends. The preview approximates the
export fades using `audio_hq.wav` at the stem rate, before any retiming
or dubbed speech. Both options affect only the preview.
Invalid ranges, missed windows and clipping need a revised
edit. Both voice variants apply the approved edits during generation and
export, using a temporary background. The original stem is restored when
the command exits, including ordinary failures. Listen again in the mix.
If the process was killed during export, inspect the working stem and
`no_vocals.before-repair.wav` with the backend idle. Restore the original
by renaming the backup over the working stem before retrying.
