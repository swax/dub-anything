"""Intake, ready marks, holds, status, verification and storage commands."""

import json
import os
import pathlib
import re
import shutil
import time

from dubbing.casting.voicecast import cast_of, load_voices
from dubbing.core import VOICE_LABEL, bulk_dir, job_dir, job_layout, load_json, part_dir, voice_part
from dubbing.fileops import file_sha256
from dubbing.jobs import delivery, fingerprints, job_state, job_storage, reporting
from dubbing.jobs.directed_script import derived_script, mark_ready, ready_problems, subtitles_only
from dubbing.jobs.script_rows import unwritten
from dubbing.languages import LANGUAGES, NAMES, PAIRS


def make_slug(text):
    words = re.findall(r"[a-z0-9]+", text.lower().split(" - ")[0])
    return "_".join(words)[:40].strip("_")


def cmd_new(args):
    src = pathlib.Path(args.video).resolve()
    if not src.exists():
        raise SystemExit(f"no such video: {src}")
    slug = args.slug or make_slug(src.stem)
    if not re.fullmatch(r"[a-z0-9_]+", slug or ""):
        raise SystemExit("give the job a --slug of lowercase letters, digits and _ (no hyphens)")
    if job_state.job_file(slug).exists():
        raise SystemExit(f"job {slug!r} exists: scripts/dub_anything.py status {slug}")
    voices = {"both": ["actor", "american"], "actor": ["actor"], "american": ["american"], "none": []}[args.voices]
    if not voices:
        # Subtitles need the source heard and the target written, not a pair dubbed end to end.
        missing = [code for code in (args.source, args.target) if code not in LANGUAGES]
        if missing or args.source == args.target:
            raise SystemExit(f"subtitles from {args.source} into {args.target}: the scripts know {sorted(LANGUAGES)}")
    elif (args.source, args.target) not in PAIRS:
        raise SystemExit(f"{args.source} -> {args.target}: the scripts know {sorted(PAIRS)}")
    unknown = [VOICE_LABEL[v] for v in voices if v not in LANGUAGES[args.target].VOICES]
    if unknown:
        raise SystemExit(
            f"a dub into {NAMES[args.target]} can't have the {' or '.join(unknown)} voice: use --voices actor"
        )
    missing = [other for other in args.voices_from if not job_state.job_file(other).exists()]
    if missing:
        raise SystemExit(f"--voices-from: no job {', '.join(missing)}")
    for other in args.voices_from:
        folder, lent = cast_of(other)
        built = sum((folder / "voices" / f"{key}.wav").exists() for key in lent)
        print(f"casting from {other}: {len(lent)} voices, {built} with their reference audio built")
        if not lent:
            print(f"  {other} has no voices yet: this job can use them as that one's cast is built")
        if built < len(lent):
            print(
                f"  the other {len(lent) - built} can only be used while {other}'s separated voices "
                "are still there to cut them from (they go with its cleanup)"
            )
    # Everything the job makes goes in its folder (core.py, "where a job's work lives"):
    # what is worth keeping at its top, what it can make again in bulk/.
    home = job_dir(slug)
    for folder in ("parts", "scratch"):
        (home / folder).mkdir(parents=True, exist_ok=True)
    media = bulk_dir(slug) / "media"
    # Package on a working copy. Publication checks the library input against this copy.
    inside = home.resolve() in src.parents
    work_copy = src if inside else media / "source" / src.name
    if not work_copy.exists():
        work_copy.parent.mkdir(parents=True, exist_ok=True)
        print(f"copying the source to {work_copy} ...")
        shutil.copy2(src, work_copy)
    # The split reads the source under the job's own name, which delivery leaves alone.
    link = media / f"{slug}{src.suffix.lower()}"
    if not link.exists():
        try:
            os.link(work_copy, link)
        except OSError as error:
            print(f"(can't hard-link the source: {error}; copying it to {link})")
            shutil.copy2(work_copy, link)
    job = {
        "slug": slug,
        "title": src.stem,
        "source": str(work_copy),
        "video": str(link),
        "langs": [args.source, args.target],
        "voices": voices,
        "default": voices[0] if voices else None,
        "split": {"minutes": args.minutes, "whole": args.whole},
        "captions": "auto" if args.auto_text else "open" if args.subtitles else args.captions,
        "signs": args.auto_text or args.signs,
        "quicktime_audio": args.quicktime_audio,
        "created": time.strftime("%Y-%m-%d %H:%M"),
    }
    if not inside:
        job["original"] = str(src)
        if voices:
            job["original_sha256"] = file_sha256(work_copy)
    if voices and args.director_model:
        job["director_model"] = args.director_model
    if args.voices_from:
        job["voices_from"] = args.voices_from
    job_state.save_job(job)
    print(
        f"job {slug}: {src.name}, {NAMES[args.source]} -> {NAMES[args.target]}, "
        + (
            f"{' + '.join(VOICE_LABEL[v] for v in voices)} (default {VOICE_LABEL[voices[0]]})"
            if voices
            else "subtitles only"
        )
    )
    print(f"its folder: {home}")
    print(
        f"next: scripts/dub_anything.py run {slug} --watch   (in the background), then "
        + ("translate the parts" if not voices else "direct the parts")
    )


