"""Compare each generated clip's speech length with its script window,
and with how long the actor actually speaks in it.

Usage: scripts/qa.py fit <name> [--only-flags]   (reads <part>/script.json and the job's seg_<lang>_L*.wav)
Lines not rendered yet get an estimate (~): the length OmniVoice itself will give
them, computed with its own rule from the reference the render will use (the
line's own original, or the voice's clips for the lines listed as falling back).
A part in the "american" voice is estimated with IndexTTS's length instead, from
the English and how long the actor speaks in the window (lengths.indextts_length).
No render is needed, so it works for a new show's first part. --voice american
estimates the director's script in the American voice (each line's "text_us",
if it has one) before that voice renders it. They're flagged
"OVER?" or "risk", to fix before rendering. "SHORT" / "SHORT?" marks English that
ends well before the actor stops: review omitted meaning, source pauses and
quiet-reference estimation before writing fuller text. Do not invent padding;
check the actual take after rendering. `dub.py generate` prints the same table
for the failing lines when a line overflows.
It first warns about any voice whose reference is much faster or slower than
its speaker's lines, or higher or lower: lines on that reference inherit its pace
and its pitch (OmniVoice only).

A part to subtitle (prepped with --subtitles-only), or any part with --read,
gets its subtitles' reading speed instead (subtitles.rows): each line's
characters a second over the time it shows once timed for reading, flagged
FAST (cut words, or merge it with a neighbour), LONG (more than two lines:
split it at a pause) and SPLIT? (spoken for longer than a subtitle should stay).
Its "captions" are listed after its lines (C00...).

qa.py check runs this with the part's other pre-render checks, printing only the flags.
"""

import argparse
import statistics

from dubbing import core
from dubbing.casting.references import fallback_voice
from dubbing.casting.voicecast import load_voices, voice_clips
from dubbing.core import load_json, part_dir, said, script_files
from dubbing.qa import take_pitch
from dubbing.rendering import lengths
from dubbing.subtitles import reading as subtitles


def reading_rows(name):
    """The subtitles' reading-speed rows, each with its tag (L00 for a line, C00 for a caption)."""
    script = load_json(part_dir(name) / "script.json")
    lines, captions = script["lines"], script.get("captions", [])
    rows = subtitles.rows(lines + captions, core.langs(name)[1])
    for row in rows:
        row["tag"] = f"L{row['i']:02d}" if row["i"] < len(lines) else f"C{row['i'] - len(lines):02d}"
    return rows


def reading_text(row):
    text = row["text"].replace("\n", " / ")
    return (
        f"{row['tag']} {row['start']:7.2f}-{row['end']:7.2f} shown to {row['shown']:7.2f}  "
        f"{row['cps']:4.1f}/s {row['flag']:11s} {text}"
    )


def references_used(script, voices):
    """{the voice whose clips a line falls back to: the voices of those lines} in a part."""
    used = {}
    for line in script["lines"]:
        selected = fallback_voice(line, script.get("render", {}), voices)
        used.setdefault(selected, set()).add(line["voice"])
    return used


def pitch_warnings(name, tolerance=4.0, other=7.0):
    """[(whether it must be fixed, what to say)]. A take is as high as its reference. An
    excited clip (a sales pitch, a scolding) makes every short line that falls back to it
    come out as somebody else's. One as far as `other` semitones from the character's usual
    pitch and from the lines it serves (a shout may serve shouts) mostly has somebody else
    talking in it, and the takes come out in that voice."""
    voices = load_voices()
    script = load_json(part_dir(name) / "script.json")
    pitches = take_pitch.measure(name, script["lines"])
    if pitches is None:
        return []
    served = {}
    for line, hz in zip(script["lines"], pitches):
        key = fallback_voice(line, script.get("render", {}), voices)
        served.setdefault((key, line["voice"]), []).extend([hz] if hz else [])
    usual = take_pitch.usual(name)
    out = []
    for (key, source), lines in sorted(served.items()):
        hz = take_pitch.of_reference(voices[key]) if source in usual and key in voices else None
        away = take_pitch.semitones(hz, usual[source]) if hz else 0
        if abs(away) < tolerance:
            continue
        own = statistics.median(lines) if lines else usual[source]
        far = min(abs(away), abs(take_pitch.semitones(hz, own))) >= other
        out.append(
            (
                far,
                f"pitch: {key}'s reference is at {hz:.0f} Hz, {source} usually at {usual[source]:.0f} "
                f"({away:+.0f} semitones); lines on the reference will come out {'high' if away > 0 else 'low'}. "
                + (f"Somebody else may be talking in {key}'s clips. " if far else "")
                + f"Pick clips of ordinary speech (cast.py voices fallbacks {source}).",
            )
        )
    return out


