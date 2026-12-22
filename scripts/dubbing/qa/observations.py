"""Bind each primary hearing to its inputs, source and take timing and immutable evidence."""

import importlib.metadata
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from dubbing import core
from dubbing.casting import voicecast
from dubbing.fileops import exclusive_lock
from dubbing.fileops import file_sha256 as sha
from dubbing.fileops import json_sha256 as identity
from dubbing.fileops import save_checkpoint as save
from dubbing.languages import LANGUAGES, latin
from dubbing.qa import dialogue
from dubbing.rendering import lengths

PROTOCOL = {
    "version": 1,
    "flags": 12,
    "passing_short": 6,
    "passing_long": 6,
    "short_source_s": 1.5,
    "passing_selection": "recording-order round robin; at most two per speaker/stratum, relax only at explicit sparse final freeze",
    "blind_selection": "first four flagged occurrences, first short pass, first longer pass; available counts only",
    "secondary_budget": "one isolated and one contextual hearing per enrolled observation, reader and pinned settings",
    "policy": "observation only; primary repair policy unchanged; semantic and physical risks require director review",
}
DECODING = {"beam_size": 5, "vad_filter": False, "condition_on_previous_text": False, "initial_prompt": None}


def load(path, default=None):
    """Read a saved evidence document, preserving an explicit missing value."""
    return core.load_json(Path(path), default)


def archive(folder, path, kind):
    """Retain content-addressed inputs before ordinary QA can replace them."""
    path, folder = Path(path), Path(folder)
    digest = sha(path)
    relative = Path(kind) / (digest + path.suffix.lower())
    target = folder / relative
    if target.exists():
        if sha(target) != digest:
            raise ValueError("archived input changed")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + f".{os.getpid()}.{time.time_ns()}.tmp")
        shutil.copy2(path, temporary)
        if sha(temporary) != digest:
            raise ValueError("input changed while archiving")
        temporary.replace(target)
    return {"path": relative.as_posix(), "sha256": digest}


def package_version(name):
    """Record runtime package identity without importing a model."""
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def model_identity(ear):
    """Describe the configured primary reader and locally resolved HF revision.

    A legacy hearing cache does not establish its original weight revision. Its
    provenance remains explicitly limited rather than being relabeled as fresh.
    """
    repo = getattr(ear, "MODEL", None) or getattr(ear, "tag", type(ear).__name__)
    revision = None
    resolved = getattr(ear, "resolved_model_path", None)
    try:
        from huggingface_hub import try_to_load_from_cache

        cached = (
            str(resolved)
            if isinstance(resolved, (str, Path))
            else try_to_load_from_cache(str(repo), "config.json", cache_dir=os.environ.get("HF_HUB_CACHE"))
        )
        if isinstance(cached, str) and "snapshots" in Path(cached).parts:
            bits = Path(cached).parts
            revision = bits[bits.index("snapshots") + 1]
    except (ImportError, ValueError, OSError):
        pass
    return {
        "model": str(repo),
        "revision": revision,
        "cache_tag": str(getattr(ear, "tag", "unknown")),
        "compute_type": str(getattr(ear, "compute_type", "unknown")),
        "faster_whisper": package_version("faster-whisper"),
        "ctranslate2": package_version("ctranslate2"),
        "decoding": DECODING,
    }


def physical(wav, script, index, actor, speech=None):
    """Use existing CPU VAD and assembly-equivalent endpoint checks as evidence."""
    from dubbing.qa.take_timing import Policy, safe_end, timing

    if actor is None:
        return {"notes": ["source speech span unresolved"], "source_unknown": True}
    policy = Policy()
    return timing(wav, script["lines"][index], actor, safe_end(script, index, policy), policy, speech=speech)


