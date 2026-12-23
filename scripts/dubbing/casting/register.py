"""Match each character's voice reference to the register of the lines it speaks.

OmniVoice copies a reference's delivery along with the voice: a character cloned
from a line spoken to a room projects every line, and one cloned from a quiet
aside flattens every outburst. This measures the register of speech on the
separated vocals: pitch (semitones), vocal effort (spectral tilt, 1-4 kHz
against 100 Hz-1 kHz, which rises as people raise their voice) and loudness.
"Arousal" combines their robust z-scores within the character's own lines, so
it is relative to how that actor usually speaks: 0 is typical, +1 is noticeably
raised, -1 noticeably quieter.

A character can have extra references, one per register: a voice key whose
spec in voices.json has "register_of": "<character>" (and "register": "calm" or
"raised"). Every tool treats them as the same character; `route` gives each line
the reference nearest the actor's delivery on that line, except lines marked
"keep_voice": true (a word one reference can't say, say).

Usage: scripts/cast.py register report [clip ...]            each reference against the lines it serves
       scripts/cast.py register build <voice> calm|raised    a reference in that register from the
                                                        character's own clean lines (-> voices.json)
       scripts/cast.py register route <clip ...> [--apply]   give each line the nearest-register reference
       scripts/cast.py register check [clip ...] [--review N] compare the takes' register with the original's
                                                        and optionally list the largest changes
       scripts/cast.py register drop <voice>                 retire an extra reference that doesn't
report and check default to every directed part of the job (core.script_files).
"""

import argparse
import json
import re

import numpy as np

from dubbing.audio import draft, whisper_safe
from dubbing.casting import embeddings
from dubbing.casting.references import bare
from dubbing.casting.voicecast import line_id, load_voices, update_voices, voice_clips, voice_path
from dubbing.core import JOBS, langs, load_json, part_dir, read_text, said, save_text_unchanged, script_files, take_wav

# Load the job cache settings before faster-whisper imports huggingface_hub.
from faster_whisper.audio import decode_audio
from faster_whisper.vad import VadOptions, get_speech_timestamps

SR, FRAME, HOP = 16000, 1024, 256
FMIN, FMAX = 70, 500
MIN_LINE = 0.6  # s; shorter lines are too short to measure
APART = 1.0  # arousal gap between a line and its reference that counts as a mismatch
HYSTERESIS = 0.5  # route only when another reference is nearer by this much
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


def families(voices):
    """Character -> its voice keys (the character's own key first)."""
    fam = {}
    for k, s in voices.items():
        fam.setdefault(s.get("register_of", k), []).append(k)
    return {b: sorted(ks, key=lambda k: k != b) for b, ks in fam.items()}


def clips_of(args_clips):
    return args_clips or sorted(name for name, _ in script_files())


class Show:
    """Every directed line of the show, measured, grouped by character."""

    def __init__(self):
        self.voices = load_voices()
        self.fam = families(self.voices)
        self.base = {k: b for b, ks in self.fam.items() for k in ks}
        self.lines = {}  # character -> [(clip, i, line, features)]
        seen = set()  # an A/B copy of a part repeats its lines exactly: count them once
        for clip in clips_of(None):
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

    def ref_arousal(self, key):
        """Duration-weighted arousal of a voice's reference clips."""
        nm = self.norm[self.base[key]]
        got = [
            (arousal(f, nm), b - a)
            for clip, a, b in voice_clips(self.voices[key])
            if vocals(clip) is not None and (f := features(vocals(clip)[int(a * SR) : int(b * SR)]))
        ]
        return sum(x * w for x, w in got) / sum(w for _, w in got)

    def refs(self, base):
        return {k: self.ref_arousal(k) for k in self.fam[base] if self.voices[k].get("clips")}


def cmd_report(args):
    show = Show()
    for base, ls in sorted(show.lines.items(), key=lambda x: -len(x[1])):
        if base not in show.norm:
            continue
        refs = show.refs(base)
        if not refs:
            continue
        nm = show.norm[base]
        ar = np.array([arousal(f, nm) for *_, f in ls])
        near = np.array([min(refs.values(), key=lambda r: abs(a - r)) for a in ar])
        calmer, louder = int((ar - near <= -APART).sum()), int((ar - near >= APART).sum())
        need = max(4, 0.15 * len(ls))
        todo = [b for b, n in (("calm", calmer), ("raised", louder)) if n >= need]
        print(
            f"{base:10s} {len(ls):3d} lines  "
            + "  ".join(f"ref {k} {r:+.1f} ({(ar < r).mean() * 100:.0f}th pct)" for k, r in refs.items())
            + f"   {calmer} lines {APART:g}+ calmer, {louder} louder than their nearest reference"
            + (f"   -> build {' and '.join(todo)}" if todo else "")
        )


