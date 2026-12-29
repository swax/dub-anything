"""What the recogniser heard in each line's take and in the finished mix, beside the script.

    scripts/qa.py hearings <part> ... [--all] [--levels]

Prints only the lines heard differently from the script, and counts those not heard yet. The take's hearing comes
from qa.py lines (heard.json), the mix's from qa.py transcribe --save or qa.py watch
(mix.json). Both are matched to the audio by its hash, so a hearing of
an older take or mix is never shown as the current one. A name or a homophone
differs too: these are lines to read, not failures.

--all prints every line. --levels also compares each window's level in the mix with
the original's (uses the thresholds from qa.py mix and needs the split part and ffmpeg).
Loads no model and changes nothing.
"""

import argparse
import subprocess

from dubbing import core
from dubbing.fileops import take_fingerprint
from dubbing.languages import LANGUAGES
from dubbing.languages.latin import RUDE_WORD
from dubbing.media import film_parts
from dubbing.qa import mix_review
from dubbing.qa import mix as qa
from dubbing.casting.voicecast import line_id, load_voices


def take_hearings(name, tgt):
    """What qa.py lines heard, by the take's hash: its keys are <model>:<language>:<hash>."""
    heard = core.load_json(core.part_dir(name) / "heard.json", {})
    out = {}
    for key, text in heard.items():
        _, lang, sha = key.split(":")
        if lang == tgt:
            out[sha] = text
    return out


def mix_rows(name, lines):
    """The mix's hearing of each line (None where there is none for it), and why not."""
    mp4 = qa.mix_file(name)
    none = [None] * len(lines)
    if not mp4.is_file():
        return none, "no mix"
    if not (core.part_dir(name) / "mix.json").is_file():
        return none, "mix not heard"
    saved = qa.saved_hearing(name, qa.file_sha256(mp4))
    if saved is None:
        return none, "mix rendered again since it was heard"
    rows = {(r["start"], r["end"], r["text"]): r for r in saved}
    return [rows.get((l["start"], l["end"], l["text"])) for l in lines], None


def level_flags(name, lines):
    """{line index: how its level in the mix differs from the original's}, for the ones worth
    a look, and how the typical line does."""
    order = sorted(range(len(lines)), key=lambda i: lines[i]["start"])
    cues = film_parts.windows(core.part_dir(name) / "script.json")
    cues = [cues[i] for i in order]
    original = mix_review.measure(core.segments_of(name)["video"], 0, cues)
    dub = mix_review.measure(qa.mix_file(name), 0, cues)
    out = {}
    for i, a, b in zip(order, original, dub, strict=True):
        flags = mix_review.reasons(a, b)
        if flags:
            loud, quiet = b - a
            out[i] = f"{', '.join(flags)} (loud end {loud:+.1f} dB, quiet end {quiet:+.1f} dB)"
    return out, mix_review.typical(original, dub)


def review(name, levels=False):
    """A part's lines as rows (what was heard, whether it differs, and what to say about it),
    why its mix has no hearing, and how loud its typical line is."""
    lines = core.load_json(core.part_dir(name) / "script.json")["lines"]
    if not lines:
        return [], None, None
    tgt = core.langs(name)[1]
    compare = LANGUAGES[tgt].compare
    job = core.segments_of(name)["job_id"]
    voices = load_voices()
    takes = take_hearings(name, tgt)
    mixes, no_mix = mix_rows(name, lines)
    loudness, typical = level_flags(name, lines) if levels and qa.mix_file(name).is_file() else ({}, None)
    rows = []
    for i, line in enumerate(lines):
        row = {"line": i, "start": line["start"], "text": line["text"], "level": loudness.get(i)}
        wav = core.take_wav(job, line_id(line, voices), tgt)
        if not wav.is_file():
            row["take_note"] = "not rendered"
        else:
            row["take"] = takes.get(take_fingerprint(wav))
            if row["take"] is None:
                row["take_note"] = "not heard"
            else:
                row["flags"], ratio = compare(line["text"], row["take"])
                row["take_differs"] = bool(row["flags"]) or ratio < 1
        mix = mixes[i]
        if mix:
            row["mix"] = mix["got"]
            row["mix_differs"] = qa.differs(tgt, line["text"], mix["got"])
            if row["mix_differs"] and "crop" in mix:
                row["alone"] = mix["crop"]  # its window heard by itself
                row["mix_differs"] = qa.differs(tgt, line["text"], mix["crop"])
            # The mix can turn a name into a rude word that the take alone didn't have.
            notes = [n for text in (mix["got"], mix.get("crop", "")) for n in compare(line["text"], text)[0]]
            row["mix_flags"] = sorted({n for n in notes if n.startswith(RUDE_WORD)})
        rows.append(row)
    return rows, no_mix, typical


def show(name, rows, no_mix, typical=None, everything=False):
    for row in rows:
        rude = row.get("mix_flags", [])
        differs = row.get("take_differs") or row.get("mix_differs") or rude or row["level"]
        if not (differs or everything):
            continue
        print(
            f"{'*' if row.get('flags') or rude else ' '} {name} L{row['line']:02d} {row['start']:7.2f}  {row['text']}"
        )
        if row.get("take_note"):
            print(f"{'':12s}({row['take_note']})")
        if row.get("take_differs"):
            print(f"{'':12s}take: {row['take']}{'  [' + '; '.join(row['flags']) + ']' if row['flags'] else ''}")
        if row.get("mix_differs") or rude:
            alone = f"  alone: {row['alone'] or '(nothing)'}" if "alone" in row else ""
            print(f"{'':12s}mix:  {row['mix'] or '(nothing)'}{alone}{'  [' + '; '.join(rude) + ']' if rude else ''}")
        if row["level"]:
            print(f"{'':12s}level: {row['level']}")
    if not rows:
        print(f"{name}: no lines, original audio")
        return
    count = lambda key: sum(bool(r.get(key)) for r in rows)  # noqa: E731
    mix = no_mix or (
        f"mix: {count('mix_differs')} differ, "
        f"{sum('alone' in r and not r['mix_differs'] for r in rows)} only heard right by themselves"
    )
    level = f"; level: {typical}" if typical else ""
    takes = f"takes: {count('flags')} flagged, {count('take_differs')} differ"
    for note in ("not rendered", "not heard"):
        if waiting := [f"L{r['line']:02d}" for r in rows if r.get("take_note") == note]:
            takes += f", {len(waiting)} {note}" + (f" ({' '.join(waiting)})" if len(waiting) < len(rows) else "")
    print(f"{name}: {len(rows)} lines, {takes}; {mix}{level}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="+", metavar="part")
    ap.add_argument("--all", action="store_true", help="print every line")
    ap.add_argument("--levels", action="store_true", help="compare each window's level with the original's")
    args = ap.parse_args()
    for name in args.names:
        if core.segments_of(name) is None or not (core.part_dir(name) / "script.json").is_file():
            ap.error(f"{name}: no script to compare with")
        try:
            show(name, *review(name, args.levels), everything=args.all)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            ap.error(f"{name}: {exc}")
