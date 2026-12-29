"""Set the requested pace and recover the last fitting published take after a failed adjustment."""

import math

from dubbing import core
from dubbing.rendering.lengths import FILL_SPEED, SPEED_EXPONENT, at_speed

REFIT_MARGIN = 0.1  # s; the next take of a line differs from the last by a few tenths at most
ROLL_REACH = 0.2  # s; and so may fit, when the last ran this far past its room at the same pace


def fill_speed(length, end, previous=None, *, power=1.0, measured=True):
    """Choose the next pace from measured speech or a first-take estimate."""
    # A short prediction can still produce long speech. Publish a natural-rate
    # baseline before slowing it; failed first passes expose no measured takes.
    slowest = FILL_SPEED[0] if measured else 1.0
    return min(max((previous or 1.0) * (length / end) ** power, slowest), FILL_SPEED[1])


def refit_pace(speech, room, speed=1.0):
    """The speed to ask for the next take of a line whose last one, asked for at `speed`,
    was measured at `speech` seconds: what brings it REFIT_MARGIN inside its room, or
    fill's fastest when that isn't enough. None when even that would leave it more than
    ROLL_REACH too long, or when nothing was measured."""
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in (speech, room)):
        return None
    if speech <= 0 or room <= 0 or at_speed(speech, FILL_SPEED[1] / speed) > room + ROLL_REACH:
        return None
    wanted = speed * (speech / max(room - REFIT_MARGIN, 0.01)) ** (1 / SPEED_EXPONENT)
    return min(round(wanted + 0.005, 2), FILL_SPEED[1])


def allowed(speed):
    """Whether fill, or the director, may ask for a take at this speed."""
    number = isinstance(speed, (int, float)) and not isinstance(speed, bool)
    return number and math.isfinite(speed) and FILL_SPEED[0] <= speed <= FILL_SPEED[1]


def override_speed(segment, settings, speed):
    """Apply a directed pace instead of fill, preserving natural-rate cache keys."""
    if not allowed(speed):
        raise ValueError(f"line speed must be finite and between {FILL_SPEED[0]} and {FILL_SPEED[1]}")
    speed = round(speed, 2)
    for spec in (segment, settings):
        if speed == 1.0:
            spec.pop("speed", None)
        else:
            spec["speed"] = speed


def fitting_published_pace(requested, published, row):
    """Recover a fitting published pace after an automatic adjustment fails.

    A rejected staged take leaves the old WAV and settings intact. That old
    length cannot tell us how long the rejected adjustment actually was.
    """
    old, new = (published or {}).get("speed", 1.0), requested.get("speed", 1.0)
    if not published or {**requested, "speed": None} != {**published, "speed": None}:
        return None  # only the pace may differ
    speech, room = row.get("speech"), row.get("room")
    if old == new or not allowed(old) or not allowed(new) or speech is None or room is None:
        return None
    return old if 0 < speech <= room - 0.02 < math.inf else None


def record_published_settings(rendered, settings, job, target, started, regen, *, published):
    """Associate settings with takes the backend successfully published."""
    if not published:
        return
    for lid, spec in settings.items():
        wav = core.take_wav(job, lid, target)
        if wav.exists() and (wav.stat().st_mtime >= started - 1 or (regen is not None and lid not in regen)):
            rendered[lid] = spec
