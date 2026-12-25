# Language pairs

[Research index](README.md#findings) · [Comparison method](README.md#how-the-variants-were-compared)

<a id="finding-16"></a>
## 16. English to Japanese

**Into Japanese, the per-line reference carries the English accent.** A
live-action sketch was dubbed from English into Japanese (32 lines, three
clones) twice from the same script, with per-line references and
without. Whisper's confidence that a take is Japanese held at 0.99 for the
narrator either way, but the most expressive and most strongly accented
actor's takes fell from a median 0.96 without her own English original in
the reference to 0.53 with it, half of them under 0.5. Without per-line
references the takes followed the actors' arousal more closely, not less
(rank correlation 0.84 against 0.58), matched their voices as well
(WeSpeaker 0.53 against 0.52) and ended as near the actor (median 0.06
against 0.05 s). The first QA check flagged none of them against three
with per-line references. Dubbing into Japanese now leaves per-line
references off (`PAIRS` in `scripts/dubbing/languages/`). One sketch is little to go on:
it awaits a listener, and a calmer show could come out the other way.
OmniVoice's length rule held for Japanese takes as it did for English:
with each take's reference and speed, a median error of +0.02 s, 84%
within 0.2 s and 97% within 0.4 s.

<a id="finding-17"></a>
## 17. Spanish to English

**From Spanish, the per-line reference helps, as from Japanese.** The
first ten minutes of a telenovela (three parts, 116 lines, seven clones,
fast dialogue) were rendered twice from the same scripts, with per-line
references and without. With them the takes followed the actors' arousal
and effort more closely (rank correlation 0.46 and 0.44 against 0.36 and
0.26), matched their voices a little better (WeSpeaker 0.54 against
0.52) and sounded a little cleaner (SQUIM PESQ 2.20 against 2.15, SDR
11.9 against 11.1 dB). Whisper's confidence that the takes were English
hardly moved (0.78 against 0.80): the Spanish original didn't carry a
heavier accent into the English, as the English one did into Japanese
(finding 16). Both ended as near the actor (0.11 s on average), and
without per-line references two lines overflowed their windows at fill's
fastest speed. So Spanish → English keeps them on. OmniVoice's length
rule held here too: with each take's reference and speed, a median error
of +0.02 s, 77% within 0.2 s and 91% within 0.4 s.

<a id="finding-18"></a>
## 18. English to Spanish

**Into Spanish, the per-line reference helps too.** A live-action sketch
was dubbed from English into Spanish (31 lines, four clones) twice from the
same script, with per-line references and without. Unlike into Japanese
(finding 16), the English original in the reference cost the Spanish
nothing: Whisper's confidence that the takes were Spanish was 0.60 with
it and 0.61 without, low either way as the clones keep their actors'
English accent. With it the takes followed the actors' pitch far more
closely (rank correlation 0.40 against -0.05; arousal and effort were
level, near zero and 0.2 on 24 scored lines), matched their voices as
well (WeSpeaker 0.58 against 0.57), sounded cleaner (SQUIM PESQ 2.46
against 2.28, SDR 14.4 against 12.2 dB) and passed the first QA check
without a flag, against two (one line heard half in English). Without it
the takes ended a little nearer the actor (median 0.10 against 0.14 s)
and fewer needed fill's fastest speed (5 against 8). So English →
Spanish keeps them on. OmniVoice's length rule held, better with them:
with each take's reference and speed, a median error of +0.06 s, 71%
within 0.2 s and all within 0.4 s (without them +0.14 s, 45% and 84%).
One sketch is little to go on; it awaits a listener.

<a id="finding-19"></a>
## 19. Korean to English

**From Korean, the per-line reference helps too.** The first 12 minutes
of a live-action drama (four parts, 107 lines, five clones: narration, a
formal hearing, quick banter, a meeting) were rendered twice from the same scripts, with per-line references and
without. With them the takes followed the actors' arousal, pitch and
effort far more closely (rank correlation 0.40, 0.47 and 0.43 against
0.01, -0.01 and 0.20), a wider gap than from Spanish (finding 17), most
for one character (arousal 0.80 against 0.17). They matched
the actors' voices a little better (WeSpeaker 0.54 against 0.52), and
Whisper's confidence that the takes were English didn't move (0.58
against 0.59): the Korean original carried no heavier accent into the
English. Estimated quality (SQUIM PESQ 2.73 against 2.77, SDR 17.0 against
17.2 dB) and timing (mean distance from the actor's end 0.13 against
0.12 s; eight takes more than 0.25 s off against ten) were level, and 103
of the 107 lines kept their own reference. The first QA check
flagged 6 lines against 4, setting aside four flags that came from
problems fixed before the second variant rendered. So Korean → English
keeps them on. OmniVoice's length rule held: with each take's reference
and speed, a median error of +0.00 s, 70% within 0.2 s and 93% within
0.4 s (without them -0.01 s, 75% and 94%). It awaits a listener.

<a id="finding-20"></a>
## 20. Mandarin to English

**Chinese (Mandarin) → English: keep per-line references.** A short sample
exercised preparation, Chinese transcription and independent recognition,
casting, English cloning, fitting, per-line QA, assembly and verified
delivery. The same script rendered without per-line references also passed
English QA, but keeping them improved measured voice likeness and timing
without weakening recognition of the English. OmniVoice's length estimates
held for the pair. The sample had too little speech per character for the
acting correlations used in the earlier comparisons, so it establishes a
working pipeline and a starting default, not an acting verdict. The actor
voice was exercised; other Chinese varieties and the American voice await
tests. Source-specific measurements and listening notes stay in ignored
`work/` files. It awaits a listener.

<a id="finding-21"></a>
## 21. English to Cantonese

**English → Cantonese: references help delivery, but speech needs review.**
A short Windows sample completed the actor-voice pipeline in both reference
modes, including independent recognition, separation, signs, fitting,
rerolls, assembly and verified delivery. Per-line references followed the
actors' pitch and intensity more closely, with slightly better measured
likeness and similar timing. Without them, reference-free audio-quality
estimates were better. Both variants still produced mispronounced words
and English-like phonetics, especially on names and short stylized lines;
an independent recognizer confirmed problems that spelling normalization
could not explain. Whisper generally detected Chinese rather than
Cantonese in both, so its Cantonese language-ID probability alone does not
establish fluency. Keep per-line references as the starting default and
compare by ear. Length estimates were useful, but rerolls still required
a shorter reply and a wider closing pause. Source-specific measurements
and listening notes stay in ignored `work/` files. It awaits a listener.

<a id="finding-29"></a>
## 29. French to English

**From French, the per-line reference helps, as from Spanish and Korean.**
Three consecutive parts of a feature film, about 150 lines shared by five
speakers from a small child to a grandparent, were rendered twice from the same
scripts, with per-line references (each line's original alone, no shared
prefix) and without. With them the takes followed the actors' arousal, pitch and
effort about as closely as in finding 19. Without them they hardly followed at
all, and the gap held for every speaker. Whisper was a little surer, not less,
that the takes were English, so the French original carried no heavier accent
into them. Estimated quality came out slightly better and measured likeness
slightly lower. Timing was level, but fewer takes ended late, and the first QA
check flagged fewer lines. So French → English keeps them on. One line in five
lost its own reference, most of them short replies and shouts: [the French
notes](../languages/fr.md) say what to do about those. OmniVoice's length rule
held, with takes running a few hundredths of a second past it and nine in ten
within 0.4 s. Only the actor voice was exercised. Source-specific measurements
stay in ignored `work/` files. It awaits a listener.