def cmd_ready(args):
    job = job_state.load_job(args.slug)
    names = {p["name"].rsplit("-", 1)[-1]: p["name"] for p in job_state.parts(job)}
    voices = None if subtitles_only(job) else load_voices()
    if voices is not None and not isinstance(voices, dict):
        raise SystemExit("voices.json must be an object keyed by voice name")
    pending = []
    for nn in args.parts:
        name = names.get(f"{nn:02d}")
        try:
            script = load_json(part_dir(name) / "script.json") if name else None
        except json.JSONDecodeError as exc:
            raise SystemExit(f"part {nn}: invalid script.json: {exc}") from exc
        if script is None:
            raise SystemExit(f"part {nn}: no script.json yet")
        problems = unwritten(name, script)
        problems += ready_problems(script, voices, american="american" in job["voices"], actor="actor" in job["voices"])
        if problems:
            raise SystemExit(f"{name}: cannot mark ready:\n  " + "\n  ".join(problems))
        pending.append((name, script))
    for name, script in pending:
        mark_ready(name, script)
        print(f"{name}: ready")


def cmd_hold(args):
    """Hold delivery until the director's audits are done (the marker held() reads), or release it."""
    job = job_state.load_job(args.slug)
    path = job_state.hold_file(job["slug"])
    if args.release:
        if path.exists():
            path.unlink()
            print(f"{job['slug']}: delivery released; run delivers once every part is final")
        else:
            print(f"{job['slug']}: delivery was not held")
        return 0
    path.write_text((args.reason or "held by the director") + "\n", encoding="utf-8")
    print(f"{job['slug']}: delivery held ({job_state.held(job)}); parts still render and go through QA")
    return 0


def cmd_status(args):
    job = job_state.load_job(args.slug, flat_ok=True)
    ps = job_state.parts(job)
    print(
        f"{job['slug']}: {pathlib.Path(job['source']).name}; {' -> '.join(job_state.job_langs(job))}; "
        + ("subtitles only" if subtitles_only(job) else f"voices {', '.join(job['voices'])}")
        + (f"; delivered {job['delivered']['at']}" if job.get("delivered") else "")
        + (f"; delivery held: {job_state.held(job)}" if job_state.held(job) else "")
    )
    if job_layout(job["slug"]) == "flat":
        print(f"  {job_state.FLAT}")
    elif not ps:
        print("  not split yet")
    for p in ps:
        name = p["name"]
        try:
            script = job_state.load_script(name)
        except job_state.ScriptError as error:
            print(f"  {name}  {job_state.film_time(p['start'])}  INVALID SCRIPT  {error}")
            continue
        prep = "prepped" if (part_dir(name) / "segments.json").exists() else "-"
        sep = (
            "separated"
            if job_state.job_dir_of(name) and (job_state.job_dir_of(name) / "separator.json").exists()
            else "-"
        )
        draft = "drafted" if (part_dir(name) / "draft.json").exists() else "-"
        if script is None:
            direction = "to direct"
        elif not script["lines"]:
            direction = "left original"
        else:
            direction = "ready" if script.get("ready") else "directing"
        cols = []
        problems = []
        for voice in job["voices"]:
            st = load_json(part_dir(voice_part(name, voice)) / "state.json", {})
            if st and script and script["lines"] and not fingerprints.rendered_from(st, derived_script(script, voice)):
                cols.append(f"{voice}: script changed; render pending")
                continue
            if st and script and script["lines"] and fingerprints.cast_changed(st, derived_script(script, voice)):
                cols.append(f"{voice}: a voice changed; render pending")
                continue
            if (
                script
                and script["lines"]
                and st.get("stage") == "final"
                and "qa_take_hashes" in st
                and not st.get("problem")
                and not fingerprints.finished(p, voice)
            ):
                cols.append(f"{voice}: current take QA coverage pending (changed or missing audio)")
                continue
            left = len(load_json(part_dir(voice_part(name, voice)) / "reroll-left.json", []))
            s = ("BLOCKED" if st.get("problem") else st.get("stage", "-")) + (
                f" r{st['round']}" if st.get("round") else ""
            )
            cols.append(f"{voice}: {s}" + (f" ({left} flagged)" if left else ""))
            if st.get("problem"):
                problems.append((voice, st["problem"]))
        print(
            f"  {name}  {job_state.film_time(p['start'])}  {prep:8s} {sep:9s} {draft:7s} {direction:13s} "
            + "  ".join(cols)
        )
        for voice, message in problems:
            print(f"      {voice}: {message}")
    for t in job.get("problems", []):
        print(f"  problem: {t}")


def cmd_verify(args):
    job = job_state.load_job(args.slug)
    if subtitles_only(job):
        raise SystemExit("no rendered takes in a subtitles-only job")
    try:
        delivery.verify_job(job, job_state.parts(job))
    except (OSError, ValueError, job_state.ScriptError) as exc:
        raise SystemExit(f"Verification failed: {exc}") from exc


def cmd_report(args):
    job = job_state.load_job(args.slug, flat_ok=True)
    reporting.report(job, job_state.parts(job))


def cmd_cleanup(args):
    job = job_state.load_job(args.slug)
    if not args.delete:
        return job_storage.cleanup(job)
    with job_state.only_run(args.slug, "cleanup --delete"):
        # A run may have finished since the first lookup. Check its latest
        # publication and calculate the deletion list under the same lock.
        job = job_state.load_job(args.slug)
        result = job_storage.cleanup(job, delete=True, force=args.force)
        job_state.save_job(job)
        return result
