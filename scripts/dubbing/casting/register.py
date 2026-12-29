"""Measure how each character's lines are delivered: pitch (semitones), vocal effort
(spectral tilt, 1-4 kHz against 100 Hz-1 kHz, which rises as people raise their voice)
and loudness, on the separated vocals. "Arousal" combines their robust z-scores within
the character's own lines, so it is relative to how that actor usually speaks: 0 is
typical, +1 is noticeably raised, -1 noticeably quieter.

Usage: scripts/cast.py register check [clip ...] [--review N]
Compares the takes' delivery with the original's, and optionally lists the largest
changes. Without clips it checks every directed part of the job (core.script_files).
"""

import argparse

import numpy as np

from dubbing.audio.whisper_safe import decode_audio
from dubbing.casting.voicecast import character, line_id, load_voices
from dubbing.core import JOBS, langs, load_json, part_dir, said, script_files, take_wav

SR, FRAME, HOP = 16000, 1024, 256
FMIN, FMAX = 70, 500
MIN_LINE = 0.6  # s; shorter lines are too short to measure
_audio = {}


def vocals(clip):
    """A clip's separated vocals at 16 kHz (None if its job is gone)."""
    if clip not in _audio:
        wav = JOBS / load_json(part_dir(clip) / "segments.json", {}).get("job_id", "-") / "vocals.wav"
        _audio[clip] = decode_audio(str(wav), sampling_rate=SR) if wav.exists() else None
    return _audio[clip]


def yin(fr):
    """Pitch per frame by YIN (Hz; nan where the frame isn't periodic)."""
    tmin, tmax = SR // FMAX, SR // FMIN
    w = FRAME - tmax
    r = np.fft.irfft(np.conj(np.fft.rfft(fr[:, :w], 2048)) * np.fft.rfft(fr, 2048), 2048)[:, : tmax + 1]
    cs = np.concatenate([np.zeros((len(fr), 1)), np.cumsum(fr**2, axis=1)], axis=1)
    taus = np.arange(tmax + 1)
    d = cs[:, w][:, None] + cs[:, taus + w] - cs[:, taus] - 2 * r
    cmnd = np.ones_like(d)
    cmnd[:, 1:] = d[:, 1:] * taus[1:] / np.maximum(np.cumsum(d[:, 1:], axis=1), 1e-12)
    f0 = np.full(len(fr), np.nan)
    for k, c in enumerate(cmnd[:, tmin:]):
        below = np.nonzero(c < 0.15)[0]
        if len(below):
            j = below[0]
            while j + 1 < len(c) and c[j + 1] < c[j]:
                j += 1
        else:
            j = int(np.argmin(c))
            if c[j] > 0.35:
                continue
        f0[k] = SR / (tmin + j)
    return f0


def features(x):
    """Register of a stretch of 16 kHz speech: pitch (semitones re 100 Hz),
    effort (spectral tilt, dB) and level (dB), over its loud frames."""
    if len(x) < FRAME + HOP * 8:
        return None
    n = 1 + (len(x) - FRAME) // HOP
    fr = x[np.arange(FRAME)[None] + HOP * np.arange(n)[:, None]].astype(np.float64)
    db = 10 * np.log10((fr**2).mean(axis=1) + 1e-10)
    loud = db > db.max() - 25
    f0 = yin(fr[loud])
    f0 = f0[~np.isnan(f0)]
    p = np.abs(np.fft.rfft(fr[loud] * np.hanning(FRAME), axis=1)) ** 2
    hz = np.fft.rfftfreq(FRAME, 1 / SR)
    tilt = 10 * np.log10(p[:, (hz >= 1000) & (hz < 4000)].sum() / (p[:, (hz >= 100) & (hz < 1000)].sum() + 1e-12))
    return {
        "pitch": 12 * np.log2(np.median(f0) / 100) if len(f0) >= 5 else np.nan,
        "effort": float(tilt),
        "level": float(np.percentile(db, 95)),
    }


FLOOR = {"pitch": 1.0, "effort": 1.0, "level": 1.5}
WEIGHT = {"pitch": 1.0, "effort": 1.0, "level": 0.5}


