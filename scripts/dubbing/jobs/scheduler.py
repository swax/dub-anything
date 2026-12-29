"""Coordinate the job loop, prioritizing ready renders and collecting background work."""

import time

from dubbing.core import load_json, part_dir, voice_part
from dubbing.jobs import delivery, fingerprints, job_state, job_tools, preparation, progress, reporting
from dubbing.jobs.directed_script import subtitles_only
from dubbing.runtime import backend

UNREADABLE_GRACE = 60  # s a script may stay unreadable before run --watch stops for the director
RETRY = ("render failed", "lineqa failed")  # problems a new run retries; the rest wait for a script change


def cmd_run(args):
    job = job_state.load_job(args.slug)
    with job_state.only_run(job["slug"], "run --watch" if args.watch else "run"):
        try:
            return run_job(args, job)
        finally:
            if args.slug in job_tools.SECOND_RUN:
                # The watcher may have reloaded the job or saved a delivery since startup.
                preparation.collect_second(job_state.load_job(args.slug))


def run_job(args, job):
    if not subtitles_only(job) and not backend.ensure():
        raise SystemExit("the VoiceStudio backend won't start (scripts/backend.py status)")
    if not preparation.split(job):
        return job_state.problem(job, "media.py split failed") or 2
    ps = job_state.parts(job)
    job.pop("problems", None)
    job_state.save_job(job)
    # A later failure on a previously blocked part is new, including the same
    # failure after the director has changed its script.
    known = retry_blocked(job, ps)
    seen, new_block, held_logged, unreadable = set(), False, None, {}
    while True:
        job_tools.pause_checkpoint()
        step, blocked, fresh, signs = render_pass(job, ps, seen)
        new_block |= bool(fresh - known)
        # A script that can't be read may be a save in progress: the part waits. One
        # that stays that way is the director's to fix, like any blocked part.
        unreadable = {name: unreadable.get(name, time.time()) for name in job_state.UNREADABLE}
        for name, since in unreadable.items():
            if (name, job_state.UNREADABLE[name]) not in seen:
                seen.add((name, job_state.UNREADABLE[name]))
                job_tools.log(f"WAITING {job_state.UNREADABLE[name]}")
            if not args.watch or time.time() - since >= UNREADABLE_GRACE:
                blocked = new_block = True
        if step == "done":
            # Nothing is ready to render: prepare the next batch.
            step = preparation.prepare_step(job, ps)
        if step == "failed":
            return 2
        busy = step == "busy"
        if signs == "failed":
            blocked = new_block = True
        elif signs == "busy" and not busy and not args.watch:
            job_tools.SIGNS_RUN[job["slug"]].process.wait()  # nothing else is left to do
            continue
        if not all_final(job, ps):
            # A part is at work again (its script changed): say once more when it's all
            # final, or a director waiting for that line to release the hold waits on silence.
            held_logged = None
        elif reason := job_state.held(job):
            # Everything is rendered and checked: the director audits it before it's packaged.
            if reason != held_logged:
                job_tools.log(
                    f"every part is final; delivery held ({reason}): "
                    f"scripts/dub_anything.py hold {job['slug']} --release to deliver"
                )
                held_logged = reason
            if not args.watch and not busy:
                return 0
        else:
            try:
                return package(job, ps)
            except job_state.ScriptError as error:  # saved again just as everything was final
                job_tools.log(f"WAITING {error}")
                continue
        if not blocked:
            new_block = False  # the director fixed it since: nothing left to stop for
        # A block stops the run once nothing else is left to do. Until then the other
        # ready parts render and the rest prepares: stopping at once left a ready part
        # unrendered and three parts undrafted while the director fixed one line.
        if blocked and not busy and (new_block or not args.watch):
            for name in unreadable:
                job_state.problem(job, job_state.UNREADABLE[name])
            job_tools.log("waiting on the director: see scripts/dub_anything.py status " + job["slug"])
            reporting.report(job, ps, quiet=True)
            return 2
        if not args.watch and not busy:
            left = [p["name"] for p in ps if not job_state.ready(p)]
            job_tools.log(f"nothing more to do now; scripts not ready: {', '.join(left) or 'none'}")
            return 0
        if not busy:
            time.sleep(30)
            job = job_state.load_job(job["slug"])


def retry_blocked(job, ps):
    """Clear what a new run tries again (RETRY). Returns the blocks that stay, as render_pass names them."""
    known = set()
    for name in (voice_part(p["name"], v) for p in ps for v in job["voices"]):
        path = part_dir(name) / "state.json"
        st = load_json(path, {})
        if st.get("problem", "").startswith(RETRY):
            job_tools.log(f'{name}: retrying after "{st.pop("problem")[:80]}"')
            st["fails"] = 0
            job_state.write_json(path, st)
        if st.get("problem"):
            known.add((name, st.get("script"), st["problem"]))
    return known


def render_pass(job, ps, seen):
    """Take every ready part as far as it goes. Returns 'busy' when something was done, else
    'done', or 'failed' when drafting did; whether a part is blocked; the blocks (part, script,
    problem) not `seen` before, which are logged and added to it; and how the scan for signs stands."""
    step, blocked, fresh = "done", False, set()
    for p in ps:
        # At every part: a pass over twenty ready ones takes an hour.
        signs = preparation.background(job, ps)
        # The first ready part renders at once, so the director can check the voices.
        # Then the missing drafts come before the other renders: the GPU has as much to
        # do either way, but the director can't write a part that isn't drafted.
        if step == "busy" and preparation.draft_rest(job, ps) == "failed":
            return "failed", blocked, fresh, signs
        try:
            if not job_state.ready(p) or not (job_state.original_only(p) or job_state.drafted(p)):
                continue
            for voice in job["voices"]:
                name = preparation.variant(job, p, voice)
                if name is None:
                    blocked = True
                    continue
                while (state := progress.advance(job, name)) == "busy":
                    step = "busy"
                    if not job_state.ready(p):
                        # Rewritten meanwhile: the next step would render lines nobody has checked.
                        job_tools.log(f"{name}: its script changed and isn't ready; put down until it is")
                        break
                if state == "blocked":
                    blocked = True
                    st = load_json(part_dir(name) / "state.json", {})
                    block = (name, st.get("script"), st.get("problem"))
                    if block not in seen:
                        seen.add(block)
                        fresh.add(block)
                        job_tools.log(f"BLOCKED {name}: {st.get('problem')}")
        except job_state.ScriptError as error:  # saved between ready()'s look and the render's
            job_state.UNREADABLE[p["name"]] = str(error)
    return step, blocked, fresh, signs


def all_final(job, ps):
    """Whether every part is final as its script is now, and with --signs, read for signs too:
    media.py signs reads every part before delivery, however early the parts were ready."""
    try:
        return not preparation.unread(job, ps) and all(
            job_state.ready(p) and all(fingerprints.finished(p, v) for v in job["voices"]) for p in ps
        )
    except job_state.ScriptError:
        return False


def package(job, ps):
    """Verify and deliver the finished parts. Returns the run's exit code."""
    if job_tools.SECOND_RUN.get(job["slug"]):
        job_tools.SECOND_RUN[job["slug"]][0].wait()
        preparation.collect_second(job)
    if not subtitles_only(job):
        try:
            delivery.verify_job(job, ps)
        except (OSError, ValueError) as exc:
            job_state.problem(job, f"pre-delivery verification failed: {exc}")
            return 2
    if not delivery.deliver_job(job, ps):
        return 2
    path = reporting.report(job, ps, quiet=True)
    done = job["delivered"]
    job_tools.log(f"delivered {(done.get('published') or done)['path']}; report {path}")
    return 0
