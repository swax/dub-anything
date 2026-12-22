"""Record director decisions and report evidence for each reviewed sample."""

from pathlib import Path

from dubbing.fileops import json_sha256 as identity
from dubbing.fileops import save_checkpoint as save
from dubbing.qa import observations, sampling


def recommendation(item, readings):
    """Classify evidence conservatively without certifying speech or choosing a take."""
    physical_notes = item["physical"].get("notes", [])
    risks = item["semantic_risks"]
    isolated = [r for r in readings if r["crop_kind"] == "isolated"]
    if item["physical"].get("source_unknown"):
        category = "unresolved source speech evidence"
    elif physical_notes:
        category = "physical timing or signal defect requires review"
    elif risks:
        category = "suspected word or meaning defect requires review"
    elif not item["comparison"]["notes"]:
        category = "passing control; review for missed defects"
    elif any(not r["comparison"]["notes"] for r in isolated):
        category = "probable recognition disagreement; director confirmation required"
    else:
        category = "unresolved"
    return {
        "category": category,
        "physical_reasons": physical_notes,
        "semantic_risks": risks,
        "production_action": "none; audit only",
        "listener_preference": None,
        "director_verdict": None,
    }


def decision_binding(item, readings):
    """An occurrence review includes wording/source/window and secondary settings."""
    return identity(
        {
            "observation": item["observation_id"],
            "inputs": item["inputs"],
            "secondary": sorted(identity({k: v for k, v in r.items() if k != "cache_hit"}) for r in readings),
        }
    )


def secondary_readings(folder, oid):
    """Verify saved secondary evidence before a report or review uses it."""
    folder = Path(folder)
    item = observations.read_observation(folder, oid)
    readings = []
    for path in sorted((folder / "secondary" / oid).glob("*.json")):
        value = observations.load(path)
        bound = {k: v for k, v in value.items() if k not in ("cache_hit", "evidence_sha256")}
        if (
            identity(bound) != value.get("evidence_sha256")
            or value["observation_id"] != oid
            or value["context_sha256"] != item["inputs"]["context_sha256"]
        ):
            raise ValueError("secondary evidence binding changed")
        readings.append(value)
    return readings


def record_decision(folder, oid, verdict, note, readings):
    """Save a director's evidence judgment separately from listener preference.

    ``no_defect_found`` records a bounded negative review, especially for sampled
    passing controls; it does not establish acting quality or certify speech.
    This approves no production take. A changed hearing/model/context binding
    leaves the prior decision archived and marks it stale in the audit report.
    """
    if (
        verdict not in {"supported_defect", "probable_recognition_issue", "no_defect_found", "unresolved"}
        or not note.strip()
    ):
        raise ValueError("a supported verdict and explanatory note are required")
    item = observations.read_observation(folder, oid)
    value = {"observation_id": oid, "binding": decision_binding(item, readings), "verdict": verdict, "note": note}
    save(Path(folder) / "decisions" / oid / (identity(value) + ".json"), value)
    return value


def report(folder):
    """Write a review queue; never interpret recognizer agreement as approval."""
    folder = Path(folder)
    enrolled = sampling.enroll(folder)
    if not enrolled.get("frozen"):
        raise ValueError("freeze enrollment before reporting triage")
    all_items = [observations.read_observation(folder, oid) for oid in observations.load(folder / "index.json", [])]
    by_occurrence = {}
    for item in all_items:
        by_occurrence.setdefault(item["occurrence_id"], []).append(item)
    rows = []
    for oid in enrolled["observations"]:
        item = observations.read_observation(folder, oid)
        readings = secondary_readings(folder, oid)
        decisions = [observations.load(p) for p in sorted((folder / "decisions" / oid).glob("*.json"))]
        binding = decision_binding(item, readings)
        for decision in decisions:
            decision["current_evidence"] = decision["binding"] == binding
        amendments = []
        for other in by_occurrence[item["occurrence_id"]]:
            other_id = other["observation_id"]
            if other_id != oid:
                if other["occurrence_id"] == item["occurrence_id"]:
                    amendments.append(
                        {
                            "observation_id": other_id,
                            "context_changed": other["inputs"]["context_sha256"] != item["inputs"]["context_sha256"],
                        }
                    )
        rows.append(
            {
                "observation": item,
                "secondary": readings,
                "recommendation": recommendation(item, readings),
                "director_decisions": decisions,
                "subsequent_observations": amendments,
                "control_actions": [observations.load(p) for p in sorted((folder / "actions" / oid).glob("*.json"))],
            }
        )
    value = {
        "enrollment_sha256": enrolled["enrollment_sha256"],
        "cases": rows,
        "scope": "observational; avoided repairs are counterfactual, not measured GPU savings",
    }
    save(folder / "triage-report.json", value)
    return value
