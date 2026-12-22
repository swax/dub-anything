"""Pick eligible candidates and score them with timing and independent hearings."""

import time
from contextlib import contextmanager
from dataclasses import asdict

from dubbing import core
from dubbing.fileops import json_sha256 as identity
from dubbing.fileops import save_checkpoint as save
from dubbing.languages import LANGUAGES
from dubbing.qa import lineqa
from dubbing.qa.take_timing import timing


def fixed_settings(settings):
    return {key: value for key, value in settings.items() if key not in ("seed", "speed", "seed_profile")}


def take_seed(signature, lid, ordinal, base, baseline_seed=None):
    """Stable distinct trial seeds, also avoiding a known seeded baseline."""
    start = (base + int(identity([signature, lid])[:8], 16)) % 2**31
    used = {baseline_seed}
    value = start
    for _ in range(ordinal):
        value = (value + 1) % 2**31
        while value in used:
            value = (value + 1) % 2**31
        used.add(value)
    return value


def choose(candidates, policy):
    """Stable objective choice; a valid baseline survives unsuccessful extra takes."""
    valid = [c for c in candidates if not c["notes"]]
    if not valid:
        return {"ordinal": 0, "unresolved": True, "reason": "No valid take; baseline retained for director review"}
    best = min(valid, key=lambda c: (-c["ratio"], round(c["endpoint_error_s"], 6), c["ordinal"], c["sha256"]))
    baseline = next(c for c in candidates if c["ordinal"] == 0)
    if not baseline["notes"] and best["ordinal"]:
        ratio_gain = best["ratio"] - baseline["ratio"]
        timing_gain = baseline["endpoint_error_s"] - best["endpoint_error_s"]
        if ratio_gain < 0.001 and (ratio_gain < 0 or timing_gain < policy.minimum_timing_gain_s):
            best = baseline
    return {
        "ordinal": best["ordinal"],
        "sha256": best["sha256"],
        "unresolved": False,
        "reason": "Valid transcription/timing; baseline retained unless objectively improved",
    }


def listen(wav, target, ear, heard_path):
    heard = core.load_json(heard_path, {})
    key = f"{ear.tag}:{target}:{lineqa.file_sha(wav)}"
    if key not in heard:
        heard[key] = ear(wav, target)
        save(heard_path, heard)
    return key, heard[key]


@contextmanager
def qa_cost(folder, ear):
    """Retain original and resumed QA costs instead of replacing them with cache hits."""
    started = time.perf_counter()
    try:
        yield
    finally:
        path = folder / "qa-cost-history.json"
        history = core.load_json(path, [])
        history.append(
            {
                "time_ns": time.time_ns(),
                "model_wait_load_s": ear.load_s,
                "transcription_s": ear.hear_s,
                "wall_s": time.perf_counter() - started,
                "model": ear.tag,
            }
        )
        save(path, history)
        save(
            folder / "qa-cost.json",
            {
                "runs": len(history),
                "model_wait_load_s": sum(r["model_wait_load_s"] for r in history),
                "transcription_s": sum(r["transcription_s"] for r in history),
                "wall_s": sum(r["wall_s"] for r in history),
            },
        )


def measure(store, entry, line, actor, limit, policy, target, ear, heard_path, room=None):
    if not entry.get("audio"):
        return {**entry, "notes": [entry.get("error") or "no candidate audio"], "ratio": 0, "endpoint_error_s": None}
    wav = store.folder / entry["audio"]
    evidence_path = store.folder / str(entry["ordinal"]) / "evidence.json"
    evidence_key = identity(
        {
            "receipt": entry["receipt_sha256"],
            "line": line,
            "actor": actor,
            "limit": limit,
            "legal_room_s": room,
            "policy": asdict(policy),
            "target": target,
            "model": ear.tag,
        }
    )
    old = core.load_json(evidence_path, {})
    if old.get("evidence_key") == evidence_key:
        return old
    checked = timing(wav, line, actor, limit, policy, room=room)
    key, got = listen(wav, target, ear, heard_path)
    notes, ratio = LANGUAGES[target].compare(line["text"], got)
    failures = checked["notes"] + notes + ([entry["error"]] if entry.get("error") else [])
    if fixed_settings(entry["settings"]) != fixed_settings(store.receipt(0)["settings"]):
        failures.append("candidate was made with different fixed render settings")
    result = {
        **entry,
        "timing": checked,
        "got": got,
        "hearing_key": key,
        "ratio": ratio,
        "notes": failures,
        "endpoint_error_s": checked["endpoint_error_s"],
        "evidence_key": evidence_key,
    }
    save(evidence_path, result)
    return result
