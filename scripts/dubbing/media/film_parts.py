"""The parts of a finished dub: where they and their lines lie in the film, which of its tracks are dubs, and what
is wrong in the sound where two parts meet. qa.py film and qa.py mix check by it, and media.py mend repairs."""

import json
import math
from dataclasses import dataclass

import numpy as np

from dubbing.media.deliver import name_of, probe

RATE = 48000
SOFT = 1e-6  # mean square (-60 dBFS) under which a stretch says nothing
GONE = 3e-9  # mean square of a silent dub (-85 dBFS)
NEAR, SHARP = 0.003, 2.0  # s around a join, how much sharper than the sound beside it a click there is
FAINT = 1e-3  # and the least it bends
JOIN, BRIEF, LEFT = 0.05, 3, 0.05  # s around a join, ms of a dropout there, the part of the original's level left in it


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
            # At least one frame of qa.py mix's levels.
            start, end = line["start"], line["end"]
            if not (0 <= start < end and math.isfinite(end)) or round(end * 16000) - round(start * 16000) < 1024:
                raise ValueError(f"{label}: expected a finite dialogue window of at least 64 ms")
            result.append(Window(start + offset, end + offset, label, line["voice"], line.get("attenuate_db", 0)))
    if not result:
        raise ValueError("no dialogue windows")
    return result


def choose(film, dub=None, original=None):
    """The dub tracks to check, the original's and all their names. A delivered film's tags say how many dubs
    come before the original."""
    info = probe(film)
    names = [
        f"{s.get('tags', {}).get('language', '')} {name_of(s)}".strip()
        for s in info["streams"]
        if s["codec_type"] == "audio"
    ]
    dubs = len([v for v in info["format"].get("tags", {}).get("DUB_VOICE_MODES", "").split(",") if v.strip()])
    if dub is None and not dubs or original is None and not dubs:
        raise ValueError("this film doesn't say which tracks are dubs: give --dub and --original")
    chosen, beside = [dub] if dub is not None else list(range(dubs)), dubs if original is None else original
    if beside in chosen or not all(0 <= i < len(names) for i in [*chosen, beside]):
        raise ValueError(f"choose distinct audio tracks from {list(range(len(names)))}")
    return chosen, beside, names


def sharpness(x):
    """How much sharper the sound bends within 3 ms of the middle of x than it does beside it."""
    bends = np.abs(np.diff(np.asarray(x, np.float64), 3))
    middle, r = len(bends) // 2, round(NEAR * RATE)
    beside = np.concatenate([bends[: middle - r], bends[middle + r :]])
    return float(bends[middle - r : middle + r].max() / max(np.percentile(beside, 99.9), FAINT))


def outside(cues, begin, count, before, after):
    """Which of `count` samples from `begin` on lie outside every line's window and the s around it."""
    clear = np.ones(count, bool)
    for cue in cues:
        a, b = round((cue.start - before) * RATE) - begin, round((cue.end + after) * RATE) - begin
        clear[max(a, 0) : max(b, 0)] = False
    return clear


def dropout(dub, original, floor=SOFT):
    """The longest time that the dub is gone and the original isn't, as its first and last sample, or None: under
    BRIEF, or where the original's mean square is under `floor`."""
    size = RATE // 1000
    count = min(len(dub), len(original)) // size
    a, b = (np.square(t[: count * size].reshape(count, size), dtype=np.float64).mean(axis=1) for t in (dub, original))
    gone = (b > GONE) & (a < LEFT**2 * b)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], gone, [0]]))).reshape(-1, 2)
    if not len(edges) or b.mean() < floor:
        return None
    first, last = max(edges, key=lambda e: e[1] - e[0])
    return (int(first) * size, int(last) * size) if last - first >= BRIEF else None


def flaw(dub, original, clear=1, floor=SOFT):
    """What is wrong in the middle of two pieces of sound, where parts meet: its name, first and last sample.
    None where nothing is. `clear` is 0 for the samples near the middle in which a line plays."""
    middle, near, sharp = len(dub) // 2, round(JOIN * RATE), round(NEAR * RATE)
    beside = slice(middle - near, middle + near)
    if gap := dropout(dub[beside] * clear, original[beside] * clear, floor):
        first, last = (middle - near + edge for edge in gap)
        return f"{1000 * (last - first) // RATE} ms of silence", first, last
    here, there = sharpness(dub), sharpness(original)
    if here > SHARP and here > SHARP * there:
        return "a click", middle - sharp, middle + sharp
    return None
