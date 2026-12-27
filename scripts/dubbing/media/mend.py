"""Mend the gaps and clicks where the parts of a delivered dub meet, and leave the rest of the film as it is.

    python scripts/media.py mend film.mkv work/jobs/sample [--out mended.mkv]

Every part of a dub is encoded alone. A film assembled before 2026-12-27 can lack the last 23 ms of one, and the
first few of the next aren't exact (docs/directing/package.md, "Where parts meet"). Where no line plays the
original sound belongs there. This encodes a few seconds around such a join with it and takes over only the packets
the repair reaches, three to eight. Each is filled up to the size of the one it replaces, so nothing in the file
moves and no other sound is encoded a second time.

The job's directory (an archived one too) gives the parts' starts and the lines' windows. Without --out it only
says what it would do. Check the copy with qa.py film before it takes the film's place.
"""

import argparse
import mmap
import shutil
import subprocess
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from dubbing.jobs.job_state import film_time
from dubbing.media import aac
from dubbing.media.aac import RATE, SAMPLES
from dubbing.qa.film import choose, flaw, outside
from dubbing.qa.mix_review import split_parts, windows

AROUND = 120  # packets before and after a join to work on: 2.6 s
START = 0.01  # s at the start of a part to take from the original too
SMEAR, FADE = 0.003, 0.005  # s by which the encoder blurs a flaw's edges, and s of the crossfade beyond that
BESIDE, REACH = 0.25, 200  # s beside a flaw to line the original up with, and samples it can be off
ALIKE = 0.9  # how alike the two have to be there, from 0 to 1
RATES = (256, 224, 192, 176, 160, 144, 128, 112, 96, 80, 64, 56, 48, 40, 32, 24)  # kb/s for a packet, best first
USUAL = 192  # kb/s whose choice of windows all of them have to share
MISS = 0.25  # the part of the sound's level by which new packets may miss it
SEGMENT, CLUSTER, CHECKSUM = 0x18538067, 0x1F43B675, 0xBF  # elements of a Matroska file
BLOCK = 1 << 24  # bytes to compare at a time
ATONCE = 4  # joins to work on at a time


def elements(data, at, end):
    """The Matroska elements between two positions: (ID, where its content starts, where it ends)."""
    while at < end:
        numbers = []
        for marker in (0, 1):  # the ID counts with the bit that marks its length, the size without
            n = 9 - data[at].bit_length()
            if n > 8:
                raise ValueError("not a Matroska file, or a damaged one")
            numbers.append(int.from_bytes(data[at : at + n], "big") - marker * (1 << 7 * n))
            at += n
        kind, size = numbers
        if at + size > end:
            raise ValueError("a Matroska file with an element of unknown size, or a damaged one")
        yield kind, at, at + size
        at += size


def checksums(data):
    """(where it is stored, where what it covers starts, where that ends) for the checksum of every cluster."""
    for kind, first, end in elements(data, 0, len(data)):
        for inner, a, b in elements(data, first, end) if kind == SEGMENT else ():
            if inner == CLUSTER:
                child, stored, after = next(elements(data, a, b))
                if child == CHECKSUM:
                    yield stored, after, b


def places(film, data, track):
    """Where each packet of an audio track lies in the file, as (position, size), and by how many packets the
    first one plays after the film's start: 0, or -1 where the file allows for the encoder's lead-in."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", f"a:{track}", "-show_entries", "packet=pts_time,size,pos",
           "-of", "csv=p=0", str(film)]  # fmt: skip
    rows = [
        row.split(",")[:3]
        for row in subprocess.run(cmd, capture_output=True, encoding="utf-8", check=True).stdout.split()
    ]
    begin = round(float(rows[0][0]) * RATE / SAMPLES)
    out = []
    for k, (time, size, at) in enumerate(rows, begin):
        at = int(at)
        # A block: the track's number in one byte, two of time, the flags, then the packet unless several share it.
        if abs(float(time) - k * SAMPLES / RATE) > 0.002 or not data[at] & 0x80 or data[at + 3] & 6:
            raise ValueError(f"audio track {track} isn't the 48 kHz AAC that media.py assemble makes")
        out.append((at + 4, int(size)))
    return out, begin


def original(film, track, first, count):
    """The original's sound from a sample of the film on (samples x channels)."""
    start = first / RATE
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0, start - 3):.3f}", "-copyts", "-i", str(film),
           "-map", f"0:a:{track}", "-af", f"aresample={RATE},atrim=start={start:.6f}:end={start + count / RATE:.6f}",
           "-ac", "2", "-f", "f32le", "-"]  # fmt: skip
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    out = np.frombuffer(raw, "<f4").reshape(-1, 2).astype(np.float64)[:count]
    return np.concatenate([out, np.zeros((count - len(out), 2))])


