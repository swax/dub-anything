"""Median voice pitch per transcribed phrase, to sanity-check speaker labels.

Usage: scripts/pitch.py <name>   (reads <part>/segments.json and that job's vocals.wav)
Needs librosa, so run it in a throwaway env:
  uv run --no-project --python 3.12 --with librosa --with soundfile python scripts/pitch.py <clip>
"""

import argparse

import numpy as np

from dubbing import core


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("name")
    args = parser.parse_args()

    import librosa

    doc = core.segments_of(args.name)
    y, sr = librosa.load(core.JOBS / doc["job_id"] / "vocals.wav", sr=16000, mono=True)
    for seg in doc["segments"]:
        for w in seg.get("words") or [{"text": seg["text"], "start": seg["start"], "end": seg["end"]}]:
            clip = y[int(w["start"] * sr) : int(w["end"] * sr)]
            if len(clip) < sr // 10:
                continue
            f0, voiced, _ = librosa.pyin(clip, fmin=70, fmax=450, sr=sr, frame_length=1024)
            f0 = f0[voiced]
            med = f"{np.median(f0):5.0f} Hz" if len(f0) else "   -- Hz"
            print(
                f"{seg['id']:9s} {w['start']:6.2f}-{w['end']:6.2f}  {seg.get('speaker_id') or '':10s} {med}  {w['text']}"
            )


if __name__ == "__main__":
    main()
