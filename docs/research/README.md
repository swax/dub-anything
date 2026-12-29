# Research notes: making the clone act like the actor

What was measured and tried to get from "the right voice saying the right words"
to "the actor's performance, in English", and why the pipeline now works as it
does. The trials used the Japanese→English dramas and travel shows this toolkit
was built on. Their content and exact numbers stay in the local `work/NOTES.md`.

[Comparison method](#how-the-variants-were-compared) · [Current defaults](#what-the-pipeline-does-now) · [Open questions](#open-questions)

## Findings

The original finding numbers also identify experiments in the language notes and source code.

### [Voice identity and performance](voice-cloning.md)

- [1. Voice likeness](voice-cloning.md#finding-1)
- [2. Delivery and intonation](voice-cloning.md#finding-2)
- [4. Cleaner separation](voice-cloning.md#finding-4)
- [5. IndexTTS emotion references](voice-cloning.md#finding-5)
- [6. Per-line references](voice-cloning.md#finding-6)
- [8. Fill and references together](voice-cloning.md#finding-8)
- [13. American English conversion](voice-cloning.md#finding-13)
- [14. Short gaps in fast dialogue](voice-cloning.md#finding-14)
- [26. Comparing speech engines](voice-cloning.md#finding-26)
- [31. Windows Whisper mishears](voice-cloning.md#finding-31)
- [32. The voice's clips before a short window](voice-cloning.md#finding-32)

### [Timing and pace](timing.md)

- [3. Timing against the actor](timing.md#finding-3)
- [7. Filling the actor’s time](timing.md#finding-7)
- [9. Predicting OmniVoice duration](timing.md#finding-9)
- [10. Window boundaries](timing.md#finding-10)
- [11. Predicting speed](timing.md#finding-11)
- [15. IndexTTS speed control](timing.md#finding-15)
- [25. Internal pauses](timing.md#finding-25)
- [27. Quiet references](timing.md#finding-27)

### [Language pairs](languages.md)

- [16. English to Japanese](languages.md#finding-16)
- [17. Spanish to English](languages.md#finding-17)
- [18. English to Spanish](languages.md#finding-18)
- [19. Korean to English](languages.md#finding-19)
- [20. Mandarin to English](languages.md#finding-20)
- [21. English to Cantonese](languages.md#finding-21)
- [29. French to English](languages.md#finding-29)

### [Transcription, QA and controlled trials](quality.md)

- [12. Burned-in captions](quality.md#finding-12)
- [22. When to stop rerolling](quality.md#finding-22)
- [23. Short-line candidates](quality.md#finding-23)
- [24. Observing QA decisions](quality.md#finding-24)
- [28. Sharing separated stems](quality.md#finding-28)
- [30. Takes in somebody else's pitch](quality.md#finding-30)
- [33. Speech that no line covers](quality.md#finding-33)
- [34. The sound of the room under a line](quality.md#finding-34)

## How the variants were compared

Each idea became a **variant**: the same part rendered with the same script
(identical English), in a separate VoiceStudio job, so approved takes never
moved. Every variant got the same treatment: overflowing lines re-rolled, then
a small overflow allowance if needed, then `qa.py lines` re-rolls. Variants were
rendered twice where it mattered, because two renders of the same settings
differ. A listener then compared the parts by ear, and their verdict decided.

A change that touches only some lines is easier to judge line by line. A new
VoiceStudio job synthesizes every line on its first render, even with the
takes copied in, so the variant's other lines differ too. Splice instead:
give the variant the part's stems, render it, then cut each changed line's
window (plus the 0.3 s a take may run on) from the variant into the delivered
mix. Inside a window only that line's take plays over the shared bed, so
everything else in the clip stays as delivered. Outside the windows, two such
mixes matched to within codec noise. Present each pair blind, with the
original to compare against.

The instruments, all run against the actor's own original line
(`eval/score.py` for delivery, likeness, quality and accent; `eval/timing.py`
for timing):

| What | How |
|---|---|
| Delivery | Per line: pitch (semitones), vocal effort (spectral tilt, 1–4 kHz against 0.1–1 kHz) and loudness, combined relative to that actor's own lines (the measure from `cast.py register`). Rank correlation between each take and its original, per character. |
| Likeness | WeSpeaker similarity of each take to the actor's own lines, and whether the nearest actor is the right one. |
| Timing | The actor's last sound in each window (Silero VAD on the separated vocals) against where the take ends. "Dead air": the actor still talking after the English stopped. "Overrun": the reverse. |
| Quality | torchaudio's SQUIM (reference-free PESQ and SI-SDR estimates), and the level of the quietest frames inside the speech (noise between words). |
| Accent | Whisper's confidence that a take is English (native speech scores near 1; a clone carrying the actor's accent scores well below), plus an English-accent classifier. |
| Intelligibility | `qa.py lines`. |

Pick test material with range. The first trial scene was quiet, so every
variant followed the actor about equally and the test showed little. A scene
whose delivery swings from murmurs to shouts separated the variants clearly.
The arousal measure from `cast.py register` finds such scenes: take the spread of the
originals per part.

## What the pipeline does now

`dub.py generate` renders new parts with per-line references, fill and `dips` by
default, recorded in each script's `render` block (see
[directing/render.md](../directing/render.md#4-render)). `qa.py fit` predicts each line's length with
OmniVoice's own rule before the first render. It flags `SHORT?` lines for review
of omitted meaning, source pauses and quiet-reference estimation. The director
checks a measured take before expanding an already complete translation.
Lines that can't use their own original fall back to a [conversational reference](../directing/references.md#choose-a-conversational-fallback)
of the same character. A show can instead take the `"american"` voice: IndexTTS with the
emotion reference and fill, then `audio.py convert` converts each settled take to the
actor's timbre. Fill re-times its seeded takes exactly through IndexTTS's
duration factor, `qa.py fit` predicts their length from the English and the
actor's speech, and `qa.py lines` converts a take again when only the
conversion garbled it. A part dubbed from English into Japanese renders
without per-line references (finding 16), and `qa.py lines` compares its takes by
their reading in kana. One dubbed from Spanish into English keeps them
(finding 17), and so does one dubbed from English into Spanish (finding 18),
whose takes `qa.py lines` compares word by word without accents, and one dubbed
from Korean into English (finding 19), Chinese into English (finding 20) and
French into English (finding 29).
English into Cantonese keeps them too (finding 21), with pronunciation review
still needed in either mode. `qa.py lines` hears each take once and gives a
flagged line one fresh take before settling it for the director (finding 22).
A take far from its actor's pitch counts as flagged (finding 30).
Assembly puts the sound of the room back under lines whose background has
lost it (finding 34).

## Open questions

- **A native Japanese or Spanish voice.** Dubbing into Japanese or Spanish,
  every clone keeps its actor's English accent; the counterpart of the
  `"american"` voice would be an engine that speaks the language natively
  (CosyVoice 3 is in VoiceStudio's catalogue, not installed here; IndexTTS
  speaks only English and Chinese) converted to the actor's timbre.

- **Steadier short takes.** Most fill passes, overflows and re-rolls come
  from lines under about 1.5 s, whose takes vary most from roll to roll (see
  finding 11). Rendering several takes of a short line and keeping the one
  that fits is now available as an optional measured workflow (finding 23).
  Blind follow-up has not justified a default change. Distinguishing real speech
  failures from recognition disagreements, and preserving performances the
  listener prefers, remain open.
- **Pauses inside a line.** Fill aligns where a line ends. Separate complete
  phrases can preserve a deliberate beat, but need actual slot and handoff checks
  (finding 25). The controlled listening comparison is pending; automatic
  phrase-level planning remains open.
- **Coverage of per-line references.** Snapping windows to pauses helps. Long
  lines hit OmniVoice's 20 s reference limit next to the voice's clips; using
  fewer clips needs a transcript per clip. The window check compares
  Japanese by its reading and asks the second recognizers before it rejects a
  window (finding 31), but it only catches gross mismatches.
- **Short windows.** A take from a window under two seconds follows the line but
  sounds less like the character. Putting the voice's clips in front reverses
  that (finding 32); which one sounds better in a scene needs a listener.
- **A Japanese recogniser for captions.** `media.py subs` reads captions with
  a PaddleOCR model for Chinese that also reads kana. It confuses a kana with its
  katakana twin and garbles the odd rare kanji. A recogniser trained on
  Japanese (manga-ocr, say) run on the caption boxes might read them cleanly.
- **Conversion that keeps the intonation.** Chatterbox and Seed-VC re-generate
  part of the pitch contour; Seed-VC's pitch-preserving model kept it but won
  no likeness. A converter that does both would give the `"american"` voice
  the delivery IndexTTS had before conversion.