def mono(sound):
    """One channel, as loud as ffmpeg makes it for qa.py film."""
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


def repaired(dub, theirs, first, last):
    """The dub with the original between two samples, and the first and last one that changed. None where a line
    plays on both sides and there is nothing to line the original up with."""
    side = round(BESIDE * RATE)
    sides = [slice(first - side, first - REACH), slice(last + REACH, last + side)]
    late, gain, alike = max((beside(dub[s], theirs[s]) for s in sides), key=lambda found: found[2])
    if alike < ALIKE:
        return None
    inner, outer = round(SMEAR * RATE), round((SMEAR + FADE) * RATE)
    n = np.arange(len(dub))
    weight = np.clip(np.minimum(n - first + outer, last + outer - n) / (outer - inner), 0, 1)
    changed = np.flatnonzero(weight)
    sound = dub + weight[:, None] * (np.roll(theirs, late, axis=0) * gain - dub)
    return sound, int(changed[0]), int(changed[-1])


def replacements(old, sound, first, last):
    """(index, packets) to put in place of some of the packets `old` so that they play `sound`, which differs from
    theirs between two samples only. None when nothing fits."""
    lead = 2  # packets whose sound lacks what comes before them
    tried = {kbps: [None] * lead + new for kbps, new in aac.encode(sound[lead * SAMPLES :], RATES).items()}
    shapes = {kbps: [None] * lead + [aac.window(p) for p in packets[lead:]] for kbps, packets in tried.items()}
    usual = shapes[USUAL]
    # Old and new overlap at both ends, so the last packet before each change-over needs the same window in both.
    agree = [shape is not None and shape == aac.window(p) for shape, p in zip(usual, old)]
    a = next((k for k in range(first // SAMPLES - 1, lead, -1) if agree[k - 1]), None)
    b = next((k for k in range(last // SAMPLES, len(old) - 1) if agree[k]), None)
    if a is None or b is None:
        return None
    new = []
    for k in range(a, b + 1):
        fits = (aac.filled(tried[kbps][k], len(old[k])) for kbps in RATES if shapes[kbps][k] == usual[k])
        new.append(next((packet for packet in fits if packet), None))
    return None if None in new else (a, new)


def wrong(dub, theirs, join):
    """What qa.py film finds at a join, however quiet the place is: its name, first and last sample, or None."""
    a = join - RATE // 2
    found = flaw(*(mono(x[a : a + RATE]) for x in (dub, theirs)), floor=0)
    return found and (found[0], a + found[1], a + found[2])


def mend(old, dub, theirs, join, first, last):
    """(index, packets) that put the original between two samples of the packets `old`, or why there are none."""
    if not (found := repaired(dub, theirs, first, last)):
        return "the original doesn't match the dub beside it"
    sound, first, last = found
    if not (found := replacements(old, sound, first, last)):
        return "no packets of the same size fit"
    at, new = found
    result = aac.decode([*old[:at], *new, *old[at + len(new) :]])
    reach = slice(at * SAMPLES, (at + len(new) + 1) * SAMPLES)
    if np.square(result[reach] - sound[reach]).mean() > MISS**2 * np.square(sound[reach]).mean():
        return "the new packets don't keep its sound"
    return f"there would still be {found[0]}" if (found := wrong(result, theirs, join)) else (at, new)


def survey(film, job, data, track, other, manifest=None):
    """What to exchange in a dub track: (position, old packet, new packet) each. Says what is at each join."""
    parts, cues = split_parts(job, manifest), windows(job, manifest)
    packets, begin = places(film, data, track)

    def look(meeting):
        """What is wrong at one join, in words, and what to exchange there."""
        (before, _, _), (name, start, _) = meeting
        join = round(start * RATE) + SAMPLES  # in the dub's own samples: its first 1024 are the encoder's lead-in
        k = max(1, join // SAMPLES - AROUND)
        here = packets[k : join // SAMPLES + AROUND]
        old = [data[at : at + size] for at, size in here]
        dub = aac.decode(old)
        theirs = original(film, other, (begin + k) * SAMPLES, len(dub))
        join -= k * SAMPLES
        if not (found := wrong(dub, theirs, join)):
            return None
        said, first, last = found
        # Up to the first line after the flaw, if there is one, and not into its first sounds.
        clear = outside(cues, (k - 1) * SAMPLES + first, max(last, join + round(START * RATE)) - first, 0, 0)
        free = first + (len(clear) if clear.all() else int(np.argmin(clear)))
        end = free if clear.all() else max(last, free - round((SMEAR + FADE) * RATE))
        done = mend(old, dub, theirs, join, first, end) if free >= last else "a line plays there"
        level = 10 * np.log10(np.square(theirs[first - RATE // 4 : last + RATE // 4]).mean() + 1e-12)
        said = f"{film_time(start)}: {said} where {before} meets {name}, in sound at {level:.0f} dBFS"
        if isinstance(done, str):
            return f"{said}: left, {done}", []
        at, new = done
        return f"{said}: {len(new)} packets", [(here[at + i][0], old[at + i], p) for i, p in enumerate(new)]

    flaws, changes = 0, []
    with ThreadPoolExecutor(ATONCE) as pool:
        for found in filter(None, pool.map(look, zip(parts, parts[1:]))):
            flaws += 1
            changes += found[1]
            print(found[0], flush=True)
    print(f"flaws at {flaws} of {len(parts) - 1} joins, {len(changes)} packets to exchange")
    return changes


def write(film, data, out, changes):
    """Copy the film, exchange the packets, renew the checksums over them, and make sure nothing else differs."""
    shutil.copyfile(film, out)
    with open(out, "r+b") as file, mmap.mmap(file.fileno(), 0) as copy:
        meant = [(at, at + len(new)) for at, _, new in changes]
        for at, old, new in changes:
            if len(old) != len(new) or copy[at : at + len(old)] != old:
                raise ValueError("a packet isn't where it was")
            copy[at : at + len(new)] = new
        for stored, first, end in checksums(data):
            if any(first <= at < end for at, _, _ in changes):
                if data[stored : stored + 4] != zlib.crc32(data[first:end]).to_bytes(4, "little"):
                    raise ValueError("a checksum in the film is wrong already")
                copy[stored : stored + 4] = zlib.crc32(copy[first:end]).to_bytes(4, "little")
                meant.append((stored, stored + 4))
        copy.flush()
        edges = [0, *(edge for place in sorted(meant) for edge in place), len(data)]
        for first, end in zip(edges[::2], edges[1::2]):
            for at in range(first, end, BLOCK):
                if data[at : min(at + BLOCK, end)] != copy[at : min(at + BLOCK, end)]:
                    raise ValueError("the copy differs where it shouldn't")
    print(f"wrote {out}: it differs in {len(changes)} packets and {len(meant) - len(changes)} checksums")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("film", type=Path)
    parser.add_argument("job", type=Path, help="the job's directory")
    parser.add_argument("--out", type=Path, help="write a mended copy of the film here")
    parser.add_argument("--manifest", type=Path, help="parts.json of a job that no longer has its own")
    parser.add_argument("--dub", type=int, help="zero-based audio track (default: every dub of a delivered film)")
    parser.add_argument("--original", type=int, help="zero-based audio track (default: the one after the dubs)")
    args = parser.parse_args()
    if args.out and args.out.exists():
        parser.error(f"{args.out} exists already")
    try:
        chosen, other, names = choose(args.film, args.dub, args.original)
        with open(args.film, "rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            changes = []
            for track in chosen:
                print(f"audio {track} ({names[track]}) beside audio {other} ({names[other]})", flush=True)
                changes += survey(args.film, args.job, data, track, other, args.manifest)
            if args.out and changes:
                try:
                    write(args.film, data, args.out, changes)
                except BaseException:
                    args.out.unlink(missing_ok=True)
                    raise
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