def norms(feats):
    """Median and robust spread of each feature over a character's lines."""
    out = {}
    for k in FLOOR:
        v = np.array([f[k] for f in feats if not np.isnan(f[k])])
        q1, med, q3 = np.percentile(v, [25, 50, 75])
        out[k] = (med, max((q3 - q1) / 1.349, FLOOR[k]))
    return out


def arousal(f, nm):
    parts = [(WEIGHT[k] * (f[k] - nm[k][0]) / nm[k][1], WEIGHT[k]) for k in FLOOR if not np.isnan(f[k])]
    return sum(p for p, _ in parts) / sum(w for _, w in parts)


class Show:
    """Every directed line of the show, measured, grouped by character."""

    def __init__(self):
        voices = load_voices()
        self.base = {k: character(k, voices) for k in voices}
        self.lines = {}  # character -> [(clip, i, line, features)]
        seen = set()  # an A/B copy of a part repeats its lines exactly: count them once
        for clip in sorted(name for name, _ in script_files()):
            if vocals(clip) is None:
                continue
            for i, line in enumerate(load_json(part_dir(clip) / "script.json")["lines"]):
                if line["end"] - line["start"] < MIN_LINE or line.get("voice") not in self.base:
                    continue
                twin = (line["start"], line["end"], said(line, langs(clip)[0]), line["voice"])
                if twin in seen:
                    continue
                seen.add(twin)
                f = features(vocals(clip)[int(line["start"] * SR) : int(line["end"] * SR)])
                if f:
                    self.lines.setdefault(self.base[line["voice"]], []).append((clip, i, line, f))
        self.norm = {b: norms([f for *_, f in ls]) for b, ls in self.lines.items() if len(ls) >= 8}


def show_review(candidates, limit):
    """Show large shifts in either direction, with the reference recorded for the take."""
    rendered = {}
    print("Largest register shifts for review (relative to this speaker, part times)")
    for clip, i, line, sid, a, b in sorted(candidates, key=lambda r: -abs(r[4] - r[5]))[:limit]:
        if clip not in rendered:
            rendered[clip] = load_json(part_dir(clip) / "rendered.json", {})
        settings = rendered[clip].get(sid)
        if settings is None:
            ref = "unknown"
        elif settings.get("line_ref"):
            ref = "own line"
        elif settings.get("fallback_voice"):
            ref = f"fallback {settings['fallback_voice']}"
        else:
            ref = f"voice {line['voice']}"
        print(
            f"{clip} L{i:02} {line['start']:.2f} {line['voice']} "
            f"source {a:+.2f} -> take {b:+.2f} ({b - a:+.2f}) [{ref}] {line['text']}"
        )


def cmd_check(args):
    show = Show()
    rows = []
    review = []
    for base, ls in show.lines.items():
        if base not in show.norm:
            continue
        pairs = []
        for clip, i, line, f in ls:
            if args.clips and clip not in args.clips:
                continue
            sid = line_id(line)
            wav = take_wav(load_json(part_dir(clip) / "segments.json")["job_id"], sid, langs(clip)[1])
            t = features(decode_audio(str(wav), sampling_rate=SR)) if wav.exists() else None
            if t:
                pairs.append(((clip, i, line, sid), arousal(f, show.norm[base]), t))
        if len(pairs) < 8:
            continue
        places, orig, takes = zip(*pairs)
        tn = norms(takes)
        take = [arousal(t, tn) for t in takes]
        if args.review:
            for place, a, b in zip(places, orig, take):
                if np.isfinite(a) and np.isfinite(b):
                    review.append((*place, a, b))
        rho = np.corrcoef(np.argsort(np.argsort(orig)), np.argsort(np.argsort(take)))[0, 1]
        rows.append((base, len(pairs), rho))
        print(f"{base:10s} {len(pairs):3d} takes  register follows the original: rank correlation {rho:+.2f}")
    if rows:
        print(f"all: {sum(n * r for _, n, r in rows) / sum(n for _, n, _ in rows):+.2f} (weighted by lines)")
    if review:
        show_review(review, args.review)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("clips", nargs="*")
    p.add_argument(
        "--review", type=int, default=0, metavar="N", help="show up to N lines with the largest register changes"
    )
    args = ap.parse_args()
    if args.review < 0:
        ap.error("--review must be nonnegative")
    cmd_check(args)
