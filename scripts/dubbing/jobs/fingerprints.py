"""Determine whether parts and deliveries still match scripts, casts and checked takes."""

import hashlib
import json
import os

from dubbing.casting.voicecast import line_id, load_voices, voice_sig
from dubbing.core import langs, load_json, part_dir, save_json, take_wav, voice_part, without_remarks
from dubbing.fileops import file_sha256
from dubbing.jobs import job_state
from dubbing.jobs.directed_script import derived_script, subtitles_only


def render_view(script):
    """What a part's render is made from: its lines and render settings, without
    the director's remarks (core.REMARKS), display spelling and "text_us",
    which only the American voice's own script reads, as its text (derived_script).
    Every other field of a line counts, known or not."""
    lines = [
        {k: v for k, v in line.items() if k not in ("text_us", "subtitle")} for line in without_remarks(script["lines"])
    ]
    return {"lines": lines, "render": script.get("render")}


def _sha(value):
    return hashlib.sha1(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def script_sha(script):
    """Fingerprint of what a part renders from (render_view): state.json records
    the one its render is for, and a script with another renders again."""
    return _sha(render_view(script))


def legacy_script_sha(script):
    """script_sha as it was while it covered every field of a line: what a
    state.json written then holds (adopt_fingerprints)."""
    return _sha({"lines": script["lines"], "render": script.get("render")})


def rendered_from(st, script):
    """Whether a part's state is for this script, by either fingerprint."""
    return st.get("script") in (script_sha(script), legacy_script_sha(script))


def cast_sha(script):
    """Fingerprint of the voices a part's takes are made from: each line's voice
    and, in the actor's voice, the voices its lines fall back to (a line's
    "fallback_voice", the render's "fallback_voices"), as voices.json has them now
    (voicecast.voice_sig: a remark in an entry changes nothing). The cast's other
    voices aren't in it."""
    mode = script.get("render") or {}
    keys = {line.get("voice") for line in script["lines"]}
    if mode.get("voice") != "american":
        mapping = mode.get("fallback_voices")
        keys |= {line.get("fallback_voice") for line in script["lines"]}
        keys |= set(mapping.values()) if isinstance(mapping, dict) else set()
    voices = load_voices()
    return _sha({k: voice_sig(k, voices) if k in voices else None for k in keys if isinstance(k, str)})


def cast_changed(st, script):
    """Whether a voice of the part was rebuilt (or dropped) since the render its
    state is for: the takes on disk are then another voice's, or under ids no line
    has any more. A state from before the cast was recorded shows it by its QA
    receipts, which name the takes by line id, and a line's id holds its voice's
    fingerprint; without receipts either, nothing can tell and it counts as unchanged."""
    if "cast" in st:
        return st["cast"] != cast_sha(script)
    if "qa_take_hashes" not in st:
        return False
    try:
        voices = load_voices()
        return set(st["qa_take_hashes"]) != {line_id(line, voices) for line in script["lines"]}
    except KeyError:  # a voice the script names is gone from the cast
        return True


def is_final(st, script):
    """Whether a part's state says it is final, without a problem, for this script and cast."""
    return (
        st.get("stage") == "final"
        and not st.get("problem")
        and rendered_from(st, script)
        and not cast_changed(st, script)
    )


def finished(p, voice):
    """Part p is final in this voice for its current script: a script edited after
    its part's turn in a pass still needs that part rendered again."""
    script = job_state.load_script(p["name"])
    if not script["lines"]:
        return True
    st = load_json(part_dir(voice_part(p["name"], voice)) / "state.json", {})
    wanted = derived_script(script, voice)
    if st.get("stage") != "final" or not rendered_from(st, wanted) or cast_changed(st, wanted):
        return False
    # Do not migrate or invalidate unrelated legacy finals. New receipts must
    # still describe the actual current takes before delivery can use them.
    if "qa_take_hashes" not in st:
        return True
    if st.get("problem"):
        return False
    try:
        return st["qa_take_hashes"] == current_take_hashes(voice_part(p["name"], voice), wanted)
    except (OSError, ValueError):
        return False


def current_take_hashes(name, script):
    """Hash every requested current take; missing audio cannot count as checked."""
    segment = load_json(part_dir(name) / "segments.json", {})
    if not segment.get("job_id"):
        raise ValueError(f"{name}: missing current take job metadata")
    target = langs(name)[1]
    result = {}
    voices = load_voices()
    for line in script["lines"]:
        lid = line_id(line, voices)
        path = take_wav(segment["job_id"], lid, target)
        try:
            before = path.stat()
            digest = file_sha256(path)
            after = path.stat()
        except OSError as error:
            raise ValueError(f"{name}: missing or unreadable current take {lid}: {path}") from error
        if (
            not before.st_size
            or not os.path.samestat(before, after)
            or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
        ):
            raise ValueError(f"{name}: empty or changing current take {lid}: {path}")
        result[lid] = digest
    return result


def delivery_sha(job, ps):
    """Fingerprint of what a delivery is made from: each part's script as the
    subtitles and signs read it (no remarks, no ready mark) and, per voice, the
    script its render is for and the takes QA checked. A remark added after
    delivery changes the report, not the delivered file."""
    h = hashlib.sha1()
    if job.get("quicktime_audio"):
        h.update(b"quicktime-audio")
    if job.get("director_model"):
        h.update(job["director_model"].encode())
    for p in ps:
        script = job_state.load_script(p["name"]) or {"lines": []}
        shown = {k: v for k, v in without_remarks(script).items() if k != "ready"}
        h.update(json.dumps(shown, sort_keys=True, ensure_ascii=False).encode())
        for voice in job["voices"]:
            st = load_json(part_dir(voice_part(p["name"], voice)) / "state.json", {})
            heard = [voice, script_sha(derived_script(script, voice)), st.get("qa_take_hashes")]
            h.update(json.dumps(heard, sort_keys=True).encode())
    return h.hexdigest()[:12]


def legacy_delivery_sha(job, ps):
    """delivery_sha as it was while it covered each script and state file whole:
    what a job delivered then recorded (adopt_fingerprints)."""
    h = hashlib.sha1()
    if job.get("quicktime_audio"):
        h.update(b"quicktime-audio")
    for p in ps:
        if subtitles_only(job):
            h.update(json.dumps(load_json(part_dir(p["name"]) / "script.json"), sort_keys=True).encode())
        for voice in job["voices"]:
            name = voice_part(p["name"], voice)
            h.update(
                json.dumps(
                    [load_json(part_dir(name) / "script.json"), load_json(part_dir(name) / "state.json")],
                    sort_keys=True,
                    ensure_ascii=False,
                ).encode()
            )
    return h.hexdigest()[:12]


def adopt_fingerprints(job, ps):
    """Bring a job's records up to the current fingerprints, so that narrowing what
    they cover makes nothing render or deliver again: a state.json holding the
    earlier fingerprint of its part's unchanged script gets the current one and the
    cast it was rendered in, and the record of a delivery nothing has changed since
    gets the current one too. Only run does this, as it starts: status and ready
    leave the records alone, since a run started before an update still reads them
    by the earlier fingerprint and would render every part they rewrote."""
    done = job.get("delivered") or {}
    # Read before the states change: the earlier fingerprint covers them whole.
    delivered = bool(done) and done.get("state") == legacy_delivery_sha(job, ps)
    for p in ps:
        script = job_state.load_script(p["name"])
        if not script or not script["lines"]:
            continue
        for voice in job["voices"]:
            path = part_dir(voice_part(p["name"], voice)) / "state.json"
            st, wanted = load_json(path, {}), derived_script(script, voice)
            if not rendered_from(st, wanted) or cast_changed(st, wanted):
                continue  # it renders again, and that writes its record
            # The cast as it is now is taken for the one the part was rendered in:
            # its takes still carry its lines' ids, or nothing recorded says otherwise.
            adopted = {**st, "script": script_sha(wanted), "cast": st.get("cast", cast_sha(wanted))}
            if adopted != st:
                save_json(path, adopted)
    if delivered:
        job["delivered"]["state"] = delivery_sha(job, ps)
        job_state.save_job(job)
