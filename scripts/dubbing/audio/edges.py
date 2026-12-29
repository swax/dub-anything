"""Find window edges that cut the actor mid-sound: starts that open after the
actor has already started speaking, and ends that close before they stop. Also
find starts that open well before the actor speaks.

Usage: scripts/audio.py edges <name> ... [--apply | --outside]   (after `dub.py prep`; works on script.json)

At each window start VoiceStudio crossfades from the original mix, voice
included, to the voice-free bed in 10 ms. Speech detection misses soft attacks
(a breath, a consonant) by a few tens of ms. If the actor is already sounding
when the window opens, that sliver of the original plays and is then chopped,
which is heard as a click just before the English starts. This finds every
window start where the original voice is active and walks back to where that
sound began. For a clear soft attack (see MIN_SHIFT/MAX_SHIFT/CUT_DB) it moves
the window to start 20 ms before it, never before the previous window's end;
the rest are listed as 'skip'. The separator writes zeros (or nearly) where it
hears no voice, and speech detection can miss the first 150-400 ms of a phrase
that rises out of them: a sound that begins in that silence and runs unbroken
into the line is the line's own start, so the window moves back up to 400 ms.

Window ends are the mirror image: the original mix fades back in over the
window's last 10 ms, so a voice still sounding there plays a clipped tail of
the original after the English. A short tail that clearly belongs to the line
(same rule) moves the end to 20 ms after the voice stops, never closer than
50 ms to the next window. Longer ones are usually the next speaker, a laugh or
a crowd, and are only noted, unless the voice dies out into that silence.

Where two windows touch (a turn change, or a line split without a pause), the
voice often still dips to near silence for a moment near the boundary, too briefly
for speech detection to call it a pause. When that dip (references.end_dip) isn't at the
boundary, both windows move to it: it's where one line really ends and the next
begins, and a per-line reference cut there ends cleanly.

A take begins as its window opens, so a window that opens in the silence before
the line puts the English ahead of the lips. When the voice is first heard WAIT or
more after the start, an 'EARLY?' gives the time it begins. That move is left to the
director: a voice off screen may start early, and the sound found can follow a
first word too soft to count.

Captions mark speech kept in the original audio. New moves cannot cross those
windows, even when their English text is empty. Existing overlaps are left for
the director to judge.

--apply writes the moves to script.json. With a fixed voice reference, the next
`dub.py generate` can re-mix cached speech. Per-line references change with the
window, so those takes must be synthesized again. An earlier start also starts
the take a little earlier, closer to the actor's mouth.

--outside lists instead, over any number of parts, where the original voice goes
on past a window's edge for 100 ms or more: speech the dub leaves in Japanese (or
the source's language), or a window that ends early. It starts looking up to 50 ms
from the edge, so it also finds a voice that pauses there for a moment, and it
stops at the neighbouring windows and captions. Each comes with how loud the voice
gets beside the line and where it begins or stops. It also lists speech in no line
and no caption at all (SAID?, from unscripted()). It changes nothing. qa.py check
prints the same places while a part is written; run this over the film's
finished parts, before their VoiceStudio folders are deleted.
"""

import argparse
import json
from difflib import SequenceMatcher

import numpy as np

from dubbing.casting.references import DIP_DB, bare, end_dip
from dubbing.core import JOBS, langs, load_json, part_dir, read_text, save_text_unchanged, vocals_wav
from dubbing.rendering.lengths import speech_spans

# Load the job cache settings before faster-whisper imports huggingface_hub.
from faster_whisper.audio import decode_audio

SR, HOP = 16000, 80  # 5 ms frames
GAP = 4  # frames: the voice has stopped once it stays under the threshold this long (20 ms)
SILENT_DB = -70.0  # the separated vocals between phrases: exact zeros (-180 dB) or nearly


def frames_db(audio):
    n = len(audio) // HOP
    x = audio[: n * HOP].reshape(n, HOP)
    return 20 * np.log10(np.sqrt((x**2).mean(1)) + 1e-9)


