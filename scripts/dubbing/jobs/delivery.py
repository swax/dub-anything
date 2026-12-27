"""Check final takes, assemble the selected tracks and publish a verified job."""

import pathlib
import time

from dubbing import core
from dubbing.core import langs, load_json, part_dir, voice_part
from dubbing.fileops import file_sha256
from dubbing.jobs import fingerprints, job_state, job_storage, job_tools
from dubbing.jobs.directed_script import derived_script, subtitles_only


def publish(job, delivered, earlier=None):
    """Publish a verified library copy. Two jobs can have the same source or destination."""
    if not job.get("original"):
        return None
    try:
        published = job_storage.publish(job, delivered, earlier)
    except job_storage.PublicationConflict as error:
        job_state.problem(job, str(error))
        return None
    except OSError as error:
        job_state.problem(job, f"library publication failed: {error}")
        return None
    job_tools.log(f"published {published['path']} (SHA-256 checked)")
    return published


def verify_part(name, script, st):
    """Reconcile the director's script with the last QA and the actual MP4 to be assembled."""
    if not fingerprints.is_final(st, script):
        raise ValueError("not final for the current script and cast")
    current = fingerprints.current_take_hashes(name, script)
    if len(current) != len(script["lines"]) or st.get("qa_take_hashes") != current:
        raise ValueError("missing, duplicated or changed takes since QA")
    doc = core.segments_of(name)
    receipt = load_json(part_dir(name) / "generate-result.json", {})
    if not isinstance(receipt, dict) or not isinstance(receipt.get("client"), dict):
        raise ValueError("missing or malformed generation receipt")
    client = receipt.get("client", {})
    if client.get("job_id") != doc["job_id"] or receipt.get("language_code") != langs(name)[1]:
        raise ValueError("missing or stale generation receipt")
    fits = receipt.get("fit_status")
    if not isinstance(fits, list) or len(fits) != len(current) or receipt.get("segments_processed") != len(current):
        raise ValueError("incomplete timing results")
    bad = [i for i, row in enumerate(fits) if not isinstance(row, dict) or row.get("status") != "fits"]
    if bad:
        raise ValueError(f"check timing of lines {bad}")
    export = client.get("export")
    if st.get("verify_export") or export is not None:
        if not isinstance(export, dict) or export.get("takes") != current or export.get("order") != list(current):
            raise ValueError("export does not match the checked takes in order")
        mp4 = core.out_dir(doc) / f"{name}.{langs(name)[1]}.mp4"
        if not mp4.stat().st_size or file_sha256(mp4) != export.get("video_sha256"):
            raise ValueError(f"changed or empty exported mix {mp4}")
    return len(current)


def verify_job(job, ps, *, automatic=False):
    """Existing finals without receipts stay usable. Manual audits report missing evidence."""
    if not ps:
        raise ValueError("no split manifest")
    counts = {"takes": 0, "exports": 0, "legacy": 0}
    for p in ps:
        script = job_state.load_script(p["name"])
        if script is None or (script["lines"] and not script.get("ready")):
            raise ValueError(f"{p['name']}: not ready")
        if not script["lines"]:
            continue
        for voice in job["voices"]:
            name = voice_part(p["name"], voice)
            st = load_json(part_dir(name) / "state.json", {})
            if not st.get("verify_export"):
                counts["legacy"] += 1
                if automatic and "qa_take_hashes" not in st and st.get("stage") == "final":
                    continue
            try:
                counts["takes"] += verify_part(name, derived_script(script, voice), st)
            except (OSError, ValueError, KeyError) as exc:
                raise ValueError(f"{name}: {exc}") from exc
            counts["exports"] += int(bool(st.get("verify_export")))
    job_tools.log(
        f"Verified {counts['takes']} takes and timings, {counts['exports']} exports, {counts['legacy']} legacy parts"
    )
    return counts


