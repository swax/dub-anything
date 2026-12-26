"""Estimate speech loudness and match take gains to the actor."""

import math

import numpy as np
import soundfile as sf

from dubbing import core

# VoiceStudio keeps the dub's speech in a mono track. Its mix copies that into both
# channels with ffmpeg's own mono-to-stereo step, which takes 3 dB off, then multiplies
# it by 1.1; the background keeps its level. Raised by the difference (2.2 dB) here, a
# line is as loud over the background as the actor was.
MIX_DB = -20 * math.log10(1.1 * math.sqrt(0.5))
PEAK = 0.98  # of full scale: a take that peaks above it would be clipped in that track


def speech_db(audio):
    """Active-speech level: RMS over 20 ms frames within 20 dB of the loudest frame."""
    mono = audio.mean(axis=1) if audio.ndim > 1 else audio
    n = len(mono) // 480 * 480
    if n == 0:
        return None
    frames = 10 * np.log10((mono[:n].reshape(-1, 480) ** 2).mean(axis=1) + 1e-12)
    active = frames[frames > frames.max() - 20]
    return 10 * np.log10(np.mean(10 ** (active / 10)))


def match_gains(job_id, lines, ids, tgt):
    """Per-line gain toward the original actor's level. How loud a take came out is
    chance and is undone in full; how far the line lies from the actors' typical
    level counts by half, so whispered lines stay quieter than shouted ones without
    dropping out."""
    vocals, sr = sf.read(core.JOBS / job_id / "vocals.wav", dtype="float32")
    spoken, diffs, peaks = [], [], []
    for line, sid in zip(lines, ids):
        clip = core.take_wav(job_id, sid, tgt)
        orig = speech_db(vocals[int(line["start"] * sr) : int(line["end"] * sr)])
        take = sf.read(clip, dtype="float32")[0] if clip.exists() else np.zeros(0, dtype="float32")
        gen = speech_db(take)
        spoken.append(orig)
        diffs.append(None if orig is None or gen is None else orig - gen + MIX_DB)
        peaks.append(float(np.abs(take).max()) if take.size else 0.0)
    known = [orig for orig, diff in zip(spoken, diffs) if diff is not None]
    if not known:
        return [None] * len(lines)
    typical = float(np.median(known))
    gains = []
    for line, sid, orig, diff, peak in zip(lines, ids, spoken, diffs, peaks):
        if diff is None:
            gains.append(None)
            continue
        target = diff - 0.5 * (orig - typical)
        most = min(2.0, PEAK / peak) if peak else 2.0
        gain = round(float(np.clip(10 ** (target / 20), 0.05, most)), 3)
        # Preserve a deliberately distant voice even when several adjacent lines
        # would all hit the automatic floor. This changes only the final mix.
        attenuation = line.get("attenuate_db", 0)
        if type(attenuation) not in (float, int) or not math.isfinite(attenuation) or attenuation < 0:
            raise ValueError(f"{sid}: attenuate_db must be a finite nonnegative number")
        gain *= 10 ** (-attenuation / 20)
        if gain == 0:
            raise ValueError(f"{sid}: attenuate_db would mute the line")
        gains.append(gain)
        applied = 20 * math.log10(gain)
        print(f"  level {sid}: exact match {diff:+6.1f} dB, applied {applied:+6.1f} dB (gain {gain:.5g})")
    return gains
