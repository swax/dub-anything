"""Check a delivered film before anyone watches it: is the dub in step with the original, are the joins
between its parts clean, does it drop out or clip? Read-only, no model or stems.

    python scripts/qa.py film film.mkv work/jobs/sample

Where no line plays the dub is the original sound, so the two tracks have to match there. The job's
directory (an archived one too) gives the parts' starts and the lines' windows. dub_anything.py run does
this after packaging a dub and puts what it finds in the report.
"""

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from dubbing.core import report_result
from dubbing.jobs.job_state import film_time
from dubbing.media.deliver import name_of, probe
from dubbing.qa.mix_review import split_parts, windows

RATE = 48000
BEFORE, AFTER = 0.35, 0.6  # s around a line's window in which its mix can differ from the original
STRETCH, STRETCHES, FEW = 0.5, 40, 4  # s of a stretch to compare; the loudest so many of a part, and at least so many
SOFT = 1e-6  # mean square (-60 dBFS) under which a stretch says nothing
REACH = 0.25  # s to either side of its place in which the dub is looked for
OFF = 5.0  # ms out of step worth a cause: one AAC frame is 21
ALIKE = 0.7  # how alike the tracks are where no line plays, from 0 to 1
NEAR, SHARP = 0.003, 2.0  # s around a join, how much sharper than the sound beside it a click there is
FAINT = 1e-3  # and the least it bends
JOIN, BRIEF, LEFT = 0.05, 3, 0.05  # s around a join, ms of a dropout there, the part of the original's level left in it
EDGE = 0.03  # s around a line's window in which its fade may still play
STEP, GONE, HEARD = 0.1, 3e-9, 1e-6  # s of a level, mean squares of a silent dub (-85 dBFS) and a heard original
SHORT = 0.5  # s by which one track may end before the other
LEAD_IN = 1024  # empty samples that open an AAC track


