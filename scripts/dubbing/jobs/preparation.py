"""Split the source, prepare batches and create voice variants for directed parts."""

import subprocess
import time

from dubbing.core import ROOT, langs, load_json, logs_dir, part_dir, split_dir, update_json, voice_part
from dubbing.jobs import job_state, job_tools
from dubbing.jobs.directed_script import ACTOR_RENDER, derived_script, subtitles_only
from dubbing.languages import PAIRS

PREP_CHUNK = 4  # parts prepped, separated and drafted together, after the first part


def split(job):
    """Cut the source into parts, preparing the finished ones while the rest encode:
    on a machine without a hardware encoder a film can take an hour and more to
    split, and the director can start on the first drafts after minutes."""
    pdir = split_dir(job["slug"])
    if (pdir / "parts.json").exists():
        return True
    before = job_state.parts_so_far(job)
    try:
        import faster_whisper  # noqa: F401

        py = [job_tools.PY]
    except ImportError:
        py = job_tools.UV + ["--python", "3.12", "--with", "faster-whisper", "python"]
    cmd = py + [
        "scripts/media.py",
        "split",
        job["video"],
        "--minutes",
        str(job["split"]["minutes"]),
        "--out",
        str(pdir),
    ]
    for w in job["split"]["whole"]:
        cmd += ["--whole", w]
    run = job_tools.ToolRun(job, "split", cmd, "split")
    try:
        early = True  # until there's a reason to leave the rest to the ordinary loop
        while run.running():
            early = early and not job_tools.pause_requested()
            ps = job_state.parts_so_far(job) if early else []
            ps = [] if recut(before, ps) else ps
            # The second recognisers follow each batch of drafts: the director needs both together.
            second(job, ps)
            step = prepare_step(job, ps) if ps else "done"
            early = early and step != "failed"
            if step != "busy":
                time.sleep(2)
    except BaseException:
        run.stop()
        raise
    if not run.finish()[0]:
        return False
    if names := recut(before, job_state.parts(job)):
        folders = ", ".join(str(part_dir(n)) for n in names)
        (pdir / "parts.json").unlink()  # the next run looks again
        return job_state.problem(job, f"the cuts changed after these parts were prepared, delete them first: {folders}")
    return True


def recut(before, ps):
    """The prepared parts an earlier, unfinished split cut at other times: their drafts
    belong to another stretch of the film."""
    was = {p["name"]: (p["start"], p["end"]) for p in before}
    return [
        p["name"]
        for p in ps
        if was.get(p["name"], (p["start"], p["end"])) != (p["start"], p["end"])
        and (part_dir(p["name"]) / "segments.json").exists()
    ]


def prep_chunk(ps):
    """The parts to prepare next: the first part to dub on its own, so the director
    can start on it, then PREP_CHUNK at a time in film order. Each chunk is prepped,
    separated and drafted before the next starts, so drafts keep coming while the
    models still load once per chunk."""
    todo = [p for p in ps if not job_state.original_only(p) and not job_state.drafted(p)]
    return todo[: PREP_CHUNK if any(job_state.drafted(p) for p in ps) else 1]


def prepare_step(job, ps):
    """One unit of preparation, run whenever no part is ready to render: prep one
    part of the current chunk, or separate, read the captions of or draft the
    chunk. Returns 'busy', 'done' or 'failed'."""
    chunk = prep_chunk(ps)
    if not chunk:
        return "done"
    names = [p["name"] for p in chunk]
    label = names[0] if len(names) == 1 else f"{names[0]}..{names[-1].rsplit('-', 1)[-1]}"
    for p in chunk:
        if not (part_dir(p["name"]) / "segments.json").exists():
            src, tgt = job_state.job_langs(job)
            ok, out, result = job_tools.tool(
                job,
                f"prep {p['name']}",
                [job_tools.PY, "scripts/dub.py", "prep", p["file"], "--source", src, "--target", tgt]
                + (["--subtitles-only"] if subtitles_only(job) else []),
                f"prep-{p['name']}",
            )
            if not ok and result.get("no_speech"):
                # No speech at all (a silent channel card): nothing to dub, so it stays original.
                part_dir(p["name"]).mkdir(parents=True, exist_ok=True)
                job_state.write_json(part_dir(p["name"]) / "script.json", {"lines": []})
                job_tools.log(f"{p['name']}: no speech, left original")
                return "busy"
            if not ok:
                job_state.problem(job, f"prep {p['name']} failed: {job_tools.last_error(out)}")
                return "failed"
            return "busy"
    todo = [n for n in names if not (job_state.job_dir_of(n) / "separator.json").exists()]
    if todo:
        if not job_tools.tool(job, f"separate {label}", job_tools.SEPARATE + todo, f"separate-{label}")[0]:
            job_state.problem(job, "audio.py separate failed (see its log)")
            return "failed"
        return "busy"
    for n in names:
        if job.get("captions") and not (part_dir(n) / "subs.json").exists():
            extra = {"open": ["--open"], "auto": ["--auto"]}.get(job["captions"], [])
            if not job_tools.tool(job, f"subs {n}", job_tools.SUBS + [n] + extra, f"subs-{n}")[0]:
                job_state.problem(job, f"media.py subs failed on {n}")
                return "failed"
            return "busy"
    if not job_tools.tool(job, f"draft {label}", [job_tools.PY, "scripts/audio.py", "draft"] + names, f"draft-{label}")[
        0
    ]:
        job_state.problem(job, "audio.py draft failed (see its log)")
        return "failed"
    return "busy"