def silent(db, a, b):
    """Some of the separated vocals' silence in frames a..b: the voice fades in
    or out over a few faint frames on its way from it."""
    seg = db[max(0, a) : b]
    return len(seg) > 0 and float(seg.min()) < SILENT_DB


def voiced_onset(db, t, floor_t, level, below=20.0, lead=0.02):
    """If the voice is sounding just before time t: the time it began (minus
    `lead`, not earlier than floor_t) and whether it rose out of silence;
    else None. `level` is the line's speech level; 'sounding' means within
    `below` dB of it."""
    k = int(t * SR / HOP)
    thresh = level - below
    if k < 2 or k > len(db) or max(db[k - 2 : k]) < thresh:  # the 10 ms before the edge
        return None
    j = k - 1
    floor_k = int(floor_t * SR / HOP)
    # Walk back over the sound and any dip shorter than GAP: a soft line over low noise
    # flickers around the threshold, and stopping at the first quiet frame put each
    # --apply run's cut just before another flicker, a little earlier every time.
    while j - 1 >= floor_k and max(db[max(floor_k, j - GAP) : j]) >= thresh:
        j -= 1
    return max(floor_t, j * HOP / SR - lead), j > floor_k and silent(db, j - 4 * GAP, j)


def voiced_release(db, t, ceil_t, level, below=20.0, lag=0.02):
    """If the voice is sounding just after time t: the time it stops (plus
    `lag`, not later than ceil_t) and whether it dies into silence; else
    None. The mirror of voiced_onset."""
    k = int(t * SR / HOP)
    thresh = level - below
    if k + 2 > len(db) or min(db[k : k + 2]) < thresh:  # the 10 ms after the edge
        return None
    j = k
    ceil_k = min(len(db) - 1, int(ceil_t * SR / HOP))
    while j + 1 <= ceil_k and max(db[j + 1 : min(ceil_k, j + GAP) + 1]) >= thresh:
        j += 1
    return min(ceil_t, (j + 1) * HOP / SR + lag), j < ceil_k and silent(db, j + 1, j + 1 + 4 * GAP)


def level_at(db, t):
    """The voice's level around time t, smoothed over 20 ms as end_dip smooths it."""
    k = int(round(t * SR / HOP))
    seg = db[max(0, k - 2) : k + 2]
    return float(seg.mean()) if len(seg) else -90.0


# A shared boundary already in a dip within this many dB of the deepest one nearby
# stays put. A boundary already DIP_DB below the line's speech also stays put:
# a decaying noise floor can have a much deeper dip on every successive search,
# even though the first cut was already quiet enough.
DIP_SETTLED_DB = 3.0


def line_level(db, a, b):
    seg = db[int(a * SR / HOP) : int(b * SR / HOP)]
    return float(np.percentile(seg, 90)) if len(seg) else -90.0


# Move a start only for a real, audible soft attack. The voice must be clearly
# sounding at the cut and must have begun 20-130 ms before the window (shift
# includes the 20 ms lead). Shorter fragments weren't heard on a line nobody
# flagged. Longer ones are usually someone else's sound (a tail, a laugh),
# where moving the window would start the English too early.
MIN_SHIFT, MAX_SHIFT, CUT_DB = 0.04, 0.15, -16.0
# A sound rising out of the separated vocals' silence (or dying into it) and running
# unbroken into the line is the line's own: speech detection missed 150-400 ms of such
# attacks, at the line's full level, on many lines of one film.
MAX_SHIFT_SILENT = 0.40
SEARCH = 0.45  # how far past an edge to look for where the voice begins or ends

# English that starts this much (s) before the actor is seen to come ahead of the lips.
WAIT = 0.25
SOUND_DB = -24.0  # the voice is heard within this many dB of the line's level, a soft first word too
BLIP, PAUSE = 0.08, 0.2  # s: a sound this short with this long a silence after it isn't where a line starts


