"""Read and update jobs, lock runs and track scripts through concurrent edits."""

import contextlib
import json
import os
import time

from dubbing import core
from dubbing.core import job_dir, job_layout, load_json, part_dir, save_json, split_dir, use_job
from dubbing.fileops import try_lock
from dubbing.jobs import job_tools
from dubbing.languages import PAIR


def job_file(slug):
    return job_dir(slug) / "job.json"


FLAT = (
    "made before a job kept its work in its own folder (its parts were work/<slug>-NN, its "
    "cast the shared work/voices.json): this version can't run, clean up or re-deliver it. "
    "Its job.json and report are all it reads; make a new job to dub the video again"
)


def load_job(slug, flat_ok=False):
    job = load_json(job_file(slug))
    if not job:
        raise SystemExit(f"no job {slug!r} (scripts/dub_anything.py new <video>)")
    if job.get("slug") != slug:
        raise SystemExit(f"{slug}: job.json belongs to another job")
    if job_layout(slug) == "flat" and not flat_ok:
        raise SystemExit(f"{slug}: {FLAT}")
    # The job's cast is the one every tool reads and writes, here and in the tools it starts.
    use_job(slug)
    job_tools.ENV["DUB_JOB"] = slug
    return job


def save_job(job):
    save_json(job_file(job["slug"]), job)


def hold_file(slug):
    """The delivery hold's marker (cmd_hold): its text is the director's reason."""
    return job_dir(slug) / "delivery-hold"


def held(job):
    """The reason delivery is held, or None when it isn't."""
    path = hold_file(job["slug"])
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8").strip() or "held by the director"


def job_langs(job):
    """(source, target) of a job; jobs made before the pair was recorded are Japanese -> English."""
    return tuple(job.get("langs", PAIR))


def parts(job):
    pj = load_json(split_dir(job["slug"]) / "parts.json")
    return pj["parts"] if pj else []


def parts_so_far(job):
    """The parts a split that is still running, or was stopped, has finished."""
    pj = load_json(split_dir(job["slug"]) / core.PARTIAL_SPLIT)
    return pj["parts"] if pj else []


class ScriptError(Exception):
    """A part's script.json that can't be used as it is right now."""


UNREADABLE = {}  # part -> why its script can't be read, as ready() last found it


def load_script(name):
    """A part's script.json, or None before there is one. ScriptError when it isn't
    valid JSON or has no list of lines: the director's slip, or their editor caught
    mid-write, so callers wait for it rather than stop."""
    try:
        script = load_json(part_dir(name) / "script.json")
    except ValueError as error:
        raise ScriptError(f"{name}: script.json isn't valid JSON ({error})") from error
    if script is not None and not (isinstance(script, dict) and isinstance(script.get("lines"), list)):
        raise ScriptError(f'{name}: script.json needs a "lines" list')
    return script


def write_json(path, data):
    """Write a file only when its contents change, and then in one step (core.save_json)."""
    text = json.dumps(data, ensure_ascii=False, indent=1)
    if core.read_text(path) != text:
        core.save_text(path, text)


def job_dir_of(name):
    seg = load_json(part_dir(name) / "segments.json")
    return core.JOBS / seg["job_id"] if seg else None


def film_time(seconds):
    seconds = round(seconds, 1)  # first, or 59.96 s would read 0:00:60.0
    return f"{int(seconds // 3600)}:{int(seconds % 3600 // 60):02d}:{seconds % 60:04.1f}"


def original_only(p):
    try:
        script = load_script(p["name"])
    except ScriptError:
        return False
    return script is not None and not script["lines"]


def drafted(p):
    return (part_dir(p["name"]) / "draft.json").exists()


def problem(job, text):
    job_tools.log(f"PROBLEM: {text}")
    job.setdefault("problems", [])
    if text not in job["problems"]:
        job["problems"].append(text)
        save_job(job)
    return False


def ready(p):
    """Whether the director has marked the part's script ready (or left it original).
    A script that can't be read isn't ready, and why is kept in UNREADABLE."""
    try:
        script = load_script(p["name"])
    except ScriptError as error:
        UNREADABLE[p["name"]] = str(error)
        return False
    UNREADABLE.pop(p["name"], None)
    return script is not None and (not script["lines"] or bool(script.get("ready")))


@contextlib.contextmanager
def only_run(slug, what="run"):
    """One run per job: a second one would render the same parts, write over the
    first one's states and deliver twice. The lock is the operating system's, so it
    goes with the process that holds it, however it ends."""
    home = job_dir(slug)
    home.mkdir(parents=True, exist_ok=True)
    with open(home / "run.lock", "a+") as lock:
        try:
            try_lock(lock)
        except BlockingIOError:
            owner = load_json(home / "run.owner", {})
            who = f" ({owner['what']}, pid {owner['pid']}, since {owner['since']})" if owner else ""
            raise SystemExit(
                f"{slug}: another dub_anything.py is working on this job{who}: "
                f"follow it with status {slug}, or stop it before starting another"
            ) from None
        save_json(home / "run.owner", {"what": what, "pid": os.getpid(), "since": time.strftime("%m-%d %H:%M")})
        yield
