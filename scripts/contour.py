"""Pitch/loudness contour of a clip's separated vocals in 0.2 s steps.

Usage: scripts/contour.py <name> <start> <end>
Needs librosa, so run it in a throwaway env:
  uv run --no-project --python 3.12 --with librosa --with soundfile python scripts/contour.py <clip> 10 15
"""

import argparse

import numpy as np

from dubbing import core


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("name")
    parser.add_argument("start", type=float)
    parser.add_argument("end", type=float)
    args = parser.parse_args()

    import librosa

    t0, t1 = args.start, args.end
    if not 0 <= t0 < t1 or not np.isfinite(t1):
        parser.error("give a finite interval with 0 <= start < end")
    y, sr = librosa.load(core.vocals_wav(args.name), sr=16000, mono=True, offset=t0, duration=t1 - t0)
    hop = int(0.02 * sr)
    f0, voiced, _ = librosa.pyin(y, fmin=70, fmax=500, sr=sr, frame_length=1024, hop_length=hop)
    rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=hop)[0]
    step = 10  # frames per 0.2 s
    for i in range(0, len(f0), step):
        f = f0[i : i + step][voiced[i : i + step]]
        db = 20 * np.log10(rms[i : i + step].mean() + 1e-9)
        pitch = f"{np.median(f):4.0f}" if len(f) >= 3 else "   ."
        print(f"{t0 + i * 0.02:6.1f}  {db:6.1f} dB  {pitch} Hz  {'#' * max(0, int((db + 60) / 2))}")


if __name__ == "__main__":
    main()
