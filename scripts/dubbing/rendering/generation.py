"""Receipts for selected takes generated in a child process.

The parent can reuse or restore audio only after the child has recorded a
terminal event for every submission. A lost response leaves the job blocked.
"""

import hashlib
import json
import os
import pathlib
import uuid

from dubbing.core import load_json
from dubbing.fileops import file_sha256, save_checkpoint


class UnknownTaskOutcome(RuntimeError):
    pass


def outcome_read(work, path, attempt=None):
    """Only a complete child command can authorize a parent's cache mutation."""
    try:
        doc = load_json(pathlib.Path(path))
        valid = (
            doc["version"] == 1
            and doc["work"] == str(pathlib.Path(work).resolve())
            and (attempt is None or doc["attempt"] == attempt)
            and isinstance(doc["attempt"], str)
            and bool(doc["attempt"])
            and doc["phase"] in {"launching", "running", "unknown", "finished"}
            and isinstance(doc["requests"], list)
            and all(isinstance(r, dict) for r in doc["requests"])
        )
        if not valid:
            raise ValueError("outcome identity mismatch")
        return doc
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise UnknownTaskOutcome(f"Unconfirmed generation outcome: {path}") from error


def outcome_terminal(doc):
    return doc.get("phase") == "finished" and all(
        r.get("status") in {"done", "error", "cancelled"}
        and isinstance(r.get("task_id"), str)
        and bool(r["task_id"])
        and isinstance(r.get("event"), dict)
        and r["event"].get("type") == r["status"]
        for r in doc.get("requests", [])
    )


def require_settled_generation(work):
    pointer = pathlib.Path(work) / "shorttakes" / "active-generation.json"
    if not pointer.exists():
        return
    try:
        active = load_json(pointer)
        doc = outcome_read(work, pathlib.Path(active["path"]), active["attempt"])
        if outcome_terminal(doc):
            return
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise UnknownTaskOutcome(f"Unconfirmed generation blocks this job: {pointer}") from error
    raise UnknownTaskOutcome(f"Unconfirmed generation blocks this job: {active['path']}")


class GenerationOutcome:
    """One selected-only child receipt; no backend retries, polling or cancellation."""

    @staticmethod
    def prepare(work, path=None, baseline=None):
        work = pathlib.Path(work).resolve()
        require_settled_generation(work)
        attempt = uuid.uuid4().hex
        path = pathlib.Path(path or work / "shorttakes" / "generation" / attempt / "outcome.json").resolve()
        if path.exists():
            raise UnknownTaskOutcome(f"Keep existing generation evidence: {path}")
        doc = dict(version=1, work=str(work), attempt=attempt, phase="launching", requests=[], baseline=baseline)
        save_checkpoint(path, doc)
        save_checkpoint(work / "shorttakes" / "active-generation.json", dict(path=str(path), attempt=attempt))
        return dict(path=str(path), attempt=attempt)

    def __init__(self, work, ticket):
        self.work, self.path = pathlib.Path(work).resolve(), pathlib.Path(ticket["path"]).resolve()
        active = load_json(self.work / "shorttakes" / "active-generation.json", {})
        if active != dict(path=str(self.path), attempt=ticket["attempt"]):
            raise UnknownTaskOutcome("Generation launch no longer owns the active receipt")
        self.doc = outcome_read(self.work, self.path, ticket["attempt"])
        if self.doc["phase"] != "launching":
            raise UnknownTaskOutcome(f"Do not relaunch an existing child: {self.path}")
        self.doc.update(phase="running", pid=os.getpid())
        self.save()

    def save(self):
        save_checkpoint(self.path, self.doc)

    def unknown(self):
        return any(r["status"] == "unknown" for r in self.doc["requests"])

    def preserve(self, paths):
        if "before" in self.doc:
            return
        rows = []
        for source in dict.fromkeys(pathlib.Path(p) for p in paths):
            if not source.exists():
                continue
            data = source.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            target = self.path.parent / "before" / f"{len(rows):04}-{source.name}"
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if file_sha256(target) != digest or source.read_bytes() != data:
                raise RuntimeError("Before-state changed during preservation")
            rows.append(dict(source=str(source.resolve()), path=str(target.resolve()), sha256=digest))
        self.doc["before"] = rows
        self.save()

    def start_request(self, body):
        if self.unknown():
            raise UnknownTaskOutcome("Do not submit after an unconfirmed task")
        payload = json.dumps(body, sort_keys=True, ensure_ascii=False)
        request = dict(
            status="unknown",
            task_id=None,
            body=json.loads(payload),
            body_sha256=hashlib.sha256(payload.encode()).hexdigest(),
        )
        self.doc["requests"].append(request)
        self.save()  # Must be durable before the POST, including a lost POST response.
        return request

    def task(self, request, task_id):
        if not isinstance(task_id, str) or not task_id:
            raise UnknownTaskOutcome("POST returned no usable task ID")
        request["task_id"] = task_id
        self.save()

    def terminal(self, request, event):
        if not request["task_id"] or event.get("type") not in {"done", "error", "cancelled"}:
            raise UnknownTaskOutcome("Missing explicit terminal task evidence")
        request.update(status=event["type"], event=event)
        self.save()

    def finish(self, error=None):
        self.doc.update(
            phase="unknown" if self.unknown() else "finished",
            success=error is None,
            error=repr(error) if error is not None else None,
        )
        self.save()