def clean_lines(show, base):
    """The character's lines that can serve as reference clips: 1.2-6 s, a
    complete phrase (no trailing …) with nobody else within 0.3 s, and bounded by
    real pauses, so no word is cut off (a cut word leaks into every take)."""
    spans, out = {}, []
    for clip, i, line, f in show.lines[base]:
        d = line["end"] - line["start"]
        if not 1.2 <= d <= 6.0 or re.search(r"(…|\.\.\.)\s*$", said(line, langs(clip)[0])):
            continue
        script = load_json(part_dir(clip) / "script.json")
        others = [x for x in script["lines"] + script.get("captions", []) if x is not line and x != line]
        if any(x["start"] < line["end"] + 0.3 and x["end"] > line["start"] - 0.3 for x in others):
            continue
        if clip not in spans:
            opts = VadOptions(threshold=0.5, min_silence_duration_ms=100, speech_pad_ms=0)
            spans[clip] = [(s["start"] / SR, s["end"] / SR) for s in get_speech_timestamps(vocals(clip), opts)]
        if any(
            a < line["start"] - 0.05 and b > line["start"] - 0.25 or a < line["end"] + 0.25 and b > line["end"] + 0.05
            for a, b in spans[clip]
        ):
            continue
        out.append((clip, i, line, f))
    return out


def cmd_build(args):
    show = Show()
    base = show.base.get(args.voice, args.voice)
    key = f"{base}_{args.band}"
    if key in show.voices:
        raise SystemExit(f"{key} already exists in voices.json")
    nm, refs = show.norm[base], show.refs(base)
    sign = -1 if args.band == "calm" else 1
    # The lines the existing references serve worst in this direction set the target.
    gaps = [
        arousal(f, nm)
        for *_, f in show.lines[base]
        if sign * (arousal(f, nm) - min(refs.values(), key=lambda r: abs(arousal(f, nm) - r))) >= APART
    ]
    if not gaps:
        raise SystemExit(f"no {args.band} lines that the current references serve badly")
    target = float(np.median(gaps))
    embed = embeddings.embedder()
    centroid = embeddings.cast_centroids(embed, {base})[base]
    whisper_safe.hold_gpu_for_whisper()
    model = whisper_safe.WhisperModel("Systran/faster-whisper-large-v3", device="auto", compute_type="default")
    picked, total = [], 0.0
    for clip, i, line, f in sorted(clean_lines(show, base), key=lambda x: abs(arousal(x[3], nm) - target)):
        a = arousal(f, nm)
        if abs(a - target) > 1.0 or total >= 8.0 or len(picked) == 4:
            break
        x = vocals(clip)[int(line["start"] * SR) : int(line["end"] * SR)]
        sim = float(embed(x) @ centroid)
        src = langs(clip)[0]
        heard = "".join(q["said"] for q in draft.transcribe(model, x, language=src))
        ref, got = bare(said(line, src)), bare(heard)
        err = cer(ref, got)
        ok = sim >= 0.5 and err <= 0.25
        print(
            f"  {'take' if ok else 'skip'} {clip} L{i:02d} {line['start']:7.2f}-{line['end']:7.2f} arousal {a:+.1f}"
            f"  voice match {sim:.2f}  heard {err:.0%} off  {said(line, src)}"
        )
        if ok:
            picked.append([clip, line["start"], line["end"], said(line, src), a])
            total += line["end"] - line["start"]
    if total < 5.0:
        raise SystemExit(f"only {total:.1f} s of clean {args.band} speech for {base}: not enough for a reference")
    level = sum(p[4] * (p[2] - p[1]) for p in picked) / total
    nearest = min(refs.values(), key=lambda r: abs(level - r))
    if abs(level - nearest) < 0.8:
        raise SystemExit(
            f"the clean {args.band} lines average {level:+.1f}, too close to an existing reference "
            f"({nearest:+.1f}) to be a register of their own"
        )
    spec = {
        "from": picked[0][0],
        "clips": [p[:3] for p in picked],
        "ref_text": " ".join(p[3] for p in picked),
        "register_of": base,
        "register": args.band,
    }
    update_voices(lambda voices: voices.update({key: spec}))
    print(
        f"{key}: {total:.1f} s from {len(picked)} lines at arousal {level:+.1f} (target {target:+.1f}; "
        f"the character's own reference is {refs[base]:+.1f}). Written to voices.json; "
        f"check {voice_path(key)} with audio.py words after the first render."
    )


