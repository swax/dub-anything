"""Choose an audio boundary: inside a detected pause, or when the detector finds no nearby speech gap."""

import itertools
import math

import numpy as np

WINDOW = 0.3  # a cut needs this much sustained quiet around it
HOP = 0.05


def _power(audio, lo, hi):
    window = audio[max(lo, 0) : hi]
    return float(np.mean(np.square(window, dtype=np.float64))) if len(window) else 0.0


def pause_cut(audio, rate, start, end):
    """Where to cut inside a detected pause, and how loud the pause is.

    Speech detection misses shouts, wails and lines under music, so a long "pause" can
    hold a whole line. The cut goes to the pause's quietest sustained point when that is
    clearly quieter than its middle. The second value is the pause's loudest sustained
    sound against the speech on its quieter side, in dB: at 0 or above, something in the
    pause is as loud as the dialogue around it and may be a line (or music), so the cut
    needs a review. None when there is nothing to compare."""
    middle = (start + end) / 2
    half = max(1, round(WINDOW / 2 * rate))
    hop = max(1, round(HOP * rate))
    first, last = round(start * rate) + half, round(end * rate) - half
    if last <= first:
        return middle, None
    centers = list(range(first, last + 1, hop))
    powers = [_power(audio, c - half, c + half) for c in centers]
    mid = round(middle * rate)
    at_middle = _power(audio, mid - half, mid + half)
    best = min(range(len(centers)), key=lambda i: (powers[i], abs(centers[i] - mid)))
    # A small fluctuation in constant ambience gives no reason to move the cut.
    cut = centers[best] / rate if powers[best] < at_middle / 4 else middle
    second = round(rate)
    around = [
        p
        for p in (
            _power(audio, round(start * rate) - second, round(start * rate)),
            _power(audio, round(end * rate), round(end * rate) + second),
        )
        if p > 0
    ]
    if not around or max(powers) <= 0:
        return cut, None
    return cut, 10 * float(np.log10(max(powers) / min(around)))


def choose_pause(audio, rate, gaps, calm=1.5, shots=()):
    """Of the pauses near a cut's target, the one to cut in: (start, end, cut, loudness).

    The longest pause that holds nothing as loud as the speech around it, if one lasts
    `calm` seconds; else the longest of them all, whose loudness then asks for a review.
    A pause with a shot change to cut on (shot_cut) counts double: a scene ends in one,
    while a long pause within a single shot is the middle of a scene."""
    scored = []
    for a, b in gaps:
        cut, loud = pause_cut(audio, rate, a, b)
        shot = shot_cut(audio, rate, a, b, shots)
        scored.append(((b - a) * (1 if shot is None else 2), (a, b, cut if shot is None else shot, loud)))
    quiet = [s for s in scored if s[1][3] is not None and s[1][3] < 0 and s[1][1] - s[1][0] >= calm]
    return max(quiet or scored, key=lambda s: s[0])[1]


def shot_cut(audio, rate, start, end, shots):
    """The shot change to cut on inside a detected pause, or None.

    A part that opens on the first frame of a shot doesn't start in the middle of one, and
    the picture's own cut covers a change in the room sound there. The change must stand
    clear of the speech either side, and be at least 6 dB below it: the detector misses
    shouts and lines under music. Of several, the quietest."""
    half = WINDOW / 2

    def power(lo, hi):
        return _power(audio, round(lo * rate), round(hi * rate))

    speech = [p for p in (power(start - 1, start), power(end, end + 1)) if p > 0]
    if not speech:
        return None
    heard = [(power(t - half, t + half), t) for t in shots if start + half <= t <= end - half]
    quiet = [(p, t) for p, t in heard if p < min(speech) / 4]
    return min(quiet)[1] if quiet else None


