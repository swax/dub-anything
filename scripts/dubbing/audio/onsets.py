"""Compare each script window with where the original actor's voice actually is.

Usage: scripts/audio.py onsets <name>            each window against the voice near it
       scripts/audio.py onsets <name> 71.5:74 ...   where the voice sounds in those seconds

Voice activity = 20 ms frames of the separated vocals within 25 dB of the clip's
loudest speech. Reports the active span found near each window, so windows can be
snapped to real onsets.

With times, it lists every stretch above -42 dB in them with its loudest frame:
"72.67-72.89 (-22)". Use it to place a window by hand, or to see which of two
sounds beside an edge is the line's.
"""

import argparse

import numpy as np
import soundfile as sf

from dubbing import core


def active_frames(mono, sr):
    """Find complete 20 ms frames with energy within 25 dB of the loudest speech."""
    hop = max(1, sr // 50)
    frames = mono[: len(mono) // hop * hop].reshape(-1, hop)
    if not len(frames):
        return np.zeros(0, dtype=bool)
    power = np.mean(frames**2, axis=1)
    return power > np.percentile(power, 99) * 10 ** (-25 / 10)


FLOOR_DB = -42.0  # the separated vocals between phrases, with what leaks into them, stay below this
GAP = 0.08  # s: a shorter dip stays inside a stretch (a stop consonant)


def stretches(mono, sr, a, b):
    """Where the voice sounds in a..b (s): (start, end, loudest frame in dB)."""
    hop = max(1, sr // 50)
    first = int(max(0.0, a) * 50)
    frames = mono[first * hop : int(b * 50) * hop]
    frames = frames[: len(frames) // hop * hop].reshape(-1, hop)
    db = 10 * np.log10(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    heard = np.flatnonzero(db > FLOOR_DB)
    if not len(heard):
        return []
    return [
        ((first + s[0]) / 50, (first + s[-1] + 1) / 50, float(db[s].max()))
        for s in np.split(heard, np.flatnonzero(np.diff(heard) > GAP * 50) + 1)
    ]


def times(text):
    a, b = (float(x) for x in text.split(":"))
    return a, b


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("name")
    parser.add_argument(
        "times", nargs="*", type=times, metavar="a:b", help="list where the voice sounds in these seconds"
    )
    args = parser.parse_args()
    audio, sr = sf.read(core.vocals_wav(args.name), dtype="float32")
    mono = audio.mean(axis=1) if audio.ndim > 1 else audio
    if args.times:
        for a, b in args.times:
            found = " ".join(f"{s:.2f}-{e:.2f} ({db:.0f})" for s, e, db in stretches(mono, sr, a, b))
            print(f"{a:.2f}:{b:.2f}  {found or 'no voice'}")
        return
    lines = core.load_json(core.part_dir(args.name) / "script.json")["lines"]
    active = active_frames(mono, sr)

    for i, line in enumerate(lines):
        prev_end = lines[i - 1]["end"] if i else 0.0
        next_start = lines[i + 1]["start"] if i + 1 < len(lines) else len(mono) / sr
        lo, hi = max(prev_end, line["start"] - 0.6), min(next_start, line["end"] + 0.6)
        idx = [k for k in range(int(lo * 50), int(hi * 50)) if k < len(active) and active[k]]
        if not idx:
            print(f"L{i:02d} {line['start']:6.2f}-{line['end']:6.2f}  no voice found   {line['text']}")
            continue
        on, off = idx[0] / 50, (idx[-1] + 1) / 50
        note = []
        if on - line["start"] > 0.25:
            note.append(f"starts {on - line['start']:.2f}s early")
        if line["start"] - on > 0.1:
            note.append(f"voice begins {line['start'] - on:.2f}s before window")
        if off - line["end"] > 0.1:
            note.append(f"voice runs {off - line['end']:.2f}s past window")
        print(
            f"L{i:02d} {line['start']:6.2f}-{line['end']:6.2f}  voice {on:6.2f}-{off:6.2f}  "
            f"{'; '.join(note):40s} {line['text']}"
        )