def draft_rest(job, ps):
    """Prepare every part that has no draft yet, the second recognisers following each
    batch. Returns 'done' or 'failed'."""
    step = "busy" if prep_chunk(ps) else "done"
    while step == "busy":
        step = prepare_step(job, ps)
        second(job, ps)
    return step


def collect_second(job):
    """Record a finished secondary transcription without starting another batch."""
    proc = job_tools.SECOND_RUN.get(job["slug"])
    if not proc or proc[0].poll() is None:
        return
    # Done either way: a failure is reported once, not retried every pass.
    job["second"] = sorted(set(job.get("second", [])) | set(proc[1]))
    job_state.save_job(job)
    if proc[0].returncode:
        job_state.problem(job, f"audio.py second failed (see {proc[2].name}); run it by hand if you need its opinions")
    proc[2].close()
    job_tools.SECOND_RUN.pop(job["slug"])


def second(job, ps):
    """audio.py second on the CPU, in the background: the director reads its log while directing."""
    collect_second(job)
    if job["slug"] in job_tools.SECOND_RUN:
        return
    # A part the director left original (credits, a commercial block) has no lines to check:
    # minutes of song or advertising would only cost CPU.
    todo = [
        p["name"]
        for p in ps
        if (part_dir(p["name"]) / "draft.json").exists()
        and p["name"] not in job.get("second", [])
        and not job_state.original_only(p)
    ]
    if todo:
        logs = logs_dir(job["slug"])
        logs.mkdir(parents=True, exist_ok=True)
        f = open(logs / f"second-{time.strftime('%H%M%S')}.log", "w", encoding="utf-8")
        job_tools.log(f"audio.py second over {len(todo)} parts in the background (CPU)")
        job_tools.SECOND_RUN[job["slug"]] = (
            subprocess.Popen(job_tools.SECOND + todo, cwd=ROOT, env=job_tools.ENV, stdout=f, stderr=subprocess.STDOUT),
            todo,
            f,
        )


def unread(job, ps):
    """The parts whose picture is still to be read for signs before delivery."""
    return [p["name"] for p in ps if job.get("signs") and not (part_dir(p["name"]) / "signs.json").exists()]


def signs(job, ps):
    """media.py signs over the whole job in the background, on the CPU beside the renders.
    It waits for the last draft, which the director needs first; the scan also leaves out
    text that repeats a draft's dialogue. Returns 'busy' while it runs, 'failed' when it
    ended with parts unread, else 'done'."""
    slug = job["slug"]
    run = job_tools.SIGNS_RUN.get(slug)
    if run and run.running():
        return "busy"
    if run:
        run.finish()
        job_tools.SIGNS_RUN[slug] = None  # tried: only a new run starts it again
    left = unread(job, ps)
    if not left or prep_chunk(ps):
        return "done"
    if slug not in job_tools.SIGNS_RUN:
        job_tools.SIGNS_RUN[slug] = job_tools.ToolRun(
            job, f"signs of {len(left)} parts in the background (CPU)", job_tools.SIGNS + [slug], "signs"
        )
        return "busy"
    text = f"media.py signs failed on {', '.join(left)} (see {logs_dir(slug) / 'signs.log'})"
    if text not in job.get("problems", []):
        job_state.problem(job, text)
    return "failed"


def background(job, ps):
    """What runs on the CPU beside the renders: the second opinions of new drafts, then
    the scan for signs. Each call collects what has ended and starts what is due.
    Returns signs()'s answer."""
    second(job, ps)
    return signs(job, ps)


def variant(job, p, voice):
    """The voice's work folder for part p, set up (script, VoiceStudio job, stems); None if it isn't ready."""
    name = voice_part(p["name"], voice)
    base = part_dir(p["name"])
    script = job_state.load_script(p["name"])
    if voice == "actor":
        want = {**ACTOR_RENDER, "line_ref": PAIRS[langs(p["name"])]["line_ref"]}
        if load_json(base / "rendered.json"):
            # Rendered before "cast_lines" existed: dub.py reads it missing as off, and
            # writing it would change the script's record and render the part again.
            want.pop("cast_lines")

        def complete(current):
            # Complete it before the first render, so dub.py doesn't change the script under
            # it: on the file as it is now, which the director may have saved again since.
            if not current or not current.get("lines") or all(k in current.get("render", {}) for k in want):
                return None
            return {**current, "render": {**want, **current.get("render", {})}}

        if script["lines"] and any(k not in script.get("render", {}) for k in want):
            try:
                update_json(base / "script.json", complete)
            except ValueError as error:
                raise job_state.ScriptError(f"{p['name']}: script.json isn't valid JSON ({error})") from error
        return name
    work = part_dir(name)
    work.mkdir(parents=True, exist_ok=True)
    job_state.write_json(work / "script.json", derived_script(script, voice))
    if not script["lines"]:
        return name
    if not (work / "segments.json").exists():
        # Same audio as the actor's part: a fork of its VoiceStudio job shares its media
        # and stems, with nothing uploaded or separated again.
        ok, out, _ = job_tools.tool(job, f"fork {name}", [job_tools.PY, "scripts/dub.py", "fork", name], f"fork-{name}")
        if not ok:
            job_state.problem(job, f"fork {name} failed: {job_tools.last_error(out)}")
            return None
    if (job_state.job_dir_of(p["name"]) / "separator.json").exists() and not (
        job_state.job_dir_of(name) / "separator.json"
    ).exists():
        # Uploaded before forks, and stopped before its stems were shared.
        job_state.problem(job, f"{name}: no separated stems; remove {work / 'segments.json'} to fork {p['name']} again")
        return None
    return name
