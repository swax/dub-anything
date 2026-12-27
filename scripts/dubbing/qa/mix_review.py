"""Compare dialogue windows in two synchronized mixes. Read-only, no model or stems.

    python scripts/qa.py mix film.mkv work/jobs/sample --dub 0 --original 1

The second argument may also be a script.json timed directly to the input.
"""

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import subprocess

import numpy as np

from dubbing.media.review_clip import probe

RATE, FRAME, HOP = 16000, 1024, 256
SHORT_TAIL = 0.05  # s: an encoded track can end this much before the picture, and a last line with it


@dataclass(frozen=True)
class Window:
    start: float
    end: float
    label: str
    voice: str
    attenuation: float


def read(path):
    return path.read_text(encoding="utf-8-sig")


def split_parts(job, manifest=None):
    """A job's parts as (name, start in the film, script.json). These are the split's actual offsets, never
    the requested length or subtitle times."""
    if manifest is None:
        manifest = job / "bulk/split/parts.json"
        if not manifest.exists() and (job / "media/split/parts.json").exists():
            manifest = job / "media/split/parts.json"
    slug = json.loads(read(job / "job.json"))["slug"]
    result = []
    for i, part in enumerate(json.loads(read(manifest))["parts"], 1):
        name = f"{slug}-{i:02}"
        if part["name"] != name or not math.isfinite(part["start"]) or part["start"] < 0:
            raise ValueError(f"expected split entry for {name} with a valid offset")
        result.append((name, part["start"], job / "parts" / f"{i:02}" / "script.json"))
    return result


def windows(source, manifest=None):
    """The dialogue windows of a job, or of one script.json, in the time of the film."""
    if source.is_dir():
        scripts = split_parts(source, manifest)
    else:
        if manifest is not None:
            raise ValueError("--manifest requires a job directory")
        scripts = [(source.stem, 0, source)]
    result = []
    for name, offset, path in scripts:
        for i, line in enumerate(json.loads(read(path))["lines"]):
            label = f"{name} L{i:02}"
            start, end = line["start"], line["end"]
            if not (0 <= start < end and math.isfinite(end)) or round(end * RATE) - round(start * RATE) < FRAME:
                raise ValueError(f"{label}: expected a finite dialogue window of at least 64 ms")
            result.append(Window(start + offset, end + offset, label, line["voice"], line.get("attenuate_db", 0)))
    if not result:
        raise ValueError("no dialogue windows")
    return result


def levels(samples):
    """Loud and quiet frames in the whole mix, in dBFS. Neither isolates speech."""
    frames = np.lib.stride_tricks.sliding_window_view(samples, FRAME)[::HOP]
    power = np.einsum("ij,ij->i", frames, frames, dtype=np.float64) / FRAME
    if not np.all(np.isfinite(power)):
        raise ValueError("non-finite audio")
    return np.percentile(10 * np.log10(power + 1e-12), [90, 10])


def measure(movie, track, cues):
    """Decode once per track. Keep enough PCM for overlapping windows and discard the rest."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(movie), "-map", f"0:a:{track}",
           "-af", f"aresample={RATE}:first_pts=0", "-ac", "1", "-f", "f32le", "-"]  # fmt: skip
    result = []
    # Offsets into the decoded mono float32 stream, in bytes.
    pos, buf = 0, b""
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        for cue in cues:
            start, end = (4 * round(t * RATE) for t in (cue.start, cue.end))
            if start < pos:
                raise ValueError("dialogue windows must be in time order")
            consumed = min(start - pos, len(buf))
            buf = buf[consumed:]
            pos += consumed
            while pos < start:
                count = min(start - pos, 4 * RATE)
                if len(proc.stdout.read(count)) != count:
                    raise ValueError(f"audio track {track} ends before {cue.label}")
                pos += count
            if len(buf) < end - start:
                buf += proc.stdout.read(end - start - len(buf))
            if len(buf) < end - start - 4 * round(SHORT_TAIL * RATE):
                raise ValueError(f"audio track {track} ends during {cue.label}")
            result.append(levels(np.frombuffer(buf, dtype="<f4", count=min(end - start, len(buf)) // 4)))
        while proc.stdout.read(4 * RATE):
            pass
        if proc.wait():
            raise ValueError(f"cannot decode audio track {track}")
    return np.asarray(result)


def reasons(original, dub):
    """Exploratory review thresholds. Do not turn these into gain corrections."""
    loud, quiet = dub - original
    flags = []
    if abs(loud) >= 8:
        flags.append("louder" if loud > 0 else "softer")
    if quiet <= -20 and dub[1] <= -65 and original[1] > -75:
        flags.append("quieter gaps")
    return flags


def typical(original, dub):
    """How much louder or softer the dub's lines are as a whole: the median change in their
    loud ends. Takes levelled to the actors keep it near 0 dB; 2 dB off is worth a cause."""
    return f"typical line {float(np.median(np.subtract(dub, original)[:, 0])):+.1f} dB"


def review(movie, cues, original, dub):
    tracks = [s for s in probe(movie) if s["codec_type"] == "audio"]
    if original == dub or not (0 <= original < len(tracks) and 0 <= dub < len(tracks)):
        raise ValueError(f"choose distinct audio tracks from {list(range(len(tracks)))}")
    for name, index in [("original", original), ("dub", dub)]:
        tags = tracks[index].get("tags", {})
        print(f"{name} {index}  {tags.get('language', '')}  {tags.get('title', '')}")
    cues = sorted(cues, key=lambda c: c.start)
    a = measure(movie, original, cues)
    b = measure(movie, dub, cues)
    print("Film time   Part / line / voice    Mix dBFS original -> dub (difference)")
    count = 0
    for cue, src, dst in zip(cues, a, b, strict=True):
        flags = reasons(src, dst)
        if not flags:
            continue
        count += 1
        minutes, tenths = divmod(round(cue.start * 10), 600)
        change = "  ".join(f"{key} {x:.1f} -> {y:.1f} ({y - x:+.1f})" for key, x, y in zip(("p90", "p10"), src, dst))
        directed = f"  directed attenuation {cue.attenuation:g} dB" if cue.attenuation else ""
        print(f"{minutes:02}:{tenths / 10:04.1f}  {cue.label} {cue.voice}  {change}  {', '.join(flags)}{directed}")
    print(f"{count} of {len(cues)} windows for review, {typical(a, b)}. Includes music and effects. No changes made.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("movie", type=Path)
    parser.add_argument("source", type=Path, help="job directory or a script.json timed to the movie")
    parser.add_argument("--manifest", type=Path, help="archived parts.json for a job without bulk media")
    parser.add_argument("--dub", type=int, required=True, help="zero-based audio track index")
    parser.add_argument("--original", type=int, required=True, help="zero-based audio track index")
    args = parser.parse_args()
    try:
        review(args.movie, windows(args.source, args.manifest), args.original, args.dub)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