def voice_start(db, a, b, level):
    """When the voice is first heard in a..b (s), or None: past a click or the end of
    somebody else's sound."""
    power = 10 ** (db[int(a * SR / HOP) : int(b * SR / HOP)] / 10)
    if len(power) < 4:
        return None
    # In 20 ms steps, over a floor where the separated vocals only hold noise.
    loud = np.convolve(power, np.ones(4) / 4, "valid") > 10 ** (max(level + SOUND_DB, -60.0) / 10)
    heard = np.flatnonzero(loud)
    for sound in np.split(heard, np.flatnonzero(np.diff(heard) >= PAUSE * SR / HOP) + 1):
        if len(sound) >= BLIP * SR / HOP:
            return a + float(sound[0]) * HOP / SR
    return None


def later_start(db, a, b, level):
    """Where a window a..b (s) should open when it opens WAIT or more before its voice, else None."""
    begins = voice_start(db, a, b, level)
    return round(begins - 0.02, 2) if begins is not None and begins - a >= WAIT else None


def analyse(name, apply=False, min_shift=0.015):
    """The edge moves for a part, written to script.json with `apply`: (moved
    starts, tails at ends, shared boundaries) as (i, old, new, text[, cut, fix]).
    A start that should be later has no cut."""
    path = part_dir(name) / "script.json"
    was = read_text(path)  # the script the moves are measured on: --apply writes over no other
    script = json.loads(was)
    lines = script["lines"]
    captions = script.get("captions", [])
    audio = decode_audio(
        str(JOBS / load_json(part_dir(name) / "segments.json")["job_id"] / "vocals.wav"), sampling_rate=SR
    )
    db = frames_db(audio)
    moved, tails, joins = [], [], []
    for i, line in enumerate(lines):
        level = line_level(db, line["start"], line["end"])
        prev_end = lines[i - 1]["end"] if i else 0.0
        for caption in captions:
            if caption["start"] < line["start"]:
                prev_end = max(prev_end, min(caption["end"], line["start"]))
        onset, from_silence = voiced_onset(db, line["start"], max(prev_end, line["start"] - SEARCH), level) or (
            None,
            False,
        )
        if onset is not None and line["start"] - onset >= min_shift:
            k = int(line["start"] * SR / HOP)
            cut = float(max(db[k - 2 : k])) - level  # how loud the voice is where it gets chopped
            limit = MAX_SHIFT_SILENT if from_silence else MAX_SHIFT
            fix = MIN_SHIFT - 1e-6 <= line["start"] - onset <= limit + 1e-6 and cut >= CUT_DB
            moved.append((i, line["start"], round(onset, 2), line["text"], cut, fix))
            if apply and fix:
                line["start"] = round(onset, 2)
        elif onset is None and (later := later_start(db, line["start"], line["end"], level)):
            moved.append((i, line["start"], later, line["text"], None, False))
        nxt = lines[i + 1]["start"] if i + 1 < len(lines) else line["end"] + 1
        if abs(nxt - line["end"]) <= 0.05:
            dip = end_dip(db, line["start"], line["end"])
            if (
                dip is not None
                and abs(dip - line["end"]) >= min_shift
                and dip < lines[i + 1]["end"] - 0.3
                and level_at(db, line["end"]) - level > -DIP_DB
                and level_at(db, line["end"]) - level_at(db, dip) > DIP_SETTLED_DB
                and not any(c["start"] < max(dip, line["end"]) and c["end"] > min(dip, line["end"]) for c in captions)
            ):
                joins.append((i, line["end"], round(dip, 2), line["text"]))
                if apply:
                    line["end"] = lines[i + 1]["start"] = round(dip, 2)
            continue
        ceil = nxt - 0.05
        for caption in captions:
            if caption["end"] > line["end"]:
                ceil = min(ceil, max(caption["start"], line["end"]))
        if ceil <= line["end"]:
            continue
        release, to_silence = voiced_release(db, line["end"], min(ceil, line["end"] + SEARCH), level) or (None, False)
        if release is not None:
            k = int(line["end"] * SR / HOP)
            cut = float(min(db[k : k + 2])) - level
            limit = MAX_SHIFT_SILENT if to_silence else MAX_SHIFT
            fix = (
                MIN_SHIFT - 1e-6 <= release - line["end"] <= limit + 1e-6
                and cut >= CUT_DB
                and release < min(ceil, line["end"] + SEARCH)
            )  # the voice really stopped
            tails.append((i, line["end"], round(release, 2), line["text"], cut, fix))
            if apply and fix:
                line["end"] = round(release, 2)
    if apply and (any(m[5] for m in moved) or any(t[5] for t in tails) or joins):
        # One entry per line, keeping every other top-level key (captions, notes).
        parts = []
        for key, val in {**script, "lines": lines}.items():
            if isinstance(val, list):
                body = ",\n".join("    " + json.dumps(l, ensure_ascii=False) for l in val)
                parts.append(f"  {json.dumps(key)}: [\n{body}\n  ]" if val else f"  {json.dumps(key)}: []")
            else:
                parts.append(f"  {json.dumps(key)}: {json.dumps(val, ensure_ascii=False)}")
        if not save_text_unchanged(path, "{\n" + ",\n".join(parts) + "\n}\n", was, newline="\n"):
            raise SystemExit(
                f"{name}: script.json was saved again while its edges were measured: "
                "nothing written, so that edit stands. Run this again"
            )
    return moved, tails, joins


