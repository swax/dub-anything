"""Choose an audio boundary when the detector finds no nearby speech gap."""

import numpy as np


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