def deliver_job(job, ps):
    from dubbing.media import deliver

    sha = fingerprints.delivery_sha(job, ps)
    done = job.get("delivered") or {}
    if done.get("state") == sha and pathlib.Path(done.get("path", "")).exists():
        if done.get("published") or not job.get("original"):
            return True
        return delivered(job, pathlib.Path(done["path"]), sha, done, done.get("metadata"))  # retry publication
    if subtitles_only(job):
        ok, out, result = job_tools.tool(
            job,
            "assemble subtitles",
            [job_tools.PY, "scripts/media.py", "assemble", job["slug"], "--subtitles"],
            "assemble",
        )
        if not ok or not result.get("output"):
            return job_state.problem(job, f"media.py assemble failed for the subtitles: {job_tools.last_error(out)}")
        job_tools.log(f"deliver into {pathlib.Path(job['source']).name}")
        out = deliver.deliver_subtitles(job["source"], pathlib.Path(result["output"]), job_state.job_langs(job))
        return delivered(job, out, sha, done)
    dubs = {}
    for voice in job["voices"]:
        cmd = [job_tools.PY, "scripts/media.py", "assemble", job["slug"], "--voice", voice]
        if job.get("quicktime_audio"):
            cmd.append("--quicktime-audio")
        ok, out, result = job_tools.tool(job, f"assemble {voice}", cmd, f"assemble-{voice}")
        if not ok or not result.get("output"):
            return job_state.problem(
                job, f"media.py assemble failed for the {voice} voice: {job_tools.last_error(out)}"
            )
        dubs[voice] = pathlib.Path(result["output"])
    job_tools.log(f"deliver into {pathlib.Path(job['source']).name}")
    engines = set()
    for p in ps:
        if not (job_state.load_script(p["name"]) or {}).get("lines"):
            continue
        for voice in dubs:
            receipt = load_json(part_dir(voice_part(p["name"], voice)) / "generate-result.json", {})
            policy = receipt.get("client", {}).get("policy", {})
            engines.add(policy.get("engine") or "unknown")
            if policy.get("render_mode", {}).get("voice") == "american":
                engines.add("Chatterbox VC")
    pair = job_state.job_langs(job)
    metadata = deliver.dub_metadata(
        job.get("director_model"),
        ", ".join(sorted(engines)) or "original audio only",
        pair=pair,
        voices=dubs,
        default=job["default"],
    )
    out = deliver.deliver(
        job["source"],
        dubs,
        job["default"],
        pair,
        quicktime_audio=bool(job.get("quicktime_audio")),
        metadata=metadata,
    )
    return delivered(job, out, sha, done, metadata)


def checked(job, film):
    """What qa.py film finds in the finished film, a row for each dub, for the report. Nothing waits for it."""
    cmd = [job_tools.PY, "scripts/qa.py", "film", str(film), str(core.job_dir(job["slug"]))]
    ok, out, result = job_tools.tool(job, "check the film", cmd, "film")
    if ok and result.get("film"):
        return result["film"]
    return [{"track": "every dub", "found": [f"not checked: {job_tools.last_error(out)}"], "rest": "not checked"}]


def delivered(job, out, sha, done, metadata=None):
    """Record a delivery, check the finished film and publish it in the video library."""
    previous = done.get("published") or done.get("publication_previous")
    job["source"] = str(out)
    job["delivered"] = {"path": str(out), "at": time.strftime("%Y-%m-%d %H:%M"), "state": sha}
    if metadata:
        job["delivered"]["metadata"] = metadata
    if done.get("state") == sha and done.get("film"):  # checked already, only its publication failed
        job["delivered"]["film"] = done["film"]
    if previous:
        # Keep replacement authority across a failed copy or a process exit.
        # It is not the new publication, so deliver_job must still retry it.
        job["delivered"]["publication_previous"] = previous
    job.pop("problems", None)
    job_state.save_job(job)
    if metadata and "film" not in job["delivered"]:  # a dub's: a subtitle job has no metadata
        job["delivered"]["film"] = checked(job, out)
        job_state.save_job(job)
    if job.get("original"):
        published = publish(job, out, previous)
        if published is None:
            return False
        job["delivered"]["published"] = published
        job["delivered"].pop("publication_previous", None)
        job_state.save_job(job)
    return True