def pace_warnings(name, tolerance=0.15):
    """A voice's reference sets the pace of every line that falls back to it, and
    part of every per-line reference. A clip said faster than the speaker usually
    talks (a read-out intro, an excited burst) makes those takes run short."""
    weight = lengths._omnivoice()[0].calculate_total_weight
    voices = load_voices()
    src = core.langs(name)[0]  # a voice's lines are all its show's, in one language
    scripts = [load_json(p) for _, p in script_files()]
    script = load_json(part_dir(name) / "script.json")
    out = []
    for key, sources in sorted(references_used(script, voices).items()):
        spec = voices.get(key)
        if not spec:
            continue
        ref = weight(spec["ref_text"]) / sum(b - a for _, a, b in voice_clips(spec))
        rates = [
            weight(said(ln, src)) / (ln["end"] - ln["start"])
            for s in scripts
            for ln in s["lines"]
            if ln.get("voice") in sources and said(ln, src) and ln["end"] - ln["start"] >= 1.5
        ]
        if len(rates) < 5:
            continue
        typical = statistics.median(rates)
        if abs(ref / typical - 1) > tolerance:
            out.append(
                f"pace: {key}'s reference says {ref:.1f} units/s, its {len(rates)} lines {typical:.1f} "
                f"({ref / typical - 1:+.0%}); lines on the reference will run "
                f"{'short' if ref > typical else 'long'}. Pick clips nearer the lines' pace "
                f"(cast.py voices fallbacks {' '.join(sorted(sources))})."
            )
    return out


def american(name, voice=None):
    """Whether the part is estimated in the American voice (IndexTTS): no reference pace applies."""
    return (voice or load_json(part_dir(name) / "script.json").get("render", {}).get("voice")) == "american"


def row_text(row):
    actor = f"actor {row['actor']:5.2f}s" if row["actor"] else "actor   -   "
    if row["speech"] is None:
        est = f"~{row['est']:4.2f}s" if "est" in row else "(no clip)"
        return (
            f"L{row['i']:02d} {est:>6s} / window {row['window']:5.2f}s (room {row['room']:5.2f}, {actor})  "
            f"{row['flag']:6s} {row['text']}"
        )
    return (
        f"L{row['i']:02d} {row['speech']:5.2f}s / window {row['window']:5.2f}s (room {row['room']:5.2f}, {actor})  "
        f"{row['flag']:6s} {row['text']}"
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("--only-flags", action="store_true", help="print only lines that don't fit or are at risk")
    ap.add_argument(
        "--voice",
        choices=["actor", "american"],
        help="estimate the part in this voice instead of its own (e.g. the director's script, with each "
        "line's text_us, for the American voice)",
    )
    ap.add_argument("--read", action="store_true", help="check the subtitles' reading speed, not the dub's length")
    args = ap.parse_args()

    if args.read or load_json(part_dir(args.name) / "segments.json", {}).get("subtitles_only"):
        for row in reading_rows(args.name):
            if not args.only_flags or row["flag"]:
                print(reading_text(row))
        return

    if not american(args.name, args.voice):
        for warning in pace_warnings(args.name) + [text for _, text in pitch_warnings(args.name)]:
            print(warning)
    total_chars = total_secs = 0.0
    for row in lengths.fit_rows(args.name, predict=True, short=True, voice=args.voice):
        if args.only_flags and not row["flag"]:
            continue
        print(row_text(row))
        if row["speech"] is not None:
            total_chars += len(row["text"])
            total_secs += row["speech"]
    if total_secs:
        print(f"average rate: {total_chars / total_secs:.1f} chars/s")
