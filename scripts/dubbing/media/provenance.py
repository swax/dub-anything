"""Identify the dub separately from the original movie and its encoder."""

import datetime
import pathlib
import subprocess

from dubbing import ROOT
from dubbing.languages import NAMES, PAIR

TOOL = "Dub Anything"


def checkout_commit():
    """An exported copy may sit inside an unrelated Git checkout."""
    try:
        checkout, head = subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL, text=True
        ).splitlines()
    except (OSError, subprocess.CalledProcessError, ValueError):
        return "unknown"
    return head if pathlib.Path(checkout).resolve() == ROOT.resolve() else "unknown"


def dub_metadata(director_model=None, voice_models=None, *, pair=PAIR, voices=("actor",), default="actor"):
    """The same structured tags go into the MKV, the job receipt and the report."""
    commit = checkout_commit()
    return {
        "DUB_TOOL": TOOL,
        "DUB_ANYTHING_VERSION": f"git-{commit[:12]}" if commit != "unknown" else "unknown",
        "DUB_ANYTHING_COMMIT": commit,
        "DUB_DATE": datetime.datetime.now(datetime.timezone.utc).date().isoformat(),
        "DUB_DIRECTOR_MODEL": director_model or "unknown",
        "DUB_VOICE_MODELS": voice_models or "unknown",
        "DUB_SOURCE_LANGUAGE": pair[0],
        "DUB_TARGET_LANGUAGE": pair[1],
        "DUB_VOICE_MODES": ", ".join(sorted(voices, key=lambda v: v != default)),
    }


def summary(tags):
    """A player may expose only the standard Comment field."""
    if tags.get("DUB_TOOL") != TOOL:
        return None
    try:
        source = NAMES[tags["DUB_SOURCE_LANGUAGE"]]
        target = NAMES[tags["DUB_TARGET_LANGUAGE"]]
        version, date = tags["DUB_ANYTHING_VERSION"], tags["DUB_DATE"]
        director, speech = tags["DUB_DIRECTOR_MODEL"], tags["DUB_VOICE_MODELS"]
    except KeyError:  # partial or older tags
        return None
    parts = [f"Dubbed with {TOOL}" + (f" ({version})" if version != "unknown" else ""), f"{source} to {target}"]
    if director != "unknown":
        parts.append(f"AI direction by {director}")
    if speech not in ("unknown", "original audio only"):
        parts.append("Speech by " + speech.replace("omnivoice", "OmniVoice"))
    return " · ".join([*parts, date])


def container_tags(metadata, source_tags):
    """Keep the source comment, refreshing only a summary we wrote on a previous delivery."""
    previous = {key.upper(): value for key, value in source_tags.items()}
    if previous.get("COMMENT") and previous["COMMENT"] != summary(previous):
        return metadata
    comment = summary(metadata)
    return {**metadata, "COMMENT": comment} if comment else metadata
