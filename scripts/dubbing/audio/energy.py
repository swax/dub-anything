"""Chart a clip's separated vocals beside its background, and find where the voice sounds.

Usage: scripts/audio.py energy <name>                       loudness per second, the whole clip
       scripts/audio.py energy <name> <t0> <t1> [--step 0.05]   a stretch in fine steps, with the
                                                            voice's pitch
(after `dub.py prep`; reads <part>/segments.json)

The fine chart shows where a line really starts and ends when speech detection
misses it: a shout, a wail, a drawn-out word (docs/directing/translate.md).
Under it is every stretch where the voice stays above -42 dB with its loudest
moment, "72.67-72.89 (-22)": use it to place a window by hand, or to see which of
two sounds beside an edge is the line's.
"""

import argparse

import numpy as np

from dubbing.audio import pitch
from dubbing.core import vs_job

FLOOR_DB = -42.0  # the separated vocals between phrases, with what leaks into them, stay below this
FRAME = 0.02  # s
GAP = 0.08  # s: a shorter dip stays inside a stretch (a stop consonant)
HEARD = 0.24  # s of voice around a step to tell its pitch from


def levels(mono, sr, t0, t1, step):
    """RMS level in dB of each `step` seconds of mono between t0 and t1, as (time, dB)."""
    out, t = [], t0
    while t < t1 - 1e-9:
        piece = mono[int(round(t * sr)) : int(round((t + step) * sr))]
        if not len(piece):
            break
        out.append((t, 20 * np.log10(np.sqrt(np.mean(piece**2)) + 1e-9)))
        t += step
    return out


def stretches(mono, sr, t0, t1):
    """Where the voice sounds between t0 and t1: (start, end, its loudest frame in dB)."""
    out = []
    for t, db in levels(mono, sr, t0, t1, FRAME):
        if db <= FLOOR_DB:
            continue
        joined = out and t - out[-1][1] < GAP - FRAME + 1e-6
        start, _, loudest = out.pop() if joined else (round(t, 2), None, db)
        out.append((start, round(t + FRAME, 2), max(loudest, db)))
    return out


def hz_at(mono, sr, t):
    """The voice's pitch around a time, or None where it has none."""
    first = max(0, int((t - HEARD / 2) * sr))
    found = pitch.pitches(mono[first : first + int(HEARD * sr)], sr)
    return float(np.median(found)) if len(found) >= 5 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("times", nargs="*", type=float, help="t0 t1: a stretch to chart in fine steps")
    ap.add_argument("--step", type=float, default=0.05, help="step of the fine chart, in seconds")
    args = ap.parse_args()
    if len(args.times) not in (0, 2):
        ap.error("give both t0 and t1, or neither")
    if not np.isfinite(args.step) or args.step <= 0:
        ap.error("--step must be positive")
    (voice, sr), (background, _) = (pitch.read(vs_job(args.name) / f"{s}.wav") for s in ("vocals", "no_vocals"))
    whole = len(voice) / sr
    t0, t1 = (max(args.times[0], 0.0), min(args.times[1], whole)) if args.times else (0.0, float(int(whole)))
    step = args.step if args.times else 1.0
    title = f"{'    time' if args.times else ' sec'}  vocals dB            background dB"
    print(f"{title:58s} pitch" if args.times else title)
    for (t, v), (_, b) in zip(levels(voice, sr, t0, t1, step), levels(background, sr, t0, t1, step)):
        stamp = f"{t:8.2f}" if args.times else f"{int(round(t)):4d}"
        row = f"{stamp}  {v:6.1f} {'#' * max(0, int((v + 60) / 3)):15s}  {b:6.1f} {'#' * max(0, int((b + 60) / 3))}"
        hz = hz_at(voice, sr, t + step / 2) if args.times else None
        print(f"{row:58s} {hz:3.0f} Hz" if hz else row)
    if args.times:
        found = stretches(voice, sr, t0, t1)
        print("voice: " + (", ".join(f"{a:.2f}-{b:.2f} ({db:.0f})" for a, b, db in found) or "none"))
