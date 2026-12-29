"""Advance one part in one voice through rendering, retries and QA.

state.json holds the stage a part is in, and why it is blocked ("problem"):

    new, or its script or cast changed -> render
    render  ok -> qa; a line or its timing doesn't fit, or failed twice -> BLOCKED
    qa      lines to take again, QA_ROUNDS at most -> render
            QA put takes back, or the mix holds others -> remix; else -> final
            failed -> BLOCKED
    remix   the takes QA checked -> final; others -> qa, MAX_REMIX_QA_RECHECKS at most,
            then BLOCKED; a failed mix is treated as in render
    final   the takes QA checked -> stays; others -> qa
    any     a take that can't be read -> BLOCKED

A changed script or cast clears a block. A new run also retries a failed render or
QA (scheduler.RETRY).
"""

from dubbing.core import load_json, part_dir, save_json
from dubbing.jobs import fingerprints, job_state, job_tools
from dubbing.runtime import backend

QA_ROUNDS = 3  # rounds of fresh takes for flagged lines after the first check
MAX_REMIX_QA_RECHECKS = 2  # additional QA passes when a re-mix changes checked audio


class Blocked(Exception):
    """Why a part can't go on without the director."""


def advance(job, name):
    """One step for a part in one voice: 'busy' (did something), 'final', or 'blocked'."""
    work = part_dir(name)
    script = job_state.load_script(name)
    if not script["lines"]:
        return "final"
    path = work / "state.json"
    st = load_json(path, {})
    rewritten = not fingerprints.rendered_from(st, script)
    if rewritten or fingerprints.cast_changed(st, script):
        # A rebuilt voice starts the part over as a changed script does: its lines
        # have new ids and no takes, and a problem recorded for the old ones is moot.
        if st:
            job_tools.log(f"{name}: {'script' if rewritten else 'a voice'} changed, rendering again")
        for f in ("reroll.json", "reroll-left.json"):
            (work / f).unlink(missing_ok=True)
        made_from = {"script": fingerprints.script_sha(script), "cast": fingerprints.cast_sha(script)}
        st = {**made_from, "round": 0, "stage": "render"}
    if st.get("problem"):
        return "blocked"
    try:
        if STAGES[st["stage"]](job, name, script, st) == "final":
            return "final"
    except Blocked as problem:
        st["problem"] = str(problem)
    save_json(path, st)
    return "blocked" if st.get("problem") else "busy"


def take_hashes(name, script):
    try:
        return fingerprints.current_take_hashes(name, script)
    except (OSError, ValueError) as error:
        raise Blocked(error) from error


def render(job, name, script, st):
    if generate(job, name, st, f"round {st['round']}" if st["round"] else "render"):
        st["stage"] = "qa"


def remix(job, name, script, st):
    if not generate(job, name, st, "re-mix", "-remix"):
        return
    if take_hashes(name, script) == st.get("qa_take_hashes"):
        st["stage"] = "final"
        return
    st["stage"] = "qa"
    st["qa_remix_rechecks"] = st.get("qa_remix_rechecks", 0) + 1
    if st["qa_remix_rechecks"] > MAX_REMIX_QA_RECHECKS:
        raise Blocked(
            f"re-mix changed checked takes after {MAX_REMIX_QA_RECHECKS} QA rechecks; "
            "director review required before checking or rendering again"
        )
    job_tools.log(f"{name}: re-mix changed checked takes; returning to QA")


def generate(job, name, st, what, suffix=""):
    """Render the takes the part lacks and mix it. False when that failed and is worth another try."""
    cmd = [job_tools.PY, "scripts/dub.py", "generate", name, "--match-level"]
    ok, out, result = job_tools.tool(job, f"{what} {name}", cmd, f"gen-{name}-{st['round']}{suffix}")
    st["fails"] = 0 if ok else st.get("fails", 0) + 1
    if ok:
        return True
    if over := result.get("overflow"):
        raise Blocked(
            "lines don't fit their windows: "
            + "; ".join(
                f"L{o['i']:02d} {o['start']:.2f}  {o['speech']:.2f}s / {o['window']:.2f}s / {o['room']:.2f}s  {o['text']}"
                for o in over
            )
        )
    if rejected := result.get("timing_overflow"):
        measured = (
            f"{rejected['speech']:.2f}s in {rejected['room']:.2f}s available  "
            if "speech" in rejected and "room" in rejected
            else ""
        )
        raise Blocked(
            f"backend rejected timing at L{rejected['i']:02d} {rejected['start']:.2f}  "
            f"{measured}{rejected['text']}; revise the text or window (the rejected take was not published)"
        )
    if st["fails"] >= 2:
        raise Blocked(f"render failed twice: {job_tools.last_error(out)}")
    if job_tools.GPU_FULL.search(out):
        # As a step of its own, which waits for the GPU: another job may be mid-render.
        job_tools.tool(job, "restart the backend (out of GPU memory)", job_tools.BACKEND_RESTART, "backend-restart")
    else:
        backend.ensure()
    return False


def check(job, name, script, st):
    work = part_dir(name)
    ok, out, result = job_tools.tool(
        job,
        f"qa {name}" + (f" (round {st['round']})" if st["round"] else ""),
        [job_tools.PY, "scripts/qa.py", "lines", name, "--reroll"],
        f"qa-{name}-{st['round']}",
    )
    if not ok:
        raise Blocked(f"lineqa failed: {job_tools.last_error(out)}")
    st["qa_take_hashes"] = take_hashes(name, script)
    # Lines lineqa settled (heard the same wrong way on several takes) are listed
    # but get no fresh take: they don't call for another round.
    flagged = load_json(work / "reroll.json", [])
    if st["round"] < QA_ROUNDS and any(not r.get("settled") for r in flagged):
        st["round"] += 1
        st["stage"] = "render"
        return
    if flagged:
        (work / "reroll.json").replace(work / "reroll-left.json")
    else:
        (work / "reroll-left.json").unlink(missing_ok=True)
    # Takes lineqa put back are only mixed in by the next generate. Without its
    # count, re-mix anyway: the mix must hold the takes that were checked.
    checked = (result.get("parts") or {}).get(name)
    export = (load_json(work / "generate-result.json", {}).get("client") or {}).get("export")
    changed = export is not None and export.get("takes") != st["qa_take_hashes"]
    st["stage"] = "remix" if checked is None or checked.get("restored") or changed else "final"


def confirm(job, name, script, st):
    if take_hashes(name, script) == st.get("qa_take_hashes"):
        return "final"
    job_tools.log(f"{name}: current takes changed since QA; checking the current audio")
    st["stage"] = "qa"


STAGES = {"render": render, "qa": check, "remix": remix, "final": confirm}
