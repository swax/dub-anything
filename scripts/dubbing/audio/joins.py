"""Let the film's own sound run on across the joins between the parts of a dub.

Every part is split and exported on its own, so its sound isn't whole at either end. The backend stops it with the
picture (ffmpeg -shortest), and a sound that the rounding of the cut made a fraction of a millisecond longer loses the
encoder's last frame altogether, up to 23 ms. Nearly half the parts did, and the film dropped out for that long. The
encoder also starts a part from nothing, so its first few milliseconds aren't exact.

Where no line plays the dub is the original sound, so the assembly lays the source's over the last and first
milliseconds of the parts, in one piece from one part into the next (restore). A line that reaches the join keeps
it out, since the actor may be speaking there. A voice_free stretch has faded back to the original by the end of
its part. media.py mend does the same in a film delivered before.
"""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from dubbing.audio.ambience import dialogue_mask
from dubbing.audio.voice_free import RATE

EDGE = 0.01  # s at the end and start of a part to take from the source
SMEAR, FADE = 0.003, 0.005  # s by which an encoder blurs a flaw's edges, and s of the crossfade beyond that
SIDE = 0.5  # s of sound to look at on either side of a join
BESIDE, REACH = 0.25, 200  # s beside a flaw to line the two up by, and samples they can be off
ALIKE = 0.9  # how alike they have to be there, from 0 to 1
LEAST = 0.0015  # s that a part has lost: the times of its ends are each rounded to 1 ms


@dataclass
class Part:
    mix: Path
    start: float  # s in the source
    duration: float  # s
    lines: list
    out: Path  # where its whole mix goes


def mono(sound):
    """One channel, as loud as ffmpeg makes it."""
    return sound.sum(axis=1) * np.sqrt(0.5)


def beside(dub, theirs):
    """(samples the original plays later in the dub, its gain there, how alike they are) over one stretch of both."""
    x, y = mono(dub), mono(theirs)
    bends, others = np.diff(x)[REACH:-REACH], np.diff(y)
    late = max(range(-REACH, REACH + 1), key=lambda k: np.dot(bends, others[REACH - k :][: len(bends)]))
    x = x[REACH:-REACH]
    y = y[REACH - late :][: len(x)]
    both = np.dot(x, y)
    return late, both / (np.dot(y, y) + 1e-12), both / (np.sqrt(np.dot(x, x) * np.dot(y, y)) + 1e-12)


def match(dub, theirs, first, last):
    """The same on the better side of a flaw that lies between two samples: a line may play on the other."""
    side = round(BESIDE * RATE)
    sides = slice(first - side, first - REACH), slice(last + REACH, last + side)
    return max((beside(dub[s], theirs[s]) for s in sides), key=lambda found: found[2])


def over(count, first, last):
    """How much of the original to lay over `count` samples: all of it from first to last, then less and less."""
    inner, outer = round(SMEAR * RATE), round((SMEAR + FADE) * RATE)
    n = np.arange(count)
    return np.clip(np.minimum(n - first + outer, last + outer - n) / (outer - inner), 0, 1)[:, None]


def ends(path):
    """Where a file's sound ends (s), as the file has it; None where it doesn't say. FFmpeg 8 plays the silence
    that fills the last packet of an MP4, older versions stop here."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=start_time,duration",
           "-of", "csv=p=0", str(path)]  # fmt: skip
    said = subprocess.run(cmd, capture_output=True, encoding="utf-8", check=True).stdout.strip().split(",")
    return None if "N/A" in said else sum(map(float, said))


def piece(path, start, seconds):
    """A file's sound from a time on (samples x channels), silent where it has none, and how many samples it lacks.
    By its timestamps: read from the middle, a file's sound may start up to a packet late."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-i", str(path), "-t", f"{seconds:.3f}",
           "-map", "0:a:0", "-af", f"aresample={RATE}:first_pts=0", "-ac", "2", "-f", "f32le", "-"]  # fmt: skip
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    count = round(seconds * RATE)
    end = ends(path)
    own = count if end is None else min(count, max(0, round((end - start) * RATE)))
    sound = np.frombuffer(raw, "<f4").reshape(-1, 2).astype(np.float64)[:own]
    lost = count - len(sound)
    return np.concatenate([sound, np.zeros((lost, 2))]), lost


def across(source, a, b):
    """The source's sound around the join of two parts, as it has to play there, how much of it, and how many s the
    first part has lost. None where the join is best left as it is."""
    if min(a.duration, b.duration) < SIDE:
        return None
    side, edge = round(SIDE * RATE), round(EDGE * RATE)
    (tail, lost), (head, _) = piece(a.mix, a.duration - SIDE, SIDE), piece(b.mix, 0, SIDE)
    dub, theirs = np.concatenate([tail, head]), piece(source, b.start - SIDE, 2 * SIDE)[0]
    first, last = side - max(edge, min(lost, side // 3)), side + edge
    late, gain, alike = match(dub, theirs, first, last)
    if alike < ALIKE:  # lines on both sides, or too quiet to tell: fill a lost end, but trust a whole one
        if lost < LEAST * RATE:
            return None
        late, gain = 0, 1.0
    end = round(a.duration * RATE)
    spoken = np.concatenate([dialogue_mask(a.lines, end - side, end, RATE), dialogue_mask(b.lines, 0, side, RATE)])
    return np.roll(theirs, late, axis=0) * gain, over(2 * side, first, last) * (1 - spoken), lost / RATE


def write(part, before, after):
    """A copy of a part's mix at its whole length with the source's sound at its two joins, or the mix itself when
    both are left as they are."""
    import soundfile as sf

    if not (before or after):
        return part.mix
    side = round(SIDE * RATE)
    sound, _ = piece(part.mix, 0, part.duration)
    for join, here, there in ((before, slice(None, side), slice(side, None)), (after, slice(-side, None), slice(side))):
        if join:
            theirs, weight, _ = join
            sound[here] += weight[there] * (theirs[there] - sound[here])
    part.out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(part.out, np.clip(sound, -1, 1), RATE, subtype="PCM_24")
    return part.out


def restore(source, parts):
    """The parts' mixes with the source's sound running on across their joins. A single part has none."""
    with ThreadPoolExecutor(4) as pool:
        joins = list(pool.map(lambda pair: across(source, *pair), zip(parts, parts[1:])))
        paths = list(pool.map(write, parts, [None, *joins], [*joins, None]))
    if joins:
        short = [1000 * join[2] for join in joins if join and join[2] >= LEAST]
        said = f" ({len(short)} parts had lost up to {max(short):.0f} ms of their end)" if short else ""
        print(f"  the film's own sound runs on across {len(joins) - joins.count(None)} of {len(joins)} joins{said}")
    return paths