def quiet_cut(audio, rate, target, radius):
    """Prefer a sustained dip within two seconds. Keep the target on a flat bed."""
    radius = min(radius, 2.0)
    hop = max(1, round(HOP * rate))
    center = round(target * rate)
    half = max(1, round(WINDOW / 2 * rate))
    steps = int(radius * rate / hop)
    candidates = [center + d * hop for d in range(-steps, steps + 1) if half <= center + d * hop <= len(audio) - half]
    if center not in candidates:
        return target

    def power(index):
        return _power(audio, index - half, index + half)

    best = min(candidates, key=lambda index: (power(index), abs(index - center)))
    # A small fluctuation in constant ambience gives no reason to move the cut.
    return best / rate if power(best) < power(center) / 4 else target


def kept_whole(whole, duration, frame):
    """The --whole ranges ("A-B" in seconds) in order, on frame boundaries, ending with the
    audio (`duration` seconds) where they end within a frame of it."""

    def snap(t):
        t = round(round(t / frame) * frame, 3)
        return duration if duration - t < frame else t  # no sliver after it

    found = set()
    for spec in whole:
        try:
            start, end = map(float, spec.split("-"))
            if not 0 <= start < end or not math.isfinite(end):
                raise ValueError
        except ValueError:
            raise ValueError(f"--whole needs a range A-B with 0 <= A < B, got {spec!r}") from None
        start, end = snap(start), snap(end)
        if end <= start:
            raise ValueError(f"--whole {spec} contains no video frames")
        found.add((start, end))
    found = sorted(found)
    if any(a[1] > b[0] for a, b in itertools.pairwise(found)):
        raise ValueError("--whole ranges must not overlap")
    return found


def settled(kept, duration):
    """Whether the ranges kept whole follow each other from the start to the end: no cut is left to find."""
    return [0.0, *(end for _, end in kept)] == [*(start for start, _ in kept), duration]


def plan_cuts(audio, rate, gaps, frame, step, whole=(), shots=()):
    """Return frame-aligned cut times including zero and the exact end of the audio.

    `shots` are the times of the picture's shot changes, to cut on where a pause holds one.

    Print the same review notes for a dry run and an encode. A long pause can
    straddle a protected boundary, or its quietest point can be the last cut.
    In either case the next cut must still advance within this interval.
    """
    if not math.isfinite(frame) or frame <= 0:
        raise ValueError("invalid frame duration")
    if not math.isfinite(step) or step < 2 * frame:
        raise ValueError("--minutes must give a finite duration of at least two video frames")
    duration = len(audio) / rate
    if not duration:
        raise ValueError("empty audio")

    def snap(t):
        return round(round(t / frame) * frame, 3)

    protected = kept_whole(whole, duration, frame)
    bounds = sorted({0.0, duration, *(t for span in protected for t in span)})
    radius = min(30.0, step / 2)
    cuts = [0.0]
    for lo, hi in itertools.pairwise(bounds):
        t = lo + step
        while (lo, hi) not in protected and t < hi - step / 2:
            near = [g for g in gaps if abs((g[0] + g[1]) / 2 - t) <= radius and cuts[-1] < (g[0] + g[1]) / 2 < hi]
            if near:
                a, b, cut, loud = choose_pause(audio, rate, near, shots=shots)
                reason = f"pause {b - a:4.2f}s"
                if cut in shots:
                    reason += ", on a shot change"
                if loud is not None and loud >= 0:
                    reason += f", sound in it {loud:+.0f} dB against the speech around it; review this cut"
            else:
                cut = quiet_cut(audio, rate, t, radius)
                reason = "no detected pause; review this cut"
            cut = snap(cut)
            if not cuts[-1] < cut < hi:
                cut = snap(t)
                reason = "pause outside the available interval; review this cut"
            if not cuts[-1] < cut < hi:
                raise ValueError("--minutes is too short to advance the cut at millisecond precision")
            cuts.append(cut)
            print(f"  cut {cut:7.2f}s  ({reason}, target {t:.0f}s)")
            t = cut + step
        cuts.append(hi)
        if hi < duration:
            print(f"  cut {hi:7.2f}s  (--whole)")
    return cuts
