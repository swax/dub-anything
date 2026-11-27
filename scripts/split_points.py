"""Choose an audio boundary: inside a detected pause, or when the detector finds no nearby speech gap."""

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


def choose_pause(audio, rate, gaps, calm=1.5):
    """Of the pauses near a cut's target, the one to cut in: (start, end, cut, loudness).

    The longest pause that holds nothing as loud as the speech around it, if one lasts
    `calm` seconds; else the longest of them all, whose loudness then asks for a review."""
    scored = [(a, b, *pause_cut(audio, rate, a, b)) for a, b in gaps]
    quiet = [s for s in scored if s[3] is not None and s[3] < 0 and s[1] - s[0] >= calm]
    return max(quiet or scored, key=lambda s: s[1] - s[0])


def quiet_cut(audio, rate, target, radius):
    """Prefer a sustained dip within two seconds. Keep the target on a flat bed."""
    radius = min(radius, 2.0)
    hop = max(1, round(0.05 * rate))
    center = round(target * rate)
    half = max(1, round(0.15 * rate))
    steps = int(radius * rate / hop)
    candidates = [center + d * hop for d in range(-steps, steps + 1) if half <= center + d * hop <= len(audio) - half]
    if center not in candidates:
        return target

    def power(index):
        window = audio[index - half : index + half]
        return float(np.mean(np.square(window, dtype=np.float64)))

    best = min(candidates, key=lambda index: (power(index), abs(index - center)))
    # A small fluctuation in constant ambience gives no reason to move the cut.
    return best / rate if power(best) < power(center) / 4 else target