def cer(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / max(1, len(a))


def save_script(clip, path, script, was):
    """Write a part's script back in one step, unless it was saved again since it was
    read as `was`: that edit stands, and the routing is run again on it."""
    if not save_text_unchanged(path, json.dumps(script, ensure_ascii=False, indent=1), was):
        raise SystemExit(f"{clip}: script.json was saved again meanwhile: nothing written to it. Run this again")


def cmd_route(args):
    show = Show()
    refs = {b: show.refs(b) for b in show.fam if len(show.fam[b]) > 1 and b in show.norm}
    for clip in args.clips:
        path = part_dir(clip) / "script.json"
        was = read_text(path)
        script = json.loads(was)
        changed = 0
        measured = {i: f for c, i, _, f in (x for ls in show.lines.values() for x in ls) if c == clip}
        for i, line in enumerate(script["lines"]):
            base = show.base.get(line.get("voice"))
            if base not in refs or i not in measured or line.get("keep_voice"):
                continue
            a = arousal(measured[i], show.norm[base])
            cur = line["voice"]
            best = min(refs[base], key=lambda k: abs(a - refs[base][k]))
            if best != cur and abs(a - refs[base][cur]) - abs(a - refs[base][best]) >= HYSTERESIS:
                print(
                    f"  {clip} L{i:02d} {line['start']:7.2f}  {cur} -> {best}  (line {a:+.1f}; "
                    + ", ".join(f"{k} {r:+.1f}" for k, r in refs[base].items())
                    + f")  {line['text']}"
                )
                line["voice"] = best
                changed += 1
        if changed and args.apply:
            save_script(clip, path, script, was)
        if changed:
            print(f"{clip}: {changed} lines {'moved' if args.apply else 'to move (run with --apply)'}")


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
    wanted = set(clips_of(args.clips))
    rows = []
    review = []
    for base, ls in show.lines.items():
        if base not in show.norm:
            continue
        pairs = []
        locations = []
        for clip, i, line, f in ls:
            if clip not in wanted:
                continue
            sid = line_id(line)
            wav = take_wav(load_json(part_dir(clip) / "segments.json")["job_id"], sid, langs(clip)[1])
            t = features(decode_audio(str(wav), sampling_rate=SR)) if wav.exists() else None
            if t:
                pairs.append((arousal(f, show.norm[base]), t, line["voice"]))
                locations.append((clip, i, line, sid))
        if len(pairs) < 8:
            continue
        tn = norms([t for _, t, _ in pairs])
        orig = np.array([a for a, _, _ in pairs])
        take = np.array([arousal(t, tn) for _, t, _ in pairs])
        if args.review:
            for location, a, b in zip(locations, orig, take, strict=True):
                if np.isfinite(a) and np.isfinite(b):
                    review.append((*location, a, b))
        rho = np.corrcoef(np.argsort(np.argsort(orig)), np.argsort(np.argsort(take)))[0, 1]
        rows.append((base, len(pairs), rho))
        print(f"{base:10s} {len(pairs):3d} takes  register follows the original: rank correlation {rho:+.2f}")
        # Does each extra reference deliver its register? Its takes should stand
        # apart from the character's other takes the way its lines do in the original.
        keys = np.array([k for _, _, k in pairs])
        for v in show.fam[base][1:]:
            on = keys == v
            if on.sum() < 3 or (~on).sum() < 3:
                continue
            d_orig, d_take = orig[on].mean() - orig[~on].mean(), take[on].mean() - take[~on].mean()
            want = -1 if show.voices[v].get("register") == "calm" else 1
            verdict = (
                "working" if want * d_take >= 0.5 else f"not delivering its register: scripts/cast.py register drop {v}"
            )
            print(
                f"    {v}: its {on.sum()} lines stand {d_orig:+.2f} apart from the others in the original, "
                f"{d_take:+.2f} in the takes -> {verdict}"
            )
    if rows:
        print(f"all: {sum(n * r for _, n, r in rows) / sum(n for _, n, _ in rows):+.2f} (weighted by lines)")
    if review:
        show_review(review, args.review)


def cmd_drop(args):
    """Retire an extra reference: its lines go back to the character's own voice
    (whose cached takes, where they exist, come back without synthesis)."""
    voices = load_voices()
    base = voices.get(args.voice, {}).get("register_of")
    if not base:
        raise SystemExit(f"{args.voice} is not an extra reference (no register_of)")
    for clip in clips_of(None):
        path = part_dir(clip) / "script.json"
        was = read_text(path)
        script = json.loads(was)
        n = 0
        for line in script["lines"]:
            if line.get("voice") == args.voice:
                line["voice"] = base
                n += 1
        if n:
            save_script(clip, path, script, was)
            print(f"{clip}: {n} lines back to {base}; run scripts/dub.py generate {clip}")
    update_voices(lambda voices: voices.pop(args.voice))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("report")
    p.add_argument("clips", nargs="*")
    p.set_defaults(fn=cmd_report)
    p = sub.add_parser("build")
    p.add_argument("voice")
    p.add_argument("band", choices=["calm", "raised"])
    p.set_defaults(fn=cmd_build)
    p = sub.add_parser("route")
    p.add_argument("clips", nargs="+")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(fn=cmd_route)
    p = sub.add_parser("check")
    p.add_argument("clips", nargs="*")
    p.add_argument(
        "--review", type=int, default=0, metavar="N", help="show up to N lines with the largest register changes"
    )
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("drop")
    p.add_argument("voice")
    p.set_defaults(fn=cmd_drop)
    args = ap.parse_args()
    if args.cmd == "check" and args.review < 0:
        ap.error("--review must be nonnegative")
    args.fn(args)
