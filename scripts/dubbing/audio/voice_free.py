"""Hold the original voice out of the pauses between dubbed lines, over a stretch of a part.

Outside the dialogue windows the original soundtrack plays, singing included. Inside
them only the voice-free bed does. A song with vocals under a narration therefore
loses its singer at every line and gets them back, mid-word, in every pause. A part's
"voice_free" list names the stretches where the singer should stay out throughout:

    "voice_free": [{"start": 41.2, "end": 58.0, "fade": 0.4}]

The assembly takes the separated voice out of the rendered mix there, fading over
`fade` seconds (0.3 by default) at both ends. The dubbed lines, the music and the
takes are untouched, so nothing renders again.
"""

import math
import subprocess

import numpy as np

from dubbing.audio.ambience import dialogue_mask

FADE = 0.3
RATE = 48000


def problems(script):
    """What is wrong with a script's "voice_free" list: [] when it can be used."""
    spans = script.get("voice_free", [])
    if not isinstance(spans, list):
        return ["voice_free must be a list"]
    found, taken = [], []
    for i, span in enumerate(spans):
        label = f"voice_free[{i}]"
        if not isinstance(span, dict) or not {"start", "end"} <= span.keys() <= {"start", "end", "fade", "note"}:
            found.append(f"{label} needs start and end, and may have fade and note")
            continue
        times = [span["start"], span["end"], span.get("fade", FADE)]
        if not all(type(t) in (int, float) and math.isfinite(t) for t in times):
            found.append(f"{label} needs finite times")
            continue
        start, end, fade = times
        if not 0 <= start < end or fade <= 0:
            found.append(f"{label} needs 0 <= start < end and a positive fade")
        if any(start < z and end > a for a, z in taken):
            found.append(f"{label} overlaps another entry")
        # A caption marks speech the director kept in the original on purpose.
        if any(start < c["end"] and end > c["start"] for c in script.get("captions", [])):
            found.append(f"{label} covers a caption, whose original audio must stay")
        taken.append((start, end))
    return found


def remove(mix, vocals, lines, spans, rate):
    """`mix` without `vocals` in the spans, outside the lines' windows (samples x channels).
    Also returns the level of those pauses before and after, in dB (None when the
    lines leave no pause)."""
    out = mix.copy()
    before = after = count = 0
    for span in spans:
        a = round(span["start"] * rate)
        b = min(round(span["end"] * rate), len(mix), len(vocals))
        if b <= a:
            continue
        t = np.arange(b - a) / rate
        length = (b - a) / rate
        fade = min(span.get("fade", FADE), length / 2)
        weight = np.clip(np.minimum(t, length - t) / fade, 0, 1)[:, None] * (1 - dialogue_mask(lines, a, b, rate))
        out[a:b] -= vocals[a:b] * weight
        pause = weight[:, 0] > 0.5
        before += float((mix[a:b][pause] ** 2).sum())
        after += float((out[a:b][pause] ** 2).sum())
        count += int(pause.sum()) * mix.shape[1]
    if not count:
        return out, None
    return out, tuple(10 * math.log10(x / count + 1e-12) for x in (before, after))


def decode(path):
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"],
        capture_output=True, check=True).stdout  # fmt: skip
    return np.frombuffer(raw, np.float32).reshape(-1, 2).astype(np.float64)


def write(mix_path, vocals_path, script):
    """A copy of a part's mix beside it, with the voice held out; returns its path."""
    import soundfile as sf

    if wrong := problems(script):
        raise SystemExit(f"{mix_path.name}: " + "; ".join(wrong))
    if not vocals_path.exists():
        raise SystemExit(f"{mix_path.name}: voice_free needs the separated voice, which is gone ({vocals_path})")
    out, levels = remove(decode(mix_path), decode(vocals_path), script["lines"], script["voice_free"], RATE)
    if levels is None:
        raise SystemExit(f"{mix_path.name}: voice_free leaves no pause between the lines to clear")
    before, after = levels
    if after > before + 0.5:
        raise SystemExit(
            f"{mix_path.name}: taking the separated voice out made the pauses louder "
            f"({before:.1f} -> {after:.1f} dB): it doesn't match this mix"
        )
    path = mix_path.with_suffix(".voice-free.wav")
    sf.write(path, out, RATE, subtype="FLOAT")
    print(f"  {mix_path.stem}: original voice held out between lines ({before:.1f} -> {after:.1f} dB)")
    return path
