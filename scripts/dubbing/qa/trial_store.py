"""Capture candidate audio and restore the matching take settings after interrupted generation."""

import shutil
import time
from pathlib import Path

from dubbing import core
from dubbing.fileops import file_sha256 as sha
from dubbing.fileops import json_sha256 as identity
from dubbing.fileops import save_checkpoint as save
from dubbing.rendering import generation


class Store:
    """Immutable candidate receipts plus an idempotent audio/metadata restore journal."""

    def __init__(self, folder, wav, rendered_path, lid):
        self.folder, self.wav, self.rendered_path, self.lid = Path(folder), Path(wav), Path(rendered_path), lid
        self.folder.mkdir(parents=True, exist_ok=True)

    def receipt(self, ordinal):
        path = self.folder / str(ordinal) / "candidate.json"
        result = core.load_json(path)
        if result and identity({k: v for k, v in result.items() if k != "receipt_sha256"}) != result.get(
            "receipt_sha256"
        ):
            raise ValueError("archived candidate receipt changed")
        if result and result.get("audio"):
            if sha(self.folder / result["audio"]) != result["sha256"]:
                raise ValueError("archived candidate audio changed")
        return result

    def settled(self):
        generation.require_settled_generation(self.rendered_path.parent)
        pending = core.load_json(self.folder / "pending.json", {})
        if pending:
            ticket = pending.get("generation")
            if not ticket:
                raise generation.UnknownTaskOutcome("Legacy pending child lacks terminal outcome proof")
            outcome = generation.outcome_read(self.rendered_path.parent, Path(ticket["path"]), ticket["attempt"])
            if not generation.outcome_terminal(outcome):
                raise generation.UnknownTaskOutcome(f"Child outcome is unconfirmed: {ticket['path']}")

    def capture(self, ordinal, seed, cost=None, error=None):
        self.settled()
        old = self.receipt(ordinal)
        if old:
            return old
        settings = core.load_json(self.rendered_path, {}).get(self.lid)
        if settings is None:
            raise ValueError("missing matching render metadata")
        folder = self.folder / str(ordinal)
        folder.mkdir(exist_ok=True)
        result = {"ordinal": ordinal, "seed": seed, "settings": settings, "cost": cost or {}, "error": error}
        profiles = core.load_json(self.rendered_path.parent / "shorttakes" / "profiles.json", {})
        if settings.get("seed_profile"):
            result["profile_receipt"] = next(
                (p for p in profiles.values() if p["id"] == settings["seed_profile"]), None
            )
        if isinstance(ordinal, int) and ordinal > 0 and not error:
            receipt = result.get("profile_receipt") or {}
            if (
                settings.get("seed") != seed
                or receipt.get("seed") != seed
                or receipt.get("transport") != "clone_profile_seed"
            ):
                result["error"] = "applied clone-profile seed provenance is missing or mismatched"
        if self.wav.exists() and (ordinal == 0 or settings.get("seed") == seed):
            target = folder / "audio.wav"
            shutil.copy2(self.wav, target)
            result.update(audio=str(target.relative_to(self.folder)), sha256=sha(target))
        result["receipt_sha256"] = identity(result)
        save(folder / "candidate.json", result)
        return result

    def restore(self, ordinal):
        self.settled()
        entry = self.receipt(ordinal)
        if not entry or not entry.get("audio"):
            raise ValueError("candidate has no archived audio")
        journal = self.folder / "restore.json"
        save(journal, {"ordinal": ordinal, "sha256": entry["sha256"], "complete": False})
        source = self.folder / entry["audio"]
        temp = self.wav.with_name(self.wav.name + ".shorttakes.tmp")
        shutil.copy2(source, temp)
        temp.replace(self.wav)
        rendered = core.load_json(self.rendered_path, {})
        rendered[self.lid] = entry["settings"]
        save(self.rendered_path, rendered)
        save(journal, {"ordinal": ordinal, "sha256": entry["sha256"], "complete": True})

    def recover(self):
        self.settled()
        journal = core.load_json(self.folder / "restore.json", {})
        if journal and not journal.get("complete"):
            self.restore(journal["ordinal"])

    def generate(self, ordinal, seed, generate):
        """Never regenerate a receipted take; recover a completed child after interruption."""
        self.settled()
        old = self.receipt(ordinal)
        if old:
            return old
        pending_path = self.folder / "pending.json"
        pending = core.load_json(pending_path, {})
        metrics_path = self.folder / str(ordinal) / "generation-cost.json"
        metrics = core.load_json(metrics_path, {})
        current = core.load_json(self.rendered_path, {}).get(self.lid, {})
        if pending.get("ordinal") == ordinal:
            ticket = pending["generation"]
            outcome = generation.outcome_read(self.rendered_path.parent, Path(ticket["path"]), ticket["attempt"])
            error = outcome.get("error")
            if not outcome.get("success") or current.get("seed") != seed:
                error = error or "completed child lacks matching candidate settings"
            result = self.capture(ordinal, seed, metrics, error)
            self.restore(0)
            return result
        self.restore(0)
        metrics_path.parent.mkdir(exist_ok=True)
        ticket = generation.GenerationOutcome.prepare(
            self.rendered_path.parent,
            metrics_path.with_name("task-outcome.json"),
            baseline={
                "receipt": str((self.folder / "0/candidate.json").resolve()),
                "sha256": sha(self.folder / "0/candidate.json"),
            },
        )
        save(pending_path, {"ordinal": ordinal, "seed": seed, "generation": ticket})
        started = time.perf_counter()
        error = None
        try:
            generate(seed, metrics_path)
        except Exception as exception:
            error = repr(exception)
        # A client exiting does not stop its backend writer. Unknown outcomes
        # escape before either capture or the baseline-restoration finally.
        self.settled()
        outcome = generation.outcome_read(self.rendered_path.parent, Path(ticket["path"]), ticket["attempt"])
        if not outcome.get("success"):
            error = error or outcome.get("error") or "terminal child failure"
        try:
            cost = core.load_json(metrics_path, {})
            cost["process_wall_s"] = time.perf_counter() - started
            return self.capture(ordinal, seed, cost, error)
        finally:
            self.restore(0)
