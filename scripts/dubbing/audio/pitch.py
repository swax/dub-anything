"""How high a voice is: the pitch of each drafted phrase in a part's separated vocals, to check speaker labels.

Usage: scripts/audio.py pitch <part>   (reads <part>/segments.json and that job's vocals.wav)

`pitches` measures every voiced 10 ms step of a clip by autocorrelation, with NumPy
alone, and `median` a whole line. QA compares takes with their actors by it
(qa/take_pitch.py).
"""

import argparse

import numpy as np
import soundfile as sf

from dubbing import core

LOW, HIGH = 70, 500  # Hz: a deep man's voice to a child's shout
FRAME, STEP = 0.04, 0.01  # s
QUIET = 25  # dB under the clip's loudest step: a pause
VOICED = 0.6  # how well a step must match itself one period later (1: perfectly)
ENOUGH = 8  # voiced steps a median needs: with fewer it's a breath or a click


def pitches(mono, sr):
    """The pitch (Hz) of each voiced step of a clip."""
    size = round(FRAME * sr)
    if len(mono) < 2 * size:
        return np.empty(0)
    steps = np.lib.stride_tricks.sliding_window_view(np.asarray(mono, dtype=np.float64), size)[:: round(STEP * sr)]
    steps = steps - steps.mean(axis=1, keepdims=True)
    power = (steps**2).mean(axis=1)
    steps = steps[power > power.max() * 10 ** (-QUIET / 10)]
    n = 2 ** int(np.ceil(np.log2(2 * size)))

    def match(x):
        """How well x matches itself at each delay (its autocorrelation)."""
        return np.fft.irfft(np.abs(np.fft.rfft(x, n)) ** 2, n)[..., :size]

    window = np.hanning(size)
    fade = match(window)
    rows = match(steps * window)
    rows = rows / (rows[:, :1] + 1e-12) / (fade / fade[0] + 1e-3)
    first, last = int(sr / HIGH), int(sr / LOW)
    slack = max(1, round(sr / 8000))
    found = []
    for row in rows:
        period = first + int(row[first:last].argmax())
        best = row[period]
        if best <= VOICED:
            continue
        # Two or more periods match nearly as well as one: take the shortest, not an octave below.
        for parts in (4, 3, 2):
            middle = round(period / parts)
            if middle >= first:
                a = max(first, middle - slack)
                shorter = a + int(row[a : middle + slack + 1].argmax())
                if row[shorter] > 0.9 * best:
                    period = shorter
                    break
        found.append(sr / period)
    return np.array(found)


def median(*clips):
    """The median pitch (Hz) of a clip (mono, sr), or of several together as (mono, sr) pairs;
    None when too little of it is voiced."""
    clips = clips if isinstance(clips[0], tuple) else [clips]
    found = np.concatenate([pitches(mono, sr) for mono, sr in clips])
    return float(np.median(found)) if len(found) >= ENOUGH else None


def read(path, start=0.0, end=None):
    """(mono samples, rate) of an audio file, or of a stretch of it (seconds)."""
    with sf.SoundFile(str(path)) as f:
        f.seek(min(f.frames, int(start * f.samplerate)))
        frames = -1 if end is None else max(0, int((end - start) * f.samplerate))
        return f.read(frames, dtype="float32", always_2d=True).mean(axis=1), f.samplerate


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("name", metavar="part")
    args = parser.parse_args()
    vocals = core.vocals_wav(args.name)
    for seg in core.segments_of(args.name)["segments"]:
        for w in seg.get("words") or [{"text": seg["text"], "start": seg["start"], "end": seg["end"]}]:
            if w["end"] - w["start"] < 0.1:
                continue
            hz = median(*read(vocals, w["start"], w["end"]))
            print(
                f"{seg['id']:9s} {w['start']:6.2f}-{w['end']:6.2f}  {seg.get('speaker_id') or '':10s} "
                f"{f'{hz:5.0f}' if hz else '   --'} Hz  {w['text']}"
            )
