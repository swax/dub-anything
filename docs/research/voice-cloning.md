# Voice identity and performance

[Research index](README.md#findings) · [Comparison method](README.md#how-the-variants-were-compared)

<a id="finding-1"></a>
## 1. Voice likeness

**Likeness was not the gap.** Clones were identified as their own actor
about as reliably as the actor's original lines were.

<a id="finding-2"></a>
## 2. Delivery and intonation

**Delivery was.** With one reference per character, the takes' intensity
barely followed the originals. OmniVoice copies the delivery of its
reference, so every line got the reference's delivery. Calm/raised
references, each serving the lines nearest to it, helped the characters who had enough clean speech
for them, and only as far as two buckets can.

<a id="finding-4"></a>
## 4. Cleaner separation

**Cleaner separation cleans the clones.** References cut from Roformer
vocals gave takes with less noise between words and better estimated
quality than htdemucs references, with no change in delivery.

<a id="finding-5"></a>
## 5. IndexTTS emotion references

**IndexTTS 2.5 with an emotion reference acts best, but loses the actor.**
With each line's original as its emotion reference, it followed the actors'
delivery most closely of everything tried, on a scene with range; on a quiet
scene it had nothing to add. The reference also carries the actor's pacing:
without it the takes ran long and overflowed. But it speaks its own native
English instead of the actor's accent, its likeness is lower, and it is
several times slower. The listener found the actor's own accent more
authentic, so it stays an option (`--engine indextts2 --emo-alpha`), not the
default.

<a id="finding-6"></a>
## 6. Per-line references

**A per-line reference does most of that within OmniVoice.** Each line's
reference became the voice's clips followed by the actor's original of that
line. The takes followed the actor's delivery clearly better than with the
character's usual reference, most for characters the calm/raised references
hadn't helped, while keeping accent and likeness. The risk is leakage: a
window with another speaker in it, or cut mid-sound, produced gibberish on
every take. A check on each window (speech running past its end, Whisper
hearing something else, the voice nearer another character) now excludes
those. In overlapping dialogue it excludes many lines, which then keep the
character's reference.

**What this comparison did not establish:** the conditions were the shared
character reference alone versus that reference plus the current line. There
was no current-line-only condition, so the experiment did not isolate a
benefit from retaining the shared prefix. Its identity-stabilizing role was
a design assumption. A later listening comparison on clean Japanese source
speech favored using each original line alone; detailed evidence stays in
ignored `work/` notes. Very short but clean lines remain candidates for a
controlled prefix comparison. Crosstalk, clipped words and unusable source
audio justify a clean fallback reference, not appending a prefix to unsafe
audio. These observations do not establish one policy for every source
language or reference quality.

<a id="finding-8"></a>
## 8. Fill and references together

**Fill carries the timing, per-line references carry the delivery.** On a
new show, one part with range was rendered three ways from the same script:
plain, fill only, and fill with per-line references. Fill alone halved the
distance between the take's end and the actor's, as much as the full
default did. But its delivery followed the originals no better than the
plain dub: the rank correlation stayed near zero. Only per-line references
made it clearly positive. Likeness, estimated quality and accent were about
the same in all three. So the preference in finding 7 isn't timing alone, and
the listener confirmed it by ear: of the three, the one with per-line
references and fill sounded best. The plain variant also needed the old
chores: five lines overflowed at natural
pace and had to be reworded or widened, and re-rolls changed short takes'
lengths enough to overflow again. Fill absorbed all of that.

<a id="finding-13"></a>
## 13. American English conversion

**American English in the actor's voice takes conversion, not a tag.** On
two shows, an animated series and a live-action drama, one scene was
rendered five ways from the same script:
* the clones (the actor's accent);
* the clones with OmniVoice's `american accent` tag;
* IndexTTS, speaking native English with each line's original as its
  emotion reference;
* IndexTTS followed by one of two voice converters, Seed-VC and
  Chatterbox, which change only the timbre, towards the actor.

The tag changed nothing measurable: the reference carries the actor's
accent, and with per-line references it always does. IndexTTS came out
native (Whisper was about 0.97 sure it was English, against 0.5–0.6 for the
clones) and followed the delivery at least as well as the clones, but it
was the least like the actors. Conversion won likeness back while keeping
most of the accent. On the animated series it went past the clones; on the
drama it recovered about half the gap. Its costs:
* Part of the intonation is re-generated, a little lower in pitch.
* IndexTTS's takes end short of the actor more often, so timing is looser
  than with the clones.

Chatterbox (MIT) kept the sound quality closer to the clones'. Seed-VC
(GPL) kept slightly more likeness, but it made shouted lines hoarse, and its
pitch-preserving model gained no likeness at all. A longer, pooled target
of the actor's speech didn't help either converter. OpenVoice made voices
less like the actors. Some characters converted better than others, so the
genre result is a tendency, not a rule. The listener kept the clones for
the drama and chose conversion (Chatterbox) for the animation. It is now
the `"american"` voice.

<a id="finding-14"></a>
## 14. Short gaps in fast dialogue

**Most fallbacks in fast dialogue are a pause too short to see.** A line
keeps its own reference only when its window ends in a pause. On one
show's cache of window checks, 50 of 58 fallbacks were speech running on
past the window's end, and only 8 were Whisper hearing something else
(reading both sides as kana would have saved 4 of those). In a quick
family argument, 13 of 44 windows ran on. At 6 of them the voice still
dipped 20–32 dB below the line's level within 0.15 s of the end, too
briefly for speech detection's 50 ms pauses; at the rest it dipped only
5–18 dB, a real overlap. Cutting each reference at such a dip (`dips`)
and moving touching windows onto it gave 5 of the 13 their own reference.
On the earlier show's run-on ends the dip was always deep (37–70 dB): the
window had cut the actor's own tail, and the pause followed it.
Over a whole feature film, `dips` gave 61 of about 1,190 lines their own
reference (5%). In a blind A/B of all 61 against the takes the old rule
makes (the character's reference), the listener heard them as close, with
a preference that went either way line by line. The rule stays: it costs
nothing and keeps those lines on the actor's delivery, but on its own it
isn't an audible gain.

<a id="finding-26"></a>
## 26. Comparing speech engines

**Compare a new engine against fresh controlled takes.** The private
Qwen3-TTS comparison preserves first outcomes alongside fresh OmniVoice takes
using identical words and Japanese references. Numeric seeds do not mean
equivalent randomness across engines, and native pacing differs. Keep word
recognition, timing, signal levels, listener preference and generation costs
separate. A later production reference or wording change is a separate
context, not an improvement to the frozen comparison. The alternate engine
remains experimental while listening feedback is pending.

<a id="finding-31"></a>
## 31. Windows Whisper mishears

**A second recognizer can vouch for a window.** In one film of about 780
lines, 67 fell back to the character's clip only because Whisper heard
other words in their windows, most of them under two seconds long.
ReazonSpeech or SenseVoice had heard 37 of those lines right when the parts
were drafted. A paired trial made three takes of each from its own window and
three from the fallback, same English and settings. Both said the words about
equally often (97% against 93% of takes; per line, 32 equal, 3 better and
2 worse). The takes from the actor's window kept closer to the line's pitch
(a median 1.9 semitones off, against 3.3) and sounded more like the line, but
less like the character's voice overall, as every short window does. One in ten
came out half an octave off, which QA's pitch check catches. So a window
a second recognizer heard right now counts as clean. The 29 nobody
heard right stay on the fallback: only 57% of their own-window takes
came out nearest the right character, against 76% of the vouched ones.
Decisions already in `refs/clean.json` stay as they are.

<a id="finding-32"></a>
## 32. The voice's clips before a short window

**A shared prefix buys likeness on short lines and costs delivery.** On 59
clean windows under two seconds in the same film, takes from the voice's
clips followed by the window measured as close to the character as the
fallback's (0.55 and 0.56, against 0.37 from the window alone, where the
actor's own lines score 0.51). They lay between the two in pitch and in
likeness to the line itself. They also misread 8% of the lines, as the
fallback did, where the windows alone misread none; those lines' English had
already been settled on takes from their windows, which favors them. A
listener preferred source-only references before (finding 6), so the default
stays; whether short lines are the exception is for the ear to decide.