class Track:
    """An audio track as mono samples on the film's clock, read from the start to the end."""

    def __init__(self, film, index):
        self.index = index
        self.log = tempfile.TemporaryFile()
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-xerror", "-i", str(film), "-map", f"0:a:{index}",
               "-af", f"astats=measure_perchannel=none:measure_overall=Peak_level,aresample={RATE}:first_pts=0",
               "-ac", "1", "-f", "f32le", "-"]  # fmt: skip
        self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=self.log)

    def read(self, count=None):
        data = self.process.stdout.read(-1 if count is None else 4 * count)
        return np.frombuffer(data[: len(data) // 4 * 4], "<f4")

    def finish(self):
        """The loudest sample of any channel in dBFS, once everything is read."""
        code = self.process.wait()
        self.log.seek(0)
        said = self.log.read().decode("utf-8", "replace")
        if code:
            raise ValueError(f"cannot decode audio track {self.index}: {said.strip().splitlines()[-1:]}")
        found = re.findall(r"Peak level dB: (\S+)", said)
        return float(found[-1]) if found else float("-inf")

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.stdout.close()
        self.process.wait()
        self.log.close()


def delay(film, index):
    """Samples by which everything lies later in a film than in its parts. A dub's AAC opens with 1024 empty ones,
    and only newer versions of ffmpeg allow for them in the file."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", f"a:{index}", "-read_intervals", "%+#1",
           "-show_entries", "stream=codec_name:packet=pts_time", "-of", "json", str(film)]  # fmt: skip
    said = json.loads(subprocess.run(cmd, capture_output=True, encoding="utf-8", check=True).stdout)
    if said["streams"][0]["codec_name"] != "aac":
        return 0
    return LEAD_IN * (1 + round(float(said["packets"][0]["pts_time"]) * RATE / LEAD_IN))


def place(dub, original, free):
    """(ms the dub is late, how alike the two are) over a part's loudest stretches in which no line plays
    (`free`, a sample at a time), or None with too little to compare."""
    size = round(STRETCH * RATE)
    count = min(len(dub), len(original), len(free)) // size
    x, y, clear = (t[: count * size].reshape(count, size) for t in (dub, original, free))
    power = np.square(y, dtype=np.float64).mean(axis=1)
    chosen = np.flatnonzero(clear.all(axis=1) & (power > SOFT))
    chosen = chosen[np.argsort(power[chosen])[-STRETCHES:]]
    if len(chosen) < FEW:
        return None
    x, y = np.diff(x[chosen].astype(np.float64), axis=1), np.diff(y[chosen].astype(np.float64), axis=1)
    n = 2 ** int(np.ceil(np.log2(2 * size)))
    both = np.fft.irfft((np.fft.rfft(x, n) * np.conj(np.fft.rfft(y, n))).sum(axis=0), n)
    reach = round(REACH * RATE)
    near = np.concatenate([both[-reach:], both[: reach + 1]])
    at = int(np.argmax(near))
    alike = near[at] / (np.sqrt(np.square(x).sum() * np.square(y).sum()) + 1e-12)
    return (at - reach) / RATE * 1000, float(alike)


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


def silences(dub, original):
    """Where the dub is digitally silent for 0.3 s or more and the original isn't: (start, end) in s."""
    size = round(STEP * RATE)
    count = min(len(dub), len(original)) // size
    a, b = (np.square(t[: count * size].reshape(count, size), dtype=np.float64).mean(axis=1) for t in (dub, original))
    hole = np.concatenate([[False], (a < GONE) & (b > HEARD), [False]])
    edges = np.flatnonzero(hole[1:] != hole[:-1])
    return [(i * STEP, j * STEP) for i, j in zip(edges[::2], edges[1::2]) if j - i >= 3]


def check(film, job, manifest=None, dub=0, original=1):
    """What is wrong with a dub track, a message each, and one line on the rest."""
    parts = split_parts(job, manifest)
    cues = windows(job, manifest)
    late = delay(film, dub)
    tracks = [Track(film, dub), Track(film, original)]
    half, near = round(0.5 * RATE), round(JOIN * RATE)
    found, lags, tails, clean = [], {}, None, 0
    try:
        for track in tracks:
            track.read(late)  # from here on the film's clock is that of the parts
        for i, (name, start, _) in enumerate(parts):
            begin = round(start * RATE)
            count = round(parts[i + 1][1] * RATE) - begin if i + 1 < len(parts) else None
            ours, theirs = (track.read(count) for track in tracks)
            if count is None and abs(len(ours) - len(theirs)) > SHORT * RATE:
                less = "dub" if len(ours) < len(theirs) else "original"
                found.append(f"the {less} ends {abs(len(ours) - len(theirs)) / RATE:.1f} s before the other track")
            if seen := place(ours, theirs, outside(cues, begin, len(theirs), BEFORE, AFTER)):
                late, alike = seen
                if alike < ALIKE:
                    found.append(f"{name}: where no line plays the dub isn't the original sound ({alike:.2f} alike)")
                else:
                    lags[name] = late
                    if abs(late) > OFF:
                        found.append(f"{name}: the dub is {abs(late):.1f} ms {'late' if late > 0 else 'early'}")
            for a, b in silences(ours, theirs):
                found.append(f"{film_time(start + a)}-{film_time(start + b)}: the dub is silent, the original isn't")
            if tails and min(len(ours), len(theirs), *map(len, tails)) >= half:
                joined = [np.concatenate([t, x[:half]]) for t, x in zip(tails, (ours, theirs))]
                clear = outside(cues, begin - near, 2 * near, EDGE, EDGE)
                if wrong := flaw(*joined, clear):
                    found.append(f"{film_time(start)}: {wrong[0]} where {parts[i - 1][0]} meets {name}")
                else:
                    clean += 1
            tails = [x[-half:].copy() for x in (ours, theirs)]
        peak, theirs = (track.finish() for track in tracks)
    finally:
        for track in tracks:
            track.close()
    if peak >= 0 and peak > theirs:
        found.append(f"the dub clips: it reaches {peak:+.1f} dBFS, the original {theirs:+.1f}")
    step = (
        f"within {max(map(abs, lags.values())):.1f} ms of the original in {len(lags)} parts" if lags else "not measured"
    )
    return found, f"in step: {step}; {clean} clean joins; loudest sample {peak:.1f} dBFS (original {theirs:.1f})"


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


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("film", type=Path)
    parser.add_argument("job", type=Path, help="the job's directory")
    parser.add_argument("--manifest", type=Path, help="parts.json of a job that no longer has its own")
    parser.add_argument("--dub", type=int, help="zero-based audio track (default: every dub of a delivered film)")
    parser.add_argument("--original", type=int, help="zero-based audio track (default: the one after the dubs)")
    args = parser.parse_args()
    rows = []
    try:
        chosen, beside, names = choose(args.film, args.dub, args.original)
        for index in chosen:
            print(f"audio {index} ({names[index]}) beside audio {beside} ({names[beside]})", flush=True)
            found, rest = check(args.film, args.job, args.manifest, index, beside)
            for message in found:
                print(f"! {message}")
            print(rest)
            rows.append({"track": names[index], "found": found, "rest": rest})
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    report_result(film=rows)
