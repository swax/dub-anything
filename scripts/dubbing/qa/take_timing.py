"""Physical checks shared by candidate selection and the optional QA observer.

Speech end, audible end and padded duration answer different questions.
None of these measurements selects a take or queues a repair.
"""

import math
from dataclasses import dataclass

import numpy as np
import soundfile as sf

from dubbing.rendering import lengths


@dataclass(frozen=True)
class Policy:
    version: int = 1
    max_actor_s: float = 1.5
    overflow_s: float = 0.3
    boundary_buffer_s: float = 0.05
    short_by_s: float = 0.5
    minimum_timing_gain_s: float = 0.1
    clip_run_ms: float = 0.5


def render_room(script, index, policy):
    """Exactly the concise room used by lengths.fit_rows, before onset protection."""
    return lengths.room(script["lines"], index, policy.overflow_s)


def safe_end(script, index, policy):
    line = script["lines"][index]
    next_dub = script["lines"][index + 1]["start"] if index + 1 < len(script["lines"]) else math.inf
    end = min(line["start"] + render_room(script, index, policy), next_dub - policy.boundary_buffer_s)
    for caption in script.get("captions", []):
        if caption["end"] > line["start"]:
            end = min(end, max(line["start"], caption["start"] - policy.boundary_buffer_s))
    return end


def vad(wav):
    return lengths.speech_spans(wav, lengths.TAKE_VAD)


def timing(wav, line, actor, limit, policy, speech=None, room=None):
    """Assembly-equivalent trim, actual VAD, clipping and protected-onset checks."""
    x, sr = sf.read(wav, dtype="float32", always_2d=True)
    notes = []
    if not len(x) or not np.isfinite(x).all():
        return {"notes": ["empty or nonfinite audio"], "endpoint_error_s": None}
    envelope = np.abs(x).max(axis=1)
    first, last, audible = lengths.trim_bounds(envelope, sr)
    spans = vad(wav) if speech is None else speech
    if audible is None or not spans:
        return {"notes": ["no measured speech"], "endpoint_error_s": None}
    trim_start = first / sr
    length = (last - first) / sr
    room = line["end"] - line["start"] + policy.overflow_s if room is None else room
    actual_end = line["start"] + max(b for _, b in spans) - trim_start
    audible_end = max(actual_end, line["start"] + audible / sr - trim_start)
    if audible_end > limit:
        notes.append("speech crosses safe end or protected onset")
    if length > room:
        notes.append("padded take exceeds normal concise room")
    if line["start"] + actor[1] - actual_end > policy.short_by_s:
        notes.append("speech ends too far before actor")
    longest = 0
    for channel in x.T:
        hot = np.abs(channel) >= 1 - 1 / 32768
        edges = np.flatnonzero(np.diff(np.r_[False, hot, False].astype(np.int8)))
        if len(edges):
            longest = max(longest, int((edges[1::2] - edges[::2]).max()))
    if longest / sr * 1000 >= policy.clip_run_ms:
        notes.append("clipped full-scale run")
    return {
        "notes": notes,
        "trim_start_s": float(trim_start),
        "trimmed_length_s": float(length),
        "actual_end": float(actual_end),
        "audible_end": float(audible_end),
        "endpoint_method": "VAD speech end; audible activity is gated separately",
        "safe_end": limit,
        "legal_room_s": room,
        "vad": spans,
        "peak": float(envelope.max()),
        "clipped_run_ms": longest / sr * 1000,
        "endpoint_error_s": abs(actual_end - line["start"] - actor[1]),
    }