def messages(moved, tails, joins):
    """What check prints for each edge, as (fix, text): the moves first, then what's left alone."""
    out = []
    for i, old, new, text, cut, fix in moved:
        if cut is None:
            out.append(
                (
                    False,
                    f"  EARLY? L{i:02d} start {old:7.2f}  the voice starts {(new - old) * 1000:3.0f} ms later, "
                    f"at {new:.2f}  {text[:40]}",
                )
            )
            continue
        out.append(
            (
                fix,
                f"  {'FIX ' if fix else 'skip'} L{i:02d} start {old:7.2f} -> {new:7.2f}  ({(old - new) * 1000:3.0f} ms "
                f"earlier, voice {cut:+5.1f} dB at the cut)  {text[:40]}",
            )
        )
    for i, old, new, text, cut, fix in tails:
        what = (
            f"-> {new:7.2f}  ({(new - old) * 1000:3.0f} ms later,"
            if fix
            else f"   voice sounds {(new - old) * 1000:3.0f}+ ms on,"
            if new >= old + SEARCH - 1e-6
            else f"   voice sounds {(new - old) * 1000:3.0f} ms on,"
        )
        out.append(
            (
                fix,
                f"  {'FIX ' if fix else 'note'} L{i:02d} end   {old:7.2f} {what} voice {cut:+5.1f} dB at the cut)  "
                f"{text[:36]}",
            )
        )
    for i, old, new, text in joins:
        out.append(
            (
                True,
                f"  FIX  L{i:02d}/L{i + 1:02d} boundary {old:7.2f} -> {new:7.2f}  (the voice dips there)  {text[:36]}",
            )
        )
    return out


OUTSIDE = 0.8  # s past an edge to follow a voice


def carries_on(past, line):
    """How long a voice sounds on from an edge: (ms, whether it was still sounding at the end
    of `past`, its loudest in dB beside the line's speech), or None for nothing worth a look.
    `past` is the level outside the window in 10 ms steps, going away from the edge, and
    `line` the level inside it."""
    if len(past) < 8 or len(line) < 8:
        return None
    speech = max(-44.0, float(np.percentile(line, 90)))
    loud = past > max(-49.0, speech - 19)
    if not loud[:5].any():
        return None
    # It has stopped once it stays quiet for 50 ms.
    span = next((k for k in range(len(past) - 4) if not loud[k : k + 5].any()), len(past))
    peak = past[:span].max()
    if span < 10 or loud[:span].sum() < 7 or peak < max(-43.0, speech - 14):
        return None
    return span * 10, span == len(past), float(peak) - speech