def cached_spans(folder, kind, binding, detect):
    """A VAD result is reusable only with the same inputs and an intact receipt."""
    path = Path(folder) / f"{kind}-vad" / (identity(binding) + ".json")
    previous = load(path)
    if previous is not None:
        if previous["binding"] != binding or previous["receipt_sha256"] != identity(
            {k: v for k, v in previous.items() if k != "receipt_sha256"}
        ):
            raise ValueError(f"{kind} VAD cache changed")
        return previous["spans"]
    value = {"binding": binding, "spans": detect()}
    value["receipt_sha256"] = identity(value)
    save(path, value)
    return value["spans"]


def source_spans(folder, segments, script, source_sha256):
    """Reuse CPU source VAD for unchanged source bytes, windows and detector settings."""
    lines = [{k: v for k, v in l.items() if k != "actor_end"} for l in script["lines"]]
    binding = {
        "source_sha256": source_sha256,
        "windows": [[l["start"], l["end"]] for l in lines],
        "vad": lengths.SOURCE_VAD,
        "runtime": package_version("faster-whisper"),
    }
    return cached_spans(folder, "source", binding, lambda: lengths.actor_spans(segments["job_id"], lines))


def take_spans(folder, wav, audio_sha256):
    """Reuse CPU take VAD across occurrences and later changes to neighboring audio."""
    from dubbing.qa.take_timing import vad

    binding = {
        "audio_sha256": audio_sha256,
        "vad": lengths.TAKE_VAD,
        "runtime": package_version("faster-whisper"),
    }
    return cached_spans(folder, "take", binding, lambda: vad(wav))


