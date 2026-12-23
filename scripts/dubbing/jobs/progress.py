"""Advance one part in one voice through rendering, retries and QA."""

from dubbing.core import load_json, part_dir, save_json
from dubbing.jobs import fingerprints, job_state, job_tools
from dubbing.runtime import backend

QA_ROUNDS = 3  # rounds of fresh takes for flagged lines after the first check
MAX_REMIX_QA_RECHECKS = 2  # additional QA passes when a re-mix changes checked audio


def advance(job, name):
    """One step for a part in one voice: 'busy' (did something), 'final', or 'blocked'."""
    work = part_dir(name)
    script = job_state.load_script(name)
    if not script["lines"]:
        return "final"
    path = work / "state.json"
    st = load_json(path, {})
    sha = fingerprints.script_sha(script)
    rewritten = not fingerprints.rendered_from(st, script)
    if rewritten or fingerprints.cast_changed(st, script):
        # A rebuilt voice starts the part over as a changed script does: its lines
        # have new ids and no takes, and a problem recorded for the old ones is moot.
        if st:
            job_tools.log(f"{name}: {'script' if rewritten else 'a voice'} changed, rendering again")
        for f in ("reroll.json", "reroll-left.json"):
            (work / f).unlink(missing_ok=True)
        st = {
            "script": sha,
            "cast": fingerprints.cast_sha(script),
            "round": 0,
            "stage": "render",
            "verify_export": True,
        }
    st["script"] = sha
    if st.get("problem"):
        return "blocked"

    def save():
        save_json(path, st)

    stage = st["stage"]
    if stage == "final":
        if "qa_take_hashes" not in st:
            return "final"
        try:
            current = fingerprints.current_take_hashes(name, script)
        except (OSError, ValueError) as error:
            st["problem"] = str(error)
            save()
            return "blocked"
        if current == st["qa_take_hashes"]:
            return "final"
        job_tools.log(f"{name}: current takes changed since QA; checking the current audio")
        st["stage"] = "qa"
        save()
        return "busy"
    if stage in ("render", "remix"):
        what = {"render": "render" if not st["round"] else f"round {st['round']}", "remix": "re-mix"}[stage]
        ok, out, result = job_tools.tool(
            job,
            f"{what} {name}",
            [job_tools.PY, "scripts/dub.py", "generate", name, "--match-level"],
            f"gen-{name}-{st['round']}{'-remix' if stage == 'remix' else ''}",
        )
        if not ok:
            over = result.get("overflow") or []
            st["fails"] = st.get("fails", 0) + 1
            if over:
                st["problem"] = "lines don't fit their windows: " + "; ".join(
                    f"L{o['i']:02d} {o['start']:.2f}  {o['speech']:.2f}s / {o['window']:.2f}s "
                    f"/ {o['room']:.2f}s  {o['text']}"
                    for o in over
                )
            elif rejected := result.get("timing_overflow"):
                measured = (
                    f"{rejected['speech']:.2f}s in {rejected['room']:.2f}s available  "
                    if "speech" in rejected and "room" in rejected
                    else ""
                )
                st["problem"] = (
                    f"backend rejected timing at L{rejected['i']:02d} {rejected['start']:.2f}  "
                    f"{measured}{rejected['text']}; revise the text or window (the rejected take was not published)"
                )
            elif st["fails"] >= 2:
                st["problem"] = f"render failed twice: {job_tools.last_error(out)}"
            elif job_tools.GPU_FULL.search(out):
                # As a step of its own, which waits for the GPU: another job may be mid-render.
                job_tools.tool(
                    job, "restart the backend (out of GPU memory)", job_tools.BACKEND_RESTART, "backend-restart"
                )
            else:
                backend.ensure()
            save()
            return "blocked" if st.get("problem") else "busy"
        st["fails"] = 0
        if stage == "render":
            st["stage"] = "qa"
        else:
            try:
                current = fingerprints.current_take_hashes(name, script)
            except (OSError, ValueError) as error:
                st["problem"] = str(error)
                save()
                return "blocked"
            if current == st.get("qa_take_hashes"):
                st["stage"] = "final"
            else:
                st["qa_remix_rechecks"] = st.get("qa_remix_rechecks", 0) + 1
                st["stage"] = "qa"
                if st["qa_remix_rechecks"] > MAX_REMIX_QA_RECHECKS:
                    st["problem"] = (
                        f"re-mix changed checked takes after {MAX_REMIX_QA_RECHECKS} QA rechecks; "
                        "director review required before checking or rendering again"
                    )
                    save()
                    return "blocked"
                job_tools.log(f"{name}: re-mix changed checked takes; returning to QA")
        save()
        return "busy"
    if stage == "qa":
        ok, out, result = job_tools.tool(
            job,
            f"qa {name}" + (f" (round {st['round']})" if st["round"] else ""),
            [job_tools.PY, "scripts/qa.py", "lines", name, "--reroll"],
            f"qa-{name}-{st['round']}",
        )
        if not ok:
            st["problem"] = f"lineqa failed: {job_tools.last_error(out)}"
            save()
            return "blocked"
        try:
            st["qa_take_hashes"] = fingerprints.current_take_hashes(name, script)
        except (OSError, ValueError) as error:
            st["problem"] = str(error)
            save()
            return "blocked"
        # Lines lineqa settled (heard the same wrong way on several takes) are listed
        # but get no fresh take: they don't call for another round.
        flagged = load_json(work / "reroll.json", [])
        queued = any(not r.get("settled") for r in flagged)
        if queued and st["round"] < QA_ROUNDS:
            st["round"] += 1
            st["stage"] = "render"
        else:
            if flagged:
                (work / "reroll.json").replace(work / "reroll-left.json")
            else:
                (work / "reroll-left.json").unlink(missing_ok=True)
            # Takes lineqa put back are only mixed in by the next generate. Without its
            # count, re-mix anyway: the mix must hold the takes that were checked.
            checked = (result.get("parts") or {}).get(name)
            result_doc = load_json(work / "generate-result.json", {})
            client = result_doc.get("client") if isinstance(result_doc, dict) else None
            export = client.get("export") if isinstance(client, dict) else None
            changed = isinstance(export, dict) and export.get("takes") != st["qa_take_hashes"]
            st["stage"] = "remix" if checked is None or checked.get("restored") or changed else "final"
        save()
        return "busy"
    raise SystemExit(f"{name}: unknown stage {stage!r}")