def outside(script, audio):
    """Where the original voice goes on past a line's window: (i, "start" or "end", time, ms, open, dB)."""
    step = SR // 100

    def level(a, b, backwards=False):
        x = audio[max(0, round(a * SR)) : max(0, round(b * SR))]
        x = x[::-1] if backwards else x  # so the first step starts at the edge
        x = x[: len(x) // step * step].reshape(-1, step)
        return 10 * np.log10((x**2).mean(1) + 1e-12)

    lines = script["lines"]
    # Windows can overlap, and a caption marks speech kept in the original on purpose.
    taken = [(w["start"], w["end"]) for w in lines + script.get("captions", [])]
    rows = []
    for i, line in enumerate(lines):
        a, b = line["start"], line["end"]
        others = taken[:i] + taken[i + 1 :]
        before = max([e if e < a else a for s, e in others if s < a], default=0.0)
        after = min([s if s > b else b for s, e in others if e > b], default=b + OUTSIDE)
        for edge, at, past, own in (
            ("start", a, level(max(before, a - OUTSIDE), a, True), level(a, b)),
            ("end", b, level(b, min(after, b + OUTSIDE)), level(a, b)),
        ):
            found = carries_on(past, own)
            if found:
                rows.append((i, edge, at, *found))
    return rows


def uncovered(windows, spans, min_len=0.3):
    """The stretches of speech `spans` that no window holds (windows in time order)."""
    gaps = []
    for a, b in spans:
        cur = a
        for w in windows:
            if w["end"] <= cur or w["start"] >= b:
                continue
            if w["start"] - cur >= min_len:
                gaps.append((cur, w["start"]))
            cur = max(cur, w["end"])
        if b - cur >= min_len:
            gaps.append((cur, b))
    return gaps


# What unscripted() takes for speech: more than SOURCE_VAD does, which leaves out a soft word by itself
# (docs/research/quality.md#finding-33).
ANY_SPEECH = {"threshold": 0.4, "min_silence_duration_ms": 200, "speech_pad_ms": 0}
UNDRAFTED = 0.4  # s of speech in no draft phrase that is worth a look: shorter is a breath or a click
FAINT = -14.0  # dB beside the part's lines: a voice further down than this is a murmur in the background


def is_word(text):
    """Whether a hearing is more than a hum or a grunt (うん, はい, "oh"): three different letters,
    where a kanji or a Korean syllable counts for two."""
    return sum(2 if "\u3400" <= c <= "\u9fff" or "\uac00" <= c <= "\ud7a3" else 1 for c in set(bare(text))) >= 3


def unscripted(script, audio, spans, draft=None, second=None, pair=("ja", "en"), beside=()):
    """Speech in no line and no caption: [{"start", "end", "db", "heard", "said"}], in time order.

    `spans` is where speech was detected. The draft's phrases hold words too short or soft for
    the detector, too, with what the second recognizers heard (`second`). "heard" has every
    text there is, Whisper's first, and "said" marks the places to listen to: words that two
    recognizers agree on, or speech the draft holds no phrase for. `beside` is what outside()
    found, which is listed with its line."""
    source, target = pair
    lines, cues = script["lines"], script["lines"] + script.get("captions", [])
    taken = [(c["start"], c["end"]) for c in cues]
    taken += [(at - ms / 1000, at) if edge == "start" else (at, at + ms / 1000) for _, edge, at, ms, *_ in beside]
    db = frames_db(audio)
    usual = float(np.median([line_level(db, l["start"], l["end"]) for l in lines]))
    opinions = {(o["start"], o["end"]): o for o in (second or {}).get("lines", [])}
    seconds = lambda pieces: sum(b - a for a, b in pieces)  # noqa: E731
    rows = []

    def left(speech, shortest):
        return uncovered([{"start": a, "end": b} for a, b in sorted(taken)], speech, shortest)

    def add(pieces, heard, said):
        level = max(line_level(db, a, b) for a, b in pieces) - usual
        rows.append(
            {"start": pieces[0][0], "end": pieces[-1][1], "db": level, "heard": heard, "said": said and level >= FAINT}
        )

    for phrase in (draft or {}).get("lines", []):
        a, b = phrase["start"], phrase["end"]
        if phrase.get("lang") == target:
            taken.append((a, b))  # understood as it is
            continue
        speech = [(max(a, s), min(b, e)) for s, e in spans if s < b and e > a] or [(a, b)]
        out = left(speech, 0.02)
        if not out or seconds(out) < seconds(speech) / 2:
            continue
        text = phrase.get(source, "")
        # A phrase drafted across a pause: its words can all be in the line at one end of it.
        near = "".join(c.get(source, "") for c in cues if c["start"] < b and c["end"] > a)
        if near and SequenceMatcher(None, bare(text), bare(near)).ratio() >= 0.6:
            continue
        opinion = opinions.get((a, b))
        if opinion and opinion.get(source) == text:
            others = [heard for heard, _ in opinion["heard"].values()]
            agreed = opinion["flag"] or any(apart <= 0.5 for _, apart in opinion["heard"].values())
        else:
            others, agreed = [], not phrase.get("suspect")
        # Where the other two outvote Whisper, its own text is a mishearing.
        words = others if opinion and opinion["flag"] else [text]
        add(out, [text, *others], agreed and any(map(is_word, words)))
        taken.append((a, b))
    for a, b in left(spans, UNDRAFTED):
        add([(a, b)], [], True)
    return sorted(rows, key=lambda r: r["start"])


def vocals(name):
    """A part's separated voices, as the checks here read them."""
    return decode_audio(str(vocals_wav(name)), sampling_rate=SR)


def left_outside(name, script):
    """What a part's dub leaves of the original voice: outside()'s rows and unscripted()'s."""
    audio, folder = vocals(name), part_dir(name)
    beside = outside(script, audio)
    drafted = [load_json(folder / f) for f in ("draft.json", "second.json")]
    return beside, unscripted(script, audio, speech_spans(vocals_wav(name), ANY_SPEECH), *drafted, langs(name), beside)


def outside_text(script, row):
    i, edge, at, ms, going, db = row
    where = f"before, from {at - ms / 1000:.2f}" if edge == "start" else f"on, to {at + ms / 1000:.2f}"
    return (
        f"L{i:02d} {edge:5} {at:7.2f}  the original voice sounds {ms}{'+' if going else ''} ms {where}, "
        f"up to {db:+.0f} dB  {script['lines'][i]['text'][:36]}"
    )


def unscripted_text(row):
    heard = " | ".join(row["heard"]) if row["heard"] else "not in the draft"
    return f"{row['start']:7.2f}-{row['end']:7.2f}  in no line, {row['db']:+.0f} dB  {heard}"


def hear_again(name, rows):
    """A part's name and stretches, as audio.py second takes them."""
    return " ".join([name, *(f"{r['start']:.2f}:{r['end']:.2f}" for r in rows)])


def print_outside(names):
    past, said, again = 0, 0, []
    for name in names:
        script = load_json(part_dir(name) / "script.json")
        if not script["lines"]:
            continue
        beside, alone = left_outside(name, script)
        alone = [r for r in alone if r["said"]]
        past, said = past + len(beside), said + len(alone)
        for row in beside:
            print(f"  {name} {outside_text(script, row)}")
        for row in alone:
            print(f"  {name} SAID? {unscripted_text(row)}")
        if alone:
            again.append(hear_again(name, alone))
    if again:
        print(f"hear those again: scripts/audio.py second {' '.join(again)}")
    print(
        f"{past} places where the original voice goes on past a window, {said} where it speaks in no line or caption. "
        "Nothing was changed."
    )


def check(name, apply=False, min_shift=0.015):
    moved, tails, joins = analyse(name, apply, min_shift)
    for _, text in messages(moved, tails, joins):
        print(text)
    fixes = sum(m[5] for m in moved)
    end_fixes = sum(t[5] for t in tails)
    print(
        f"{name}: {fixes} starts, {end_fixes} ends and {len(joins)} shared boundaries to move"
        f"{' (applied)' if apply else ''}, {len(moved) - fixes} starts and {len(tails) - end_fixes} ends left alone"
    )
    return moved


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name", nargs="+")
    ap.add_argument("--apply", action="store_true", help="write the earlier starts to script.json")
    ap.add_argument("--outside", action="store_true", help="list where the original voice goes on past a window")
    args = ap.parse_args()
    if missing := [name for name in args.name if not (part_dir(name) / "script.json").is_file()]:
        ap.error(f"no script for {' '.join(missing)}")
    if args.outside:
        if args.apply:
            ap.error("--outside only lists; it has nothing to --apply")
        print_outside(args.name)
    else:
        for part in args.name:
            check(part, args.apply)