class ObservationStore:
    """Capture evidence around the existing control, without changing its decisions."""

    def __init__(self, folder, part, work, segments, script, ear):
        started = time.perf_counter()
        self.folder, self.part, self.work = Path(folder), part, Path(work)
        self.segments, self.script = segments, script
        self.voices = voicecast.load_voices()
        keys = {l["voice"] for l in script["lines"]}
        keys.update(script.get("render", {}).get("fallback_voices", {}).values())
        keys.update(l["fallback_voice"] for l in script["lines"] if l.get("fallback_voice"))
        self.voice_inputs = {}
        for key in keys:
            reference = voicecast.voice_path(key)
            self.voice_inputs[key] = {
                "specification": self.voices.get(key),
                "sha256": sha(reference) if reference.exists() else None,
            }
        self.source, self.target = core.langs(part)
        self.model = model_identity(ear)
        self.ear, self.resolved_model = ear, getattr(ear, "resolved_model_path", None)
        self.protocol = {**PROTOCOL, "protocol_sha256": identity(PROTOCOL)}
        with exclusive_lock(self.folder / "writer.lock"):
            old = load(self.folder / "protocol.json")
            if old is not None and old != self.protocol:
                raise ValueError("observation protocol changed; use a new study folder")
            if old is None:
                save(self.folder / "protocol.json", self.protocol)
        source = core.JOBS / segments["job_id"] / "vocals.wav"
        self.source_input = {"path": str(source), "sha256": sha(source)}
        # Source-duration strata use detected first-to-last speech, not a window
        # length or a directed actor_end override.
        self.actors = source_spans(self.folder, segments, script, self.source_input["sha256"])
        self.mix = None
        mixed = core.out_dir(segments) / f"{part}.{self.target}.mp4"
        if mixed.exists():
            self.mix = archive(self.folder, mixed, "mixes")
        self.qa_round = load(self.work / "state.json", {}).get("round")
        self.setup_wall_s = time.perf_counter() - started

    def capture(self, index, wav, got, settings, cached, hearing_seconds, primary_cost=None):
        """Archive the current input before best-prior restoration or reroll queuing."""
        started = time.perf_counter()
        resolved = getattr(self.ear, "resolved_model_path", None)
        if resolved and resolved != self.resolved_model:
            self.model = model_identity(self.ear)
            self.resolved_model = resolved
        line = self.script["lines"][index]
        actor = self.actors[index]
        audio = archive(self.folder, wav, "audio")
        context = {
            "part": self.part,
            "index": index,
            "line": line,
            "render": self.script.get("render"),
            "source_lang": self.source,
            "target_lang": self.target,
            "source_audio": self.source_input,
            "source_speech": actor,
            "following_onset": self.script["lines"][index + 1]["start"]
            if index + 1 < len(self.script["lines"])
            else None,
            "captions": self.script.get("captions", []),
            "mix": self.mix,
        }
        if not settings.get("line_ref") or line.get(
            "ref_prefix", self.script.get("render", {}).get("ref_prefix", True)
        ):
            selected = (
                settings.get("fallback_voice")
                or line.get("fallback_voice")
                or self.script.get("render", {}).get("fallback_voices", {}).get(line["voice"], line["voice"])
            )
            context["shared_reference"] = {"voice": selected, **self.voice_inputs.get(selected, {})}
        inputs = {"context_sha256": identity(context), "audio": audio, "settings": settings, "model": self.model}
        inputs["comparison_code_sha256"] = identity(
            [(path.name, sha(path)) for path in (Path(LANGUAGES[self.target].__file__), Path(latin.__file__))]
        )
        oid = identity(inputs)
        path = self.folder / "observations" / (oid + ".json")
        previous = load(path)
        if previous is not None:
            read_observation(self.folder, oid)
            if previous["inputs"] != inputs or previous["raw_hearing"] != got:
                raise ValueError("same pinned observation produced conflicting evidence")
            return oid
        comp = dialogue.comparison(line["text"], got, self.target)
        item = {
            "observation_id": oid,
            "inputs": inputs,
            "context": context,
            "occurrence_id": identity([self.part, index]),
            "qa_round": self.qa_round,
            "mix": self.mix,
            "raw_hearing": got,
            "comparison": comp,
            "semantic_risks": dialogue.semantic_risks(comp, self.target),
            "physical": physical(
                wav,
                self.script,
                index,
                actor,
                speech=take_spans(self.folder, wav, audio["sha256"]) if actor is not None else None,
            ),
            "source_speech_seconds": None if actor is None else actor[1] - actor[0],
            "hearing_cache_hit": bool(cached),
            "primary_cache_provenance": "legacy cache; original revision not independently established"
            if cached
            else "current configured reader",
            "observed_hearing_s": hearing_seconds,
            "primary_cost": primary_cost,
            "cost_note": "hearing wall includes wait/load/transcription; overlapping layers must not be added as active GPU compute",
            "observer_setup_wall_s": self.setup_wall_s,
        }
        with exclusive_lock(self.folder / "writer.lock"):
            previous = load(path)
            if previous is not None:
                if previous["inputs"] != inputs or previous["raw_hearing"] != got:
                    raise ValueError("same pinned observation produced conflicting evidence")
                return oid
            item["created_utc"] = datetime.now(timezone.utc).isoformat()
            item["capture_wall_s"] = time.perf_counter() - started
            item["evidence_sha256"] = identity(item)
            save(path, item)
            index_path = self.folder / "index.json"
            ids = load(index_path, [])
            save(index_path, ids + [oid])
        return oid

    def action(self, oid, outcome, wav):
        """Append the ordinary control action; repeated identical receipts are reused."""
        outcome = {**outcome, "result_audio": archive(self.folder, wav, "audio"), "qa_round": self.qa_round}
        value = {"observation_id": oid, "control": outcome}
        path = self.folder / "actions" / oid / (identity(value) + ".json")
        old = load(path)
        if old is not None and old != value:
            raise ValueError("control action receipt changed")
        if old is None:
            save(path, value)


def read_observation(folder, oid):
    """Reject tampered evidence or archived audio before an audit uses it."""
    folder = Path(folder)
    item = load(folder / "observations" / (oid + ".json"))
    if not item or identity({k: v for k, v in item.items() if k != "evidence_sha256"}) != item.get("evidence_sha256"):
        raise ValueError("observation evidence changed")
    if item["observation_id"] != oid or identity(item["inputs"]) != oid:
        raise ValueError("observation input binding changed")
    audio = item["inputs"]["audio"]
    if sha(folder / audio["path"]) != audio["sha256"]:
        raise ValueError("archived audio changed")
    return item
