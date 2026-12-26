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


def override_speed(segment, settings, speed):
    """Apply a directed pace instead of fill, preserving natural-rate cache keys."""
    if (
        isinstance(speed, bool)
        or not isinstance(speed, (int, float))
        or not math.isfinite(speed)
        or not FILL_SPEED[0] <= speed <= FILL_SPEED[1]
    ):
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
    if not published or {k: v for k, v in requested.items() if k != "speed"} != {
        k: v for k, v in published.items() if k != "speed"
    }:
        return None
    old, new = published.get("speed", 1.0), requested.get("speed", 1.0)
    if (
        any(
            isinstance(s, bool)
            or not isinstance(s, (int, float))
            or not math.isfinite(s)
            or not FILL_SPEED[0] <= s <= FILL_SPEED[1]
            for s in (old, new)
        )
        or old == new
    ):
        return None
    speech, room = row.get("speech"), row.get("room")
    if speech is None or room is None or not all(math.isfinite(x) for x in (speech, room)):
        return None
    return old if 0 < speech <= room - 0.02 else None


def published_remix_paces(ids, settings, rendered, rows, directed=()):
    """A complete fitting publication usable after automatic fill is exhausted.

    Only pace may differ from the requested settings. A new reference, quality
    setting or directed pace still needs synthesis, and every take must fit.
    """
    by_index = {row["i"]: row for row in rows}
    paces = {}
    for index, lid in enumerate(ids):
        requested, published = settings.get(lid), rendered.get(lid)
        row = by_index.get(index, {})
        if (
            not requested
            or not published
            or {k: v for k, v in requested.items() if k != "speed"}
            != {k: v for k, v in published.items() if k != "speed"}
        ):
            return None
        old, new = published.get("speed", 1.0), requested.get("speed", 1.0)
        if any(
            isinstance(s, bool)
            or not isinstance(s, (int, float))
            or not math.isfinite(s)
            or not FILL_SPEED[0] <= s <= FILL_SPEED[1]
            for s in (old, new)
        ) or (lid in directed and old != new):
            return None
        speech, room = row.get("speech"), row.get("room")
        if (
            speech is None
            or room is None
            or not all(math.isfinite(x) for x in (speech, room))
            or not 0 < speech <= room - 0.02
        ):
            return None
        paces[lid] = old
    return paces or None


def record_published_settings(rendered, settings, job, target, started, regen, *, published, selected=None):
    """Associate settings with takes the backend successfully published."""
    if not published:
        return
    for lid, spec in settings.items():
        if selected is not None and lid not in selected:
            continue
        wav = core.take_wav(job, lid, target)
        if wav.exists() and (wav.stat().st_mtime >= started - 1 or (regen is not None and lid not in regen)):
            rendered[lid] = spec
