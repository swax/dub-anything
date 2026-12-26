"""Whether a take is as high as its actor: a clone sometimes comes out as somebody else.

The words are right, so transcribing the take can't show it: a mother's line comes
out in a man's voice, or a salesman speaks an octave up. qa.py lines gives a take
that is OFF semitones or more from both the actor's own line and the actor's usual
pitch a fresh one, and keeps whichever comes nearer. Whichever of the two it is
nearer counts, so an excited line may be high and a flat reading of it may not be.

What the actors' lines measure is kept in <part>/pitch.json. A voice's usual pitch is
the median over the job's parts measured so far, and takes FEW lines to know.
"""

import collections
import math
import statistics

from dubbing import core
from dubbing.audio import pitch
from dubbing.casting.voicecast import voice_clips

OFF = 6.0  # semitones (docs/research/quality.md#finding-30)
FEW = 3


def semitones(hz, other):
    return 12 * math.log2(hz / other)


def window(line):
    return f"{line['start']:.2f}-{line['end']:.2f}"


def measure(name, lines):
    """The pitch (Hz or None) of each line as its actor speaks it, or None without the part's
    separated voices. Only windows not measured before are listened to."""
    job = (core.segments_of(name) or {}).get("job_id")
    vocals = job and core.JOBS / job / "vocals.wav"
    if not vocals or not vocals.is_file():
        return None
    path = core.part_dir(name) / "pitch.json"
    saved = core.load_json(path, {})
    if saved.get("job") != job:
        saved = {}
    known = {w: hz for w, _, hz in saved.get("lines", [])}
    rows = []
    for line in lines:
        w = window(line)
        hz = known[w] if w in known else pitch.median(*pitch.read(vocals, line["start"], line["end"]))
        rows.append([w, line["voice"], hz and round(hz, 1)])
    if rows != saved.get("lines"):
        core.save_json(path, {"job": job, "lines": rows})
    return [hz for _, _, hz in rows]


def usual(name):
    """{voice: Hz} over the lines measured so far in the job, or in this part when it has no job."""
    slug = core.job_of(name)
    pool = collections.defaultdict(list)
    for part in core.part_names(slug) if slug else [name]:
        for _, voice, hz in core.load_json(core.part_dir(part) / "pitch.json", {}).get("lines", []):
            if hz:
                pool[voice].append(hz)
    return {voice: statistics.median(hz) for voice, hz in pool.items() if len(hz) >= FEW}


def of_reference(spec):
    """The pitch of a voice's reference clips together, or None without the audio they were cut from."""
    clips = [(core.vocals_wav(clip), a, b) for clip, a, b in voice_clips(spec) if core.segments_of(clip)]
    if not clips or not all(path.is_file() for path, _, _ in clips):
        return None
    return pitch.median(*(pitch.read(*clip) for clip in clips))


class Actors:
    """How high a part's actors speak, to hold its takes against."""

    def __init__(self, name, lines):
        self.voices = [line["voice"] for line in lines]
        self.lines = measure(name, lines)
        self.usual = usual(name) if self.lines else {}

    def off(self, i, wav):
        """(semitones, what to print) for a take of line i in somebody else's pitch; (0, None) for one
        that is near enough, or that there is nothing to hold against."""
        normal = self.usual.get(self.voices[i])
        hz = pitch.median(*pitch.read(wav)) if normal else None
        if not hz:
            return 0, None
        own = self.lines[i]
        away = min((semitones(hz, p) for p in (own, normal) if p), key=abs)
        if abs(away) < OFF:
            return 0, None
        here = f"{own:.0f} Hz here and " if own else ""
        return round(abs(away), 1), (
            f"{hz:.0f} Hz, {abs(away):.0f} semitones {'above' if away > 0 else 'below'} the actor "
            f"({here}{normal:.0f} Hz usually)"
        )
