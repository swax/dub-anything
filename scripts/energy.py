"""Print a loudness bar chart of a clip's separated vocals vs background.

Usage: scripts/energy.py <name>                       per second, the whole clip
       scripts/energy.py <name> <t0> <t1> [--step 0.05]   a stretch in fine steps
(after `dub.py prep`; reads <part>/segments.json)

The fine chart shows where a line really starts and ends when speech detection
misses it: a shout, a wail, a drawn-out word (docs/directing/translate.md).
"""

import argparse
import json

import numpy as np
import soundfile as sf

from core import JOBS, part_dir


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("times", nargs="*", type=float, help="t0 t1: a stretch to chart in fine steps")
    ap.add_argument("--step", type=float, default=0.05, help="step of the fine chart, in seconds")
    args = ap.parse_args()
    if len(args.times) not in (0, 2):
        ap.error("give both t0 and t1, or neither")
    if args.step <= 0:
        ap.error("--step must be positive")
    job = json.loads((part_dir(args.name) / "segments.json").read_text(encoding="utf-8"))["job_id"]
    rows = []
    for stem in ("vocals", "no_vocals"):
        audio, sr = sf.read(JOBS / job / f"{stem}.wav")
        mono = audio.mean(axis=1) if audio.ndim > 1 else audio
        if args.times:
            rows.append(levels(mono, sr, max(args.times[0], 0.0), min(args.times[1], len(mono) / sr), args.step))
        else:
            rows.append(levels(mono, sr, 0.0, float(len(mono) // sr), 1.0))
    label = "    time" if args.times else " sec"
    print(f"{label}  vocals dB            background dB")
    for (t, v), (_, b) in zip(*rows):
        stamp = f"{t:8.2f}" if args.times else f"{int(round(t)):4d}"
        print(f"{stamp}  {v:6.1f} {'#' * max(0, int((v + 60) / 3)):15s}  {b:6.1f} {'#' * max(0, int((b + 60) / 3))}")


if __name__ == "__main__":
    main()
