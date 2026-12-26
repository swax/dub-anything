"""Pitch and loudness of a part's separated vocals in 0.2 s steps.

Usage: scripts/audio.py contour <part> <start> <end>
"""

import argparse

import numpy as np

from dubbing import core
from dubbing.audio import pitch

STEP = 0.2  # s


def rows(mono, sr):
    """(seconds, dB, Hz or None) for each step."""
    size, more = round(STEP * sr), round(pitch.FRAME * sr)
    for i in range(0, len(mono) - more, size):
        level = 10 * np.log10(np.mean(mono[i : i + size] ** 2) + 1e-12)
        found = pitch.pitches(mono[i : i + size + more], sr)
        yield i / sr, level, float(np.median(found)) if len(found) >= 5 else None


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("name", metavar="part")
    parser.add_argument("start", type=float)
    parser.add_argument("end", type=float)
    args = parser.parse_args()
    t0, t1 = args.start, args.end
    if not 0 <= t0 < t1 or not np.isfinite(t1):
        parser.error("give a finite interval with 0 <= start < end")
    for t, db, hz in rows(*pitch.read(core.vocals_wav(args.name), t0, t1)):
        bar = "#" * max(0, int((db + 60) / 2))
        print(f"{t0 + t:6.1f}  {db:6.1f} dB  {f'{hz:4.0f}' if hz else '   .'} Hz  {bar}")
