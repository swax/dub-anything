"""Review the cuts media.py split proposes, before any part is encoded.

Usage: scripts/media.py cuts <video> <t> [<t> ...] [--lang ja] [--span 6]

For each cut time (seconds into the video, as `scripts/media.py split <video> --dry-run`
prints them) it transcribes a few seconds of the full mix either side, with word
times, and charts the mix's level in 100 ms steps around the cut. A focused pass
hears a line the splitter's speech detection lost under music, a crowd or a
machine's noise, and the chart shows where the real silence is. It marks a cut
that falls inside a word and names the quietest moment nearby: move such a cut
there and give every part's bounds to the job as --whole
(docs/directing/prep-and-cast.md, "Prep and draft").

Whisper's word times run about 0.4 s early, so read them beside the chart: a
word that seems to end just before the cut may still be sounding at it.
"""

import argparse
import math
import subprocess
import sys

import numpy as np

RATE = 16000
STEP = 0.1  # seconds per level reading
EARLY = 0.35  # how far ahead of the sound Whisper's word times run


def cut_seconds(value):
    """Accept bare seconds and the seconds labels printed by split --dry-run."""
    try:
        seconds = float(value.removesuffix("s"))
    except ValueError:
        seconds = None
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        raise argparse.ArgumentTypeError(f"expected nonnegative seconds, e.g. 12.5 or 12.5s, got {value!r}")
    return seconds


def extract(video, start, length):
    """A stretch of the video's full mix: mono floats at 16 kHz."""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", video,
           "-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"]  # fmt: skip
    return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, dtype=np.float32)


def levels(audio):
    """The level of each STEP of audio, in dB (floored at -90)."""
    n = int(RATE * STEP)
    frames = audio[: len(audio) // n * n].reshape(-1, n)
    return 20 * np.log10(np.maximum(np.sqrt((frames**2).mean(axis=1)), 10**-4.5))


def quietest(db, start, cut, reach=2.0, hold=3):
    """The middle of the quietest `hold` readings within `reach` s of the cut, and its level."""
    lo, hi = max(0, int((cut - reach - start) / STEP)), min(len(db) - hold, int((cut + reach - start) / STEP))
    if hi <= lo:
        return cut, float("nan")
    means = [db[i : i + hold].mean() for i in range(lo, hi + 1)]
    best = int(np.argmin(means))
    return start + (lo + best + hold / 2) * STEP, float(means[best])


def straddles(words, cut):
    """The words sounding at the cut, allowing for Whisper's early word times."""
    return [w for w in words if w[0] + EARLY - 0.1 < cut < w[1] + EARLY + 0.1]


def heard(segments, start, invented):
    """What Whisper wrote, a printable row per phrase, and its words with their times in the video.

    A phrase it invents on music or silence (`invented(text)`) is shown but gives no
    words: it stretches over seconds and would put a word at any cut."""
    rows, words = [], []
    for s in segments:
        text = s.text.strip()
        stock = invented(text)
        rows.append(
            f"  {start + s.start:8.2f}-{start + s.end:8.2f}  {text}" + "  (invented on music or silence)" * stock
        )
        if not stock:
            words += [(start + w.start, start + w.end, w.word.strip()) for w in s.words or []]
    return rows, words


def chart(db, start, cut, each_side=3.0):
    """Rows of level readings, a second a row, with | where the cut falls."""
    rows = []
    first = max(0, int(round((cut - each_side - start) / STEP)))
    last = min(len(db), int(round((cut + each_side - start) / STEP)))
    at = int(round((cut - start) / STEP))
    for row in range(first, last, 10):
        cells = "".join(("|" if i == at else " ") + f"{db[i]:4.0f}" for i in range(row, min(row + 10, last)))
        rows.append(f"  {start + row * STEP:8.1f}:{cells}")
    return rows


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("video")
    ap.add_argument("cuts", nargs="+", type=cut_seconds, help="cut times in seconds, with or without a trailing s")
    ap.add_argument("--lang", default="ja", help="language spoken (default ja)")
    ap.add_argument("--span", type=float, default=6, help="seconds heard each side of a cut (default 6)")
    ap.add_argument("--model", default="Systran/faster-whisper-large-v3")
    args = ap.parse_args()

    from dubbing.core import whisper_setup

    whisper_setup()  # VoiceStudio's downloaded Whisper + cuDNN 8
    from dubbing.audio.draft import hallucination
    from dubbing.audio.whisper_safe import WhisperModel, hold_gpu_for_whisper

    hold_gpu_for_whisper()
    model = WhisperModel(args.model, device="auto", compute_type="default")
    for cut in args.cuts:
        start = max(0.0, cut - args.span)
        audio = extract(args.video, start, cut + args.span - start)
        segments, _ = model.transcribe(
            audio,
            language=args.lang,
            beam_size=5,
            vad_filter=False,
            condition_on_previous_text=False,
            word_timestamps=True,
        )
        print(f"\n== cut {cut:.2f}")
        rows, words = heard(segments, start, lambda text: hallucination(text, args.lang))
        print("\n".join(rows))
        db = levels(audio)
        print("  level of the mix, dB per 100 ms (| = the cut):")
        print("\n".join(chart(db, start, cut)))
        where, level = quietest(db, start, cut)
        at_cut = db[min(len(db) - 1, int((cut - start) / STEP))]
        inside = straddles(words, cut)
        verdict = f"quietest 0.3 s within 2 s: {where:.2f} ({level:.0f} dB; {at_cut:.0f} dB at the cut)"
        if inside:
            said = " ".join(w[2] for w in inside)
            verdict += f"\n  ! a word may be sounding at the cut: {said} ({inside[0][0]:.2f}-{inside[-1][1]:.2f})"
        print("  " + verdict)
