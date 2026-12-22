"""Run a dub from source video to the delivered file: the machine work, around the director's.

Usage:
  scripts/dub_anything.py new <video> [--source ja --target en] [--voices actor|american|both|none] [--director-model MODEL] [--slug NAME] [--voices-from SLUG ...] [--minutes 3] [--whole A-B ...] [--captions|--subtitles|--auto-text] [--signs]
  scripts/dub_anything.py run <slug> [--watch]       do every step that can run now (see below)
  scripts/dub_anything.py status <slug>              where each part stands, and what blocks it
  scripts/dub_anything.py verify <slug>              audit QA, timing and exported audio before assembly
  scripts/dub_anything.py ready <slug> <NN> [...]    mark parts' scripts as directed (same as "ready": true)
  scripts/dub_anything.py report <slug>              write and print the report (work/jobs/<slug>/report.md)
  scripts/dub_anything.py hold <slug> [--reason TEXT | --release]
                                                     hold delivery for the director's final audits, or release it
  scripts/dub_anything.py cleanup <slug> [--delete]  what the job keeps and what it can delete; --delete deletes it

Everything a job makes is in work/jobs/<slug>/ (see core.py, "where a job's work lives"):
what is worth keeping at its top, what it can make again in its bulk/.

A job (work/jobs/<slug>/job.json) is one source video, the language pair (Japanese
-> English unless --source/--target say otherwise; the American voice is English
only) and the voices to dub it in ("both" plays the actor's voice by default),
optionally casting from earlier jobs' voices too (--voices-from). The source is
copied into bulk/media/source/ for packaging and hard-linked as bulk/media/<slug>.<ext>
for splitting. For new dub jobs, publication replaces the library source after
checking the delivery and the source by SHA-256. With --voices none the job subtitles the video instead of
dubbing it: any two languages with a module (languages/), no VoiceStudio
backend, nothing to render. Its parts are prepped from their audio alone
(dub.py prep --subtitles-only), separated and drafted the same way; a part is
done when its script is ready, and delivery puts the subtitles into the source,
renamed "<name> (subtitled).mkv", with an .srt beside it (deliver.py).

run does, in order and only what isn't done yet: split; dub.py prep, then
separate.py, subs.py (with --captions, --subtitles or --auto-text) and draft.py, first over the first part to
dub (so the director can start on it) and then PREP_CHUNK parts at a time in film
order, so drafts keep coming; second.py over them in the background (CPU); with
--signs, signs.py over each part once every part is drafted. For
each part whose script the director has marked ready (or left with "lines": []),
in each voice: render, lineqa, and up to QA_ROUNDS rounds of fresh takes or
conversions for the flagged lines (a line that fails on a fresh take too is
settled and gets no more: lineqa.SETTLE_TAKES); what is still flagged goes to the
report (reroll-left.json). A ready part goes first: preparation only runs, one
step at a time (a part's prep, a chunk's separation or draft), while no ready
part needs rendering, so the first parts render while the rest still prepares. The American
voice renders in <part>.us, from a copy of the director's script (a line's
"text_us" replaces its text there) and the actor job's stems. When every part is
final in every voice: assemble.py per voice, deliver.py into the source (renamed
"<name> (dubbed)"), and the report. A part that overflows is blocked until its
script changes, and one whose render fails twice until run starts again; the
others carry on. A render unloads what a prep loaded into the backend first
(backend.release_prep, by dub.py generate while it holds the GPU), and the backend is
restarted when a render runs out of GPU memory, since its cache keeps what it loaded.
Jobs share the backend and the GPU: every step that uses or restarts them waits for
the GPU lock, and each job has one run at a time (only_run). --watch
keeps waiting for scripts until delivery. When a part is blocked it logs BLOCKED at
once, goes on with every other part that can render or prepare, and stops when the
part is still blocked and nothing else is left to do, so the agent can fix it or
tell the user. Exit codes: 0 done or idle, 2 needs the director,
1 error. Every GPU step waits for the GPU lock (gpulock.py); logs are in
work/jobs/<slug>/bulk/logs/.

hold puts a marker (work/jobs/<slug>/delivery-hold) that stops run short of
assembly and delivery: every part still renders and goes through QA, so the
director can audit current takes, handoffs and signs on the finished parts first.
run --watch keeps waiting while it is there; hold --release removes it, and the
next pass delivers. A marker file, not a job.json field, so a runner that is
already going sees it on its next pass.

Current take hashes are recorded after QA. A re-mix that changes checked audio
returns to ordinary QA; after two such rechecks for one unchanged script, another
changed re-mix blocks for the director instead of looping. Legacy final parts
without these receipts stay final until explicitly reopened or revised.

A part renders again when what its render is made from changes (script_sha: the
lines and render settings), not when the director writes a remark ("listen",
"note", "notes": core.REMARKS) or, in the actor's voice, the American voice's
"text_us". A delivery is made again when a render, a subtitle or a sign changes
(delivery_sha), not for a remark or a ready mark; the report is written either
way. Records from before these fingerprints were narrowed are recognised and
brought up to date when run starts (adopt_fingerprints). A part also renders
again when a voice its takes are made from is rebuilt in voices.json (cast_sha):
the lines of that voice get new takes, the rest are mixed in as they were.

A tool tells run what it decided in a report, not in its wording: run names a file
in DUB_RESULT_FILE, the tool leaves its facts there (core.report_result: a silent
part, the lines that overflow, the takes QA put back, the assembled file) and run
reads them back; the file stays beside the step's log as <log>.result.json. Job,
state and script files are replaced in one step (core.save_json), so a run stopped
mid-write leaves the earlier file. The director's script.json is theirs: run adds
its render defaults and the ready mark to the file as it is at that moment
(core.update_json), never over an edit made meanwhile, and a script that isn't
valid JSON (a slip in an edit, an editor caught mid-write) waits instead of stopping
the run: after UNREADABLE_GRACE it counts as a blocked part.

A job keeps the layout it was made in (core.job_layout): one made before bulk/
still finds its split, logs and references, and cleanup lists those. One made
before jobs had folders is only reported: its parts aren't where run would look.
"""

import argparse
import contextlib
import hashlib
import json
import math
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import time

import ass
import ambience
import backend
import core
import gpu
import gpulock
import subtitles
from core import (
    RESULT_ENV,
    ROOT,
    VOICE_LABEL,
    bulk_dir,
    job_dir,
    job_layout,
    langs,
    load_json,
    logs_dir,
    part_dir,
    save_json,
    split_dir,
    update_json,
    take_wav,
    use_job,
    voice_part,
    without_remarks,
)
from languages import LANGUAGES, NAMES, PAIR, PAIRS
from lengths import FILL_SPEED, actor_ends, speech_length
from references import fallback_voice
from voicecast import cast_of, line_id, load_voices, voice_sig

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
QA_ROUNDS = 3  # rounds of fresh takes for flagged lines after the first check
MAX_REMIX_QA_RECHECKS = 2  # additional QA passes when a re-mix changes checked audio
PREP_CHUNK = 4  # parts prepped, separated and drafted together, after the first part
UNREADABLE_GRACE = 60  # s a script may stay unreadable before run --watch stops for the director
PY = backend.vs_python()
UV = ["uv", "run", "--no-project"]
ROCM_TORCH = gpu.uv_torch_args()  # AMD: VoiceStudio's ROCm build of torch, in the tools' environments too
SEPARATE = gpu.separate_command()
SECOND = UV + [
    "--python",
    "3.12",
    "--with",
    "sherpa-onnx",
    "--with",
    "soundfile",
    "--with",
    "scipy",
    "--with",
    "pykakasi",
    "--with",
    "huggingface_hub",
    "python",
    "scripts/second.py",
]
if sys.platform == "darwin" or ROCM_TORCH:  # onnxruntime-gpu is NVIDIA-only
    SUBS = UV + [
        "--python",
        "3.12",
        "--with",
        "rapidocr",
        "--with",
        "onnxruntime",
        "python",
        "scripts/subs.py",
    ]
else:
    SUBS = UV + [
        "--python",
        "3.12",
        "--with",
        "rapidocr",
        "--with",
        "onnxruntime-gpu[cuda,cudnn]",
        "python",
        "scripts/subs.py",
    ]
SIGNS = SUBS[:-1] + ["scripts/signs.py"]
AMERICAN_RENDER = {"line_ref": False, "fill": True, "dips": False, "cast_lines": False, "voice": "american"}
ACTOR_RENDER = {"line_ref": True, "fill": True, "dips": True, "cast_lines": True, "voice": "actor"}
ENV = {**backend.full_env(), "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
GPU_FULL = re.compile(r"out of memory|Generation failed", re.I)  # the backend's cache filled the card
BACKEND_RESTART = [PY, "scripts/backend.py", "restart"]
RETRY = ("render failed", "lineqa failed")  # problems a new run retries; the rest wait for a script change


# ---- jobs and parts ----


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
    if job_layout(slug) == "flat" and not flat_ok:
        raise SystemExit(f"{slug}: {FLAT}")
    # The job's cast is the one every tool reads and writes, here and in the tools it starts.
    use_job(slug)
    ENV["DUB_JOB"] = slug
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


def subtitles_only(job):
    """A job with no voices subtitles its video: nothing is cloned or rendered."""
    return not job["voices"]


def parts(job):
    pj = load_json(split_dir(job["slug"]) / "parts.json")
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
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        save_json(path, data)


def job_dir_of(name):
    seg = load_json(part_dir(name) / "segments.json")
    return core.JOBS / seg["job_id"] if seg else None


def film_time(seconds):
    return f"{int(seconds // 3600)}:{int(seconds % 3600 // 60):02d}:{seconds % 60:04.1f}"


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def pause_checkpoint():
    """An optional supervisor can request a pause between completed tool steps."""
    marker = os.environ.get("DUB_PAUSE_FILE")
    if marker and pathlib.Path(marker).is_file():
        log("Pause requested; finishing background checks before stopping at this checkpoint")
        for process, *_ in SECOND_RUN.values():
            process.wait()
        raise SystemExit(75)


def tool(job, label, cmd, logname):
    """Run a step, retaining earlier retry logs; return success, its output and what
    it reported (core.report_result, kept beside the log as <logname>.result.json).
    The runner decides from the report; the output is for messages and the log."""
    pause_checkpoint()
    logs = logs_dir(job["slug"])
    logs.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    log(f"{label} ...")
    path = logs / f"{logname}.log"
    if path.exists():
        path.replace(path.with_name(f"{path.stem}.previous-{time.time_ns()}.log"))
    reported = logs / f"{logname}.result.json"
    reported.unlink(missing_ok=True)  # an earlier attempt's report says nothing about this one
    with open(path, "w", encoding="utf-8") as f:  # written as it runs, to follow a long render
        env = {**ENV, RESULT_ENV: str(reported)}
        r = subprocess.run(cmd, cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT)
    out = path.read_text(encoding="utf-8", errors="replace")
    try:
        result = load_json(reported, {})
    except ValueError:
        result = {}
    log(f"{label} {'ok' if r.returncode == 0 else 'FAILED'} ({time.time() - t0:.0f} s)")
    return r.returncode == 0, out, result if isinstance(result, dict) else {}


# ---- preparing ----


def split(job):
    pdir = split_dir(job["slug"])
    if (pdir / "parts.json").exists():
        return True
    try:
        import faster_whisper  # noqa: F401

        py = [PY]
    except ImportError:
        py = UV + ["--python", "3.12", "--with", "faster-whisper", "python"]
    cmd = py + ["scripts/split.py", job["video"], "--minutes", str(job["split"]["minutes"]), "--out", str(pdir)]
    for w in job["split"]["whole"]:
        cmd += ["--whole", w]
    return tool(job, "split", cmd, "split")[0]


def original_only(p):
    try:
        script = load_script(p["name"])
    except ScriptError:
        return False
    return script is not None and not script["lines"]


def drafted(p):
    return (part_dir(p["name"]) / "draft.json").exists()


def prep_chunk(ps):
    """The parts to prepare next: the first part to dub on its own, so the director
    can start on it, then PREP_CHUNK at a time in film order. Each chunk is prepped,
    separated and drafted before the next starts, so drafts keep coming while the
    models still load once per chunk."""
    todo = [p for p in ps if not original_only(p) and not drafted(p)]
    return todo[: PREP_CHUNK if any(drafted(p) for p in ps) else 1]


def prepare_step(job, ps):
    """One unit of preparation, run whenever no part is ready to render: prep one
    part of the current chunk, or separate, read the captions of or draft the
    chunk. Returns 'busy', 'done' or 'failed'."""
    chunk = prep_chunk(ps)
    if not chunk:
        # Text in the picture, for translating: after the drafts, which the director needs first.
        for p in ps if job.get("signs") else []:
            if not (part_dir(p["name"]) / "signs.json").exists():
                command = SIGNS + [p["name"]]
                if not (part_dir(p["name"]) / "segments.json").exists():
                    src, tgt = job_langs(job)
                    command += ["--video", p["file"], "--source", src, "--target", tgt]
                if not tool(job, f"signs {p['name']}", command, f"signs-{p['name']}")[0]:
                    problem(job, f"signs.py failed on {p['name']}")
                    return "failed"
                return "busy"
        return "done"
    names = [p["name"] for p in chunk]
    label = names[0] if len(names) == 1 else f"{names[0]}..{names[-1].rsplit('-', 1)[-1]}"
    for p in chunk:
        if not (part_dir(p["name"]) / "segments.json").exists():
            src, tgt = job_langs(job)
            ok, out, result = tool(
                job,
                f"prep {p['name']}",
                [PY, "scripts/dub.py", "prep", p["file"], "--source", src, "--target", tgt]
                + (["--subtitles-only"] if subtitles_only(job) else []),
                f"prep-{p['name']}",
            )
            if not ok and result.get("no_speech"):
                # No speech at all (a silent channel card): nothing to dub, so it stays original.
                part_dir(p["name"]).mkdir(parents=True, exist_ok=True)
                write_json(part_dir(p["name"]) / "script.json", {"lines": []})
                log(f"{p['name']}: no speech, left original")
                return "busy"
            if not ok:
                problem(job, f"prep {p['name']} failed: {last_error(out)}")
                return "failed"
            return "busy"
    todo = [n for n in names if not (job_dir_of(n) / "separator.json").exists()]
    if todo:
        if not tool(job, f"separate {label}", SEPARATE + todo, f"separate-{label}")[0]:
            problem(job, "separate.py failed (see its log)")
            return "failed"
        return "busy"
    for n in names:
        if job.get("captions") and not (part_dir(n) / "subs.json").exists():
            extra = {"open": ["--open"], "auto": ["--auto"]}.get(job["captions"], [])
            if not tool(job, f"subs {n}", SUBS + [n] + extra, f"subs-{n}")[0]:
                problem(job, f"subs.py failed on {n}")
                return "failed"
            return "busy"
    if not tool(job, f"draft {label}", [PY, "scripts/draft.py"] + names, f"draft-{label}")[0]:
        problem(job, "draft.py failed (see its log)")
        return "failed"
    return "busy"


SECOND_RUN = {}


def collect_second(job):
    """Record a finished secondary transcription without starting another batch."""
    proc = SECOND_RUN.get(job["slug"])
    if not proc or proc[0].poll() is None:
        return
    # Done either way: a failure is reported once, not retried every pass.
    job["second"] = sorted(set(job.get("second", [])) | set(proc[1]))
    save_job(job)
    if proc[0].returncode:
        problem(job, f"second.py failed (see {proc[2].name}); run it by hand if you need its opinions")
    proc[2].close()
    SECOND_RUN.pop(job["slug"])


def second(job, ps):
    """second.py on the CPU, in the background: the director reads its log while directing."""
    collect_second(job)
    if job["slug"] in SECOND_RUN:
        return
    # A part the director left original (credits, a commercial block) has no lines to check:
    # minutes of song or advertising would only cost CPU.
    todo = [
        p["name"]
        for p in ps
        if (part_dir(p["name"]) / "draft.json").exists()
        and p["name"] not in job.get("second", [])
        and not original_only(p)
    ]
    if todo:
        logs = logs_dir(job["slug"])
        logs.mkdir(parents=True, exist_ok=True)
        f = open(logs / f"second-{time.strftime('%H%M%S')}.log", "w", encoding="utf-8")
        log(f"second.py over {len(todo)} parts in the background (CPU)")
        SECOND_RUN[job["slug"]] = (
            subprocess.Popen(SECOND + todo, cwd=ROOT, env=ENV, stdout=f, stderr=subprocess.STDOUT),
            todo,
            f,
        )


def problem(job, text):
    log(f"PROBLEM: {text}")
    job.setdefault("problems", [])
    if text not in job["problems"]:
        job["problems"].append(text)
        save_job(job)
    return False


def last_error(out):
    lines = [l for l in out.strip().splitlines() if l.strip()]
    errs = [l for l in lines if re.search(r"error|failed|exception|exit", l, re.I)]
    return (errs or lines or ["no output"])[-1].strip()[:300]


# ---- directing hand-off ----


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


def derived_script(script, voice):
    """The script a voice renders from: the director's, with "text_us" for the American voice."""
    if voice == "actor":
        return script
    s = {k: v for k, v in script.items() if k not in ("ready", "render")}
    s["lines"] = []
    for line in script["lines"]:
        spoken = dict(line)
        if "text_us" in spoken:
            # The American voice may say something entirely different.
            spoken["text"] = spoken.pop("text_us")
            spoken.pop("subtitle", None)
        s["lines"].append(spoken)
    s["render"] = dict(AMERICAN_RENDER)
    if "ambience" in script.get("render", {}):
        s["render"]["ambience"] = script["render"]["ambience"]
    return s


def variant(job, p, voice):
    """The voice's work folder for part p, set up (script, VoiceStudio job, stems); None if it isn't ready."""
    name = voice_part(p["name"], voice)
    base = part_dir(p["name"])
    script = load_script(p["name"])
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
                raise ScriptError(f"{p['name']}: script.json isn't valid JSON ({error})") from error
        return name
    work = part_dir(name)
    work.mkdir(parents=True, exist_ok=True)
    write_json(work / "script.json", derived_script(script, voice))
    if not script["lines"]:
        return name
    if not (work / "segments.json").exists():
        # Same audio as the actor's part: a fork of its VoiceStudio job shares its media
        # and stems, with nothing uploaded or separated again.
        ok, out, _ = tool(job, f"fork {name}", [PY, "scripts/dub.py", "fork", name], f"fork-{name}")
        if not ok:
            problem(job, f"fork {name} failed: {last_error(out)}")
            return None
    if (job_dir_of(p["name"]) / "separator.json").exists() and not (job_dir_of(name) / "separator.json").exists():
        # Uploaded before forks, and stopped before its stems were shared.
        problem(job, f"{name}: no separated stems; remove {work / 'segments.json'} to fork {p['name']} again")
        return None
    return name


# ---- rendering and QA, one part in one voice ----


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
        return set(st["qa_take_hashes"]) != {line_id(line) for line in script["lines"]}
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
    script = load_script(p["name"])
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
    for line in script["lines"]:
        lid = line_id(line)
        path = take_wav(segment["job_id"], lid, target)
        try:
            before = path.stat()
            raw = path.read_bytes()
            after = path.stat()
        except OSError as error:
            raise ValueError(f"{name}: missing or unreadable current take {lid}: {path}") from error
        if not raw or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError(f"{name}: empty or changing current take {lid}: {path}")
        result[lid] = hashlib.sha256(raw).hexdigest()
    return result


def advance(job, name):
    """One step for a part in one voice: 'busy' (did something), 'final', or 'blocked'."""
    work = part_dir(name)
    script = load_script(name)
    if not script["lines"]:
        return "final"
    path = work / "state.json"
    st = load_json(path, {})
    sha = script_sha(script)
    rewritten = not rendered_from(st, script)
    if rewritten or cast_changed(st, script):
        # A rebuilt voice starts the part over as a changed script does: its lines
        # have new ids and no takes, and a problem recorded for the old ones is moot.
        if st:
            log(f"{name}: {'script' if rewritten else 'a voice'} changed, rendering again")
        for f in ("reroll.json", "reroll-left.json"):
            (work / f).unlink(missing_ok=True)
        st = {"script": sha, "cast": cast_sha(script), "round": 0, "stage": "render", "verify_export": True}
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
            current = current_take_hashes(name, script)
        except (OSError, ValueError) as error:
            st["problem"] = str(error)
            save()
            return "blocked"
        if current == st["qa_take_hashes"]:
            return "final"
        log(f"{name}: current takes changed since QA; checking the current audio")
        st["stage"] = "qa"
        save()
        return "busy"
    if stage in ("render", "remix"):
        what = {"render": "render" if not st["round"] else f"round {st['round']}", "remix": "re-mix"}[stage]
        ok, out, result = tool(
            job,
            f"{what} {name}",
            [PY, "scripts/dub.py", "generate", name, "--match-level"],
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
                st["problem"] = f"render failed twice: {last_error(out)}"
            elif GPU_FULL.search(out):
                # As a step of its own, which waits for the GPU: another job may be mid-render.
                tool(job, "restart the backend (out of GPU memory)", BACKEND_RESTART, "backend-restart")
            else:
                backend.ensure()
            save()
            return "blocked" if st.get("problem") else "busy"
        st["fails"] = 0
        if stage == "render":
            st["stage"] = "qa"
        else:
            try:
                current = current_take_hashes(name, script)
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
                log(f"{name}: re-mix changed checked takes; returning to QA")
        save()
        return "busy"
    if stage == "qa":
        ok, out, result = tool(
            job,
            f"qa {name}" + (f" (round {st['round']})" if st["round"] else ""),
            [PY, "scripts/lineqa.py", name, "--reroll"],
            f"qa-{name}-{st['round']}",
        )
        if not ok:
            st["problem"] = f"lineqa failed: {last_error(out)}"
            save()
            return "blocked"
        try:
            st["qa_take_hashes"] = current_take_hashes(name, script)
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


# ---- delivery and report ----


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
        script = load_script(p["name"]) or {"lines": []}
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
        script = load_script(p["name"])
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
        save_job(job)


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def publish(job, delivered, earlier=None):
    """Publish a verified library copy. Two jobs can have the same source or destination."""
    if not job.get("original"):
        return None
    with open(core.WORK / "publish.lock", "a+") as lock:
        while True:
            try:
                gpulock._try_lock(lock)
                break
            except BlockingIOError:
                time.sleep(1)
            except PermissionError:
                if os.name != "nt":
                    raise
                time.sleep(1)  # Windows reports a held byte-range lock as EACCES.
        try:
            return _publish(job, pathlib.Path(delivered), earlier)
        except OSError as error:
            problem(job, f"library publication failed: {error}")
            return None


def _publish(job, delivered, earlier):
    original = pathlib.Path(job["original"])
    folder = original.parent
    # Only new dub jobs have a fingerprint of the library input from intake.
    intake = job.get("original_sha256")
    video = folder / delivered.name
    if intake:
        video = (
            original if original.suffix.lower() == delivered.suffix.lower() else original.with_suffix(delivered.suffix)
        )
    sidecars = sorted(
        f
        for f in delivered.parent.iterdir()
        if f != delivered and f.name.startswith(delivered.stem + ".") and (not intake or f.suffix in {".srt", ".ass"})
    )
    before = {pathlib.Path(f["path"]): f["sha256"] for f in (earlier or {}).get("files", [])}
    if intake:
        before.setdefault(original, intake)

    def target_state(target, digest):
        if target.is_symlink():
            problem(job, f"refusing to replace a link at {target}")
            return False, False
        current = file_sha256(target) if target.exists() else None
        if current is not None and current not in (digest, before.get(target)):
            problem(job, f"the library file at {target} differs from this job's input or previous delivery")
            return False, False
        return True, current == digest

    # Find conflicts in every destination before publishing any file. A sidecar
    # conflict must not leave an unrecorded video that prevents the next attempt.
    planned = [(delivered, video, file_sha256(delivered))]
    planned += [(f, folder / (video.stem + f.name[len(delivered.stem) :]), file_sha256(f)) for f in sidecars]
    remove_original = intake and video != original
    if remove_original and not target_state(original, intake)[0]:
        return None
    if intake and not original.exists() and not video.exists():
        problem(job, f"library input is missing: {original}")
        return None
    if not all(target_state(target, digest)[0] for _, target, digest in planned):
        return None
    files = []
    for f, target, digest in planned:
        allowed, identical = target_state(target, digest)
        if not allowed:
            return None
        if not identical:
            tmp = folder / f".{f.name}.{os.getpid()}.{time.time_ns()}.partial"
            try:
                shutil.copy2(f, tmp)
                if file_sha256(tmp) != digest:
                    problem(job, f"the library copy of {f.name} doesn't match the delivery")
                    return None
                # Copying a large video takes time: check the destination again.
                allowed, identical = target_state(target, digest)
                if not allowed:
                    return None
                if not identical:
                    os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
        files.append({"path": str(target), "sha256": digest, "size": target.stat().st_size})
    if remove_original and original.exists():
        # The container changed. Both paths must still match before retiring the input.
        source_stat = original.stat()
        if not target_state(original, intake)[0]:
            return None
        if file_sha256(video) != files[0]["sha256"]:
            problem(job, f"the published video changed during delivery: {video}")
            return None
        latest = original.stat()
        if not os.path.samestat(source_stat, latest) or (source_stat.st_mtime_ns, source_stat.st_size) != (
            latest.st_mtime_ns,
            latest.st_size,
        ):
            problem(job, f"the library input changed during delivery: {original}")
            return None
        original.unlink()
    log(f"published {files[0]['path']} (SHA-256 checked)")
    return {"path": files[0]["path"], "files": files, "at": time.strftime("%Y-%m-%d %H:%M")}


def verify_part(name, script, st):
    """Reconcile the director's script with the last QA and the actual MP4 to be assembled."""
    if not is_final(st, script):
        raise ValueError("not final for the current script and cast")
    current = current_take_hashes(name, script)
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
        script = load_script(p["name"])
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
    log(f"Verified {counts['takes']} takes and timings, {counts['exports']} exports, {counts['legacy']} legacy parts")
    return counts


def cmd_verify(args):
    job = load_job(args.slug)
    if subtitles_only(job):
        raise SystemExit("no rendered takes in a subtitles-only job")
    try:
        verify_job(job, parts(job))
    except (OSError, ValueError, ScriptError) as exc:
        raise SystemExit(f"Verification failed: {exc}") from exc


def deliver_job(job, ps):
    import deliver

    sha = delivery_sha(job, ps)
    done = job.get("delivered") or {}
    if done.get("state") == sha and pathlib.Path(done.get("path", "")).exists():
        if done.get("published") or not job.get("original"):
            return True
        return delivered(job, pathlib.Path(done["path"]), sha, done, done.get("metadata"))  # retry publication
    if subtitles_only(job):
        ok, out, result = tool(
            job, "assemble subtitles", [PY, "scripts/assemble.py", job["slug"], "--subtitles"], "assemble"
        )
        if not ok or not result.get("output"):
            return problem(job, f"assemble.py failed for the subtitles: {last_error(out)}")
        log(f"deliver into {pathlib.Path(job['source']).name}")
        out = deliver.deliver_subtitles(job["source"], pathlib.Path(result["output"]), job_langs(job))
        return delivered(job, out, sha, done)
    dubs = {}
    for voice in job["voices"]:
        cmd = [PY, "scripts/assemble.py", job["slug"], "--voice", voice]
        if job.get("quicktime_audio"):
            cmd.append("--quicktime-audio")
        ok, out, result = tool(job, f"assemble {voice}", cmd, f"assemble-{voice}")
        if not ok or not result.get("output"):
            return problem(job, f"assemble.py failed for the {voice} voice: {last_error(out)}")
        dubs[voice] = pathlib.Path(result["output"])
    log(f"deliver into {pathlib.Path(job['source']).name}")
    engines = set()
    for p in ps:
        if not (load_script(p["name"]) or {}).get("lines"):
            continue
        for voice in dubs:
            receipt = load_json(part_dir(voice_part(p["name"], voice)) / "generate-result.json", {})
            policy = receipt.get("client", {}).get("policy", {})
            engines.add(policy.get("engine") or "unknown")
            if policy.get("render_mode", {}).get("voice") == "american":
                engines.add("Chatterbox VC")
    metadata = deliver.dub_metadata(job.get("director_model"), ", ".join(sorted(engines)) or "original audio only")
    out = deliver.deliver(
        job["source"],
        dubs,
        job["default"],
        job_langs(job),
        quicktime_audio=bool(job.get("quicktime_audio")),
        metadata=metadata,
    )
    return delivered(job, out, sha, done, metadata)


def delivered(job, out, sha, done, metadata=None):
    """Record a delivery and publish it in the video library."""
    previous = done.get("published") or done.get("publication_previous")
    job["source"] = str(out)
    job["delivered"] = {"path": str(out), "at": time.strftime("%Y-%m-%d %H:%M"), "state": sha}
    if metadata:
        job["delivered"]["metadata"] = metadata
    if previous:
        # Keep replacement authority across a failed copy or a process exit.
        # It is not the new publication, so deliver_job must still retry it.
        job["delivered"]["publication_previous"] = previous
    job.pop("problems", None)
    save_job(job)
    if job.get("original"):
        published = publish(job, out, previous)
        if published is None:
            return False
        job["delivered"]["published"] = published
        job["delivered"].pop("publication_previous", None)
        save_job(job)
    return True


def report(job, ps, quiet=False):
    """work/jobs/<slug>/report.md: what to listen for, with film times."""
    md = [f"# {job['title']}", ""]
    if job.get("delivered"):
        published = job["delivered"].get("published")
        where = published["path"] if published else job["delivered"]["path"]
        md += [f"Delivered: `{where}` ({job['delivered']['at']})", ""]
        for key, value in job["delivered"].get("metadata", {}).items():
            md += [f"{key}: `{value}`", ""]
        if published:
            for file in published.get("files", []):
                if file["path"] == where:
                    md += [f"SHA-256: `{file['sha256']}`", ""]
                    break
    src, tgt = job_langs(job)
    md += [
        f"{NAMES[src]} -> {NAMES[tgt]}; "
        + (
            "subtitles only"
            if subtitles_only(job)
            else f"voices: {', '.join(VOICE_LABEL[v] for v in job['voices'])} (default: {VOICE_LABEL[job['default']]})"
        ),
        "",
    ]
    problems = list(job.get("problems", []))
    listen, original, flags, cues = [], [], {v: [] for v in job["voices"]}, []
    timing = {v: [] for v in job["voices"]}
    for p in ps:
        try:
            script = load_script(p["name"])
        except ScriptError as error:
            problems.append(str(error))
            continue
        if script is None:
            problems.append(f"{p['name']}: not directed yet")
            continue
        for line in script["lines"] + script.get("captions", []):
            if line.get("listen"):
                listen.append((p["start"] + line["start"], line["text"], line["listen"]))
        if not script["lines"]:
            original.append(f"{film_time(p['start'])}-{film_time(p['end'])}")
            continue
        if subtitles_only(job):
            if not script.get("ready"):
                problems.append(f"{p['name']}: not marked ready")
            cues += [
                (p["start"] + line["start"], p["start"] + line["end"], line["text"])
                for line in script["lines"] + script.get("captions", [])
            ]
        for voice in job["voices"]:
            name = voice_part(p["name"], voice)
            st = load_json(part_dir(name) / "state.json", {})
            if st.get("problem"):
                problems.append(f"{name} ({VOICE_LABEL[voice]}): {st['problem']}")
            elif st.get("stage") != "final":
                problems.append(f"{name} ({VOICE_LABEL[voice]}): not finished ({st.get('stage', 'not rendered')})")
            for r in load_json(part_dir(name) / "reroll-left.json", []):
                flags[voice].append((p["start"] + r["start"], r["text"], r.get("got", "")))
            seg = load_json(part_dir(name) / "segments.json")
            if seg and st.get("stage") == "final":
                lines = load_json(part_dir(name) / "script.json")["lines"]
                for line, end in zip(lines, actor_ends(seg["job_id"], lines)):
                    wav = take_wav(seg["job_id"], line_id(line), langs(name)[1])
                    if end is not None and wav.exists():
                        timing[voice].append(end - speech_length(wav))
    if problems:
        md += ["## Needs attention", ""] + [f"- {t}" for t in problems] + [""]
    md += ["## Check against the original" if subtitles_only(job) else "## Listen for", ""]
    if listen:
        md += (
            ["Director's notes:", ""] + [f'- {film_time(t)} "{text}": {why}' for t, text, why in sorted(listen)] + [""]
        )
    for voice in job["voices"]:
        if flags[voice]:
            md += [
                f"Still flagged by QA after a fresh take ({VOICE_LABEL[voice]}): names Whisper doesn't know "
                "and near-misses, or garbles:",
                "",
            ]
            md += [f'- {film_time(t)} "{text}" heard as "{got}"' for t, text, got in sorted(flags[voice])] + [""]
    if not listen and not any(flags.values()):
        md += ["Nothing flagged.", ""]
    md += ["## Numbers", ""]
    if cues:
        md.append("- " + subtitles.summary(cues, tgt))
    for voice in job["voices"]:
        d = timing[voice]
        if d:
            within = sum(abs(x) <= 0.25 for x in d) / len(d)
            med = sorted(abs(x) for x in d)[len(d) // 2]
            md.append(
                f"- {VOICE_LABEL[voice]}: {len(d)} lines with measured actor endings; "
                f"{within:.0%} end within 0.25 s of the actor "
                f"(median {med:.2f} s); {len(flags[voice])} still flagged"
            )
    if original:
        what = "Not subtitled" if subtitles_only(job) else "Left in the original (not dubbed)"
        md += ["", f"{what}: {', '.join(original)}"]
    path = job_dir(job["slug"]) / "report.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    if not quiet:
        print("\n".join(md))
    return path


# ---- commands ----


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
    if job_file(slug).exists():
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
    missing = [other for other in args.voices_from if not job_file(other).exists()]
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
    save_job(job)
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


def ready_problems(script, voices=None, american=False, actor=True):
    """Clear structural failures before a ready mark can queue a render.

    None for voices means subtitles only. Overlap and cue order are directing
    choices. Each spoken occurrence needs its own ID in the backend request.
    """
    if not isinstance(script, dict):
        return ["script must be an object"]

    def finite(value):
        try:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        except OverflowError:
            return False

    problems = []
    if "render" in script and not isinstance(script["render"], dict):
        problems.append("render must be an object")
    elif isinstance(script.get("render"), dict) and "ref_prefix" in script["render"]:
        if not isinstance(script["render"]["ref_prefix"], bool):
            problems.append("render.ref_prefix must be true or false")
    mode = script.get("render", {})
    if isinstance(mode, dict) and "ambience" in mode:
        try:
            ambience.validate(mode["ambience"])
            if mode["ambience"] and (voices is None or not script.get("lines")):
                problems.append("render.ambience needs spoken dub lines")
        except ValueError as error:
            problems.append(str(error))
    if isinstance(mode, dict) and "fallback_voices" in mode:
        mapping = mode["fallback_voices"]
        if not isinstance(mapping, dict):
            problems.append("render.fallback_voices must be an object")
        else:
            for key, selected in mapping.items():
                if not isinstance(key, str) or not isinstance(selected, str) or not selected.strip():
                    problems.append("render.fallback_voices must map voice keys to nonblank voice keys")
                elif voices is not None:
                    try:
                        if key not in voices:
                            raise ValueError("source voice is absent from voices.json")
                        fallback_voice({"voice": key}, mode, voices)
                    except ValueError as error:
                        problems.append(f"render.fallback_voices[{key}]: {error}")
    for field in ("lines", "captions"):
        if field not in script and field != "lines":
            continue
        entries = script.get(field)
        if not isinstance(entries, list):
            problems.append(f"{field} must be a list")
            continue
        for i, line in enumerate(entries):
            label = f"{field}[{i}]"
            if not isinstance(line, dict):
                problems.append(f"{label} must be an object")
                continue
            times = []
            for key in ("start", "end"):
                value = line.get(key)
                valid = finite(value)
                if not valid:
                    problems.append(f"{label}.{key} must be a finite number")
                times.append(valid)
            if all(times) and (line["start"] < 0 or line["end"] <= line["start"]):
                problems.append(f"{label} needs 0 <= start < end")
            if field == "lines" and "actor_end" in line:
                if not finite(line["actor_end"]) or (
                    all(times) and not line["start"] < line["actor_end"] <= line["end"]
                ):
                    problems.append(f"{label}.actor_end must be a finite time inside the line's window")
            if field == "lines" and "ref_prefix" in line and not isinstance(line["ref_prefix"], bool):
                problems.append(f"{label}.ref_prefix must be true or false")
            if field == "lines" and "speed" in line:
                if not finite(line["speed"]) or not FILL_SPEED[0] <= line["speed"] <= FILL_SPEED[1]:
                    problems.append(f"{label}.speed must be finite and between {FILL_SPEED[0]} and {FILL_SPEED[1]}")
            if not isinstance(line.get("text"), str):
                problems.append(f"{label}.text must be text")
            elif field == "lines" and not line["text"].strip():
                problems.append(f"{label}.text must be nonblank text")
            if "subtitle" in line and (not isinstance(line["subtitle"], str) or not line["subtitle"].strip()):
                problems.append(f"{label}.subtitle must be nonblank text")
            if field == "lines" and voices is not None:
                voice = line.get("voice")
                if not isinstance(voice, str) or voice not in voices:
                    problems.append(f"{label}.voice must name a key in voices.json")
                elif "fallback_voice" in line:
                    try:
                        fallback_voice(line, mode if isinstance(mode, dict) else {}, voices)
                    except ValueError as error:
                        problems.append(f"{label}.fallback_voice: {error}")
                if american and "text_us" in line:
                    if not isinstance(line["text_us"], str) or not line["text_us"].strip():
                        problems.append(f"{label}.text_us must be nonblank text")
    if "subtitle_layout" in script:
        problems += ass.layout_problems(script["subtitle_layout"])
    if "signs" in script:
        problems += ass.sign_problems(script["signs"])
    if not problems and voices is not None:
        for variant, enabled in (("actor", actor), ("american", american)):
            if not enabled:
                continue
            seen = {}
            for i, line in enumerate(derived_script(script, variant)["lines"]):
                lid = line_id(line, voices)
                if lid in seen:
                    problems.append(
                        f"{variant} lines[{i}] shares a take ID with lines[{seen[lid]}]; give the repeat a distinct take number"
                    )
                else:
                    seen[lid] = i
    return problems


def cmd_ready(args):
    job = load_job(args.slug)
    names = {p["name"][-2:]: p["name"] for p in parts(job)}
    voices = None if subtitles_only(job) else load_voices()
    if voices is not None and not isinstance(voices, dict):
        raise SystemExit("voices.json must be an object keyed by voice name")
    pending = []
    for nn in args.parts:
        name = names.get(f"{int(nn):02d}")
        try:
            script = load_json(part_dir(name) / "script.json") if name else None
        except json.JSONDecodeError as exc:
            raise SystemExit(f"part {nn}: invalid script.json: {exc}") from exc
        if script is None:
            raise SystemExit(f"part {nn}: no script.json yet")
        problems = ready_problems(script, voices, american="american" in job["voices"], actor="actor" in job["voices"])
        if problems:
            raise SystemExit(f"{name}: cannot mark ready:\n  " + "\n  ".join(problems))
        pending.append((name, script))
    for name, script in pending:
        mark_ready(name, script)
        print(f"{name}: ready")


def mark_ready(name, checked):
    """Set a part's ready mark on the script that was checked: if the file was saved
    again since, what it holds now wasn't checked, and it is left without the mark."""

    def mark(current):
        if current != checked:
            raise SystemExit(f"{name}: script.json changed while it was checked: not marked ready, check it again")
        return None if current.get("ready") else {**current, "ready": True}

    update_json(part_dir(name) / "script.json", mark)


def cmd_hold(args):
    """Hold delivery until the director's audits are done (the marker held() reads), or release it."""
    job = load_job(args.slug)
    path = hold_file(job["slug"])
    if args.release:
        if path.exists():
            path.unlink()
            print(f"{job['slug']}: delivery released; run delivers once every part is final")
        else:
            print(f"{job['slug']}: delivery was not held")
        return 0
    path.write_text((args.reason or "held by the director") + "\n", encoding="utf-8")
    print(f"{job['slug']}: delivery held ({held(job)}); parts still render and go through QA")
    return 0


def cmd_status(args):
    job = load_job(args.slug, flat_ok=True)
    ps = parts(job)
    print(
        f"{job['slug']}: {pathlib.Path(job['source']).name}; {' -> '.join(job_langs(job))}; "
        + ("subtitles only" if subtitles_only(job) else f"voices {', '.join(job['voices'])}")
        + (f"; delivered {job['delivered']['at']}" if job.get("delivered") else "")
        + (f"; delivery held: {held(job)}" if held(job) else "")
    )
    if job_layout(job["slug"]) == "flat":
        print(f"  {FLAT}")
    elif not ps:
        print("  not split yet")
    for p in ps:
        name = p["name"]
        try:
            script = load_script(name)
        except ScriptError as error:
            print(f"  {name}  {film_time(p['start'])}  INVALID SCRIPT  {error}")
            continue
        prep = "prepped" if (part_dir(name) / "segments.json").exists() else "-"
        sep = "separated" if job_dir_of(name) and (job_dir_of(name) / "separator.json").exists() else "-"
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
            if st and script and script["lines"] and not rendered_from(st, derived_script(script, voice)):
                cols.append(f"{voice}: script changed; render pending")
                continue
            if st and script and script["lines"] and cast_changed(st, derived_script(script, voice)):
                cols.append(f"{voice}: a voice changed; render pending")
                continue
            if (
                script
                and script["lines"]
                and st.get("stage") == "final"
                and "qa_take_hashes" in st
                and not st.get("problem")
                and not finished(p, voice)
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
        print(f"  {name}  {film_time(p['start'])}  {prep:8s} {sep:9s} {draft:7s} {direction:13s} " + "  ".join(cols))
        for voice, message in problems:
            print(f"      {voice}: {message}")
    for t in job.get("problems", []):
        print(f"  problem: {t}")


@contextlib.contextmanager
def only_run(slug, what="run"):
    """One run per job: a second one would render the same parts, write over the
    first one's states and deliver twice. The lock is the operating system's, so it
    goes with the process that holds it, however it ends."""
    home = job_dir(slug)
    home.mkdir(parents=True, exist_ok=True)
    with open(home / "run.lock", "a+") as lock:
        try:
            gpulock._try_lock(lock)
        except OSError:
            owner = load_json(home / "run.owner", {})
            who = f" ({owner['what']}, pid {owner['pid']}, since {owner['since']})" if owner else ""
            raise SystemExit(
                f"{slug}: another dub_anything.py is working on this job{who}: "
                f"follow it with status {slug}, or stop it before starting another"
            ) from None
        try:
            save_json(home / "run.owner", {"what": what, "pid": os.getpid(), "since": time.strftime("%m-%d %H:%M")})
            yield
        finally:
            gpulock._unlock(lock)


def cmd_run(args):
    job = load_job(args.slug)
    with only_run(job["slug"], "run --watch" if args.watch else "run"):
        try:
            return run_job(args, job)
        finally:
            if args.slug in SECOND_RUN:
                # The watcher may have reloaded the job or saved a delivery since startup.
                collect_second(load_job(args.slug))


def run_job(args, job):
    if not subtitles_only(job) and not backend.ensure():
        raise SystemExit("the VoiceStudio backend won't start (scripts/backend.py status)")
    if not split(job):
        return problem(job, "split.py failed") or 2
    ps = parts(job)
    job.pop("problems", None)
    save_job(job)
    try:
        adopt_fingerprints(job, ps)
    except ScriptError as error:
        return problem(job, f"{error}: fix it and start run again") or 2
    # A later failure on a previously blocked part is new, including the same
    # failure after the director has changed its script.
    known = set()
    for p in ps:  # a new run retries what failed for reasons outside the script
        for v in job["voices"]:
            path = part_dir(voice_part(p["name"], v)) / "state.json"
            st = load_json(path, {})
            if st.get("problem", "").startswith(RETRY):
                log(f'{voice_part(p["name"], v)}: retrying after "{st.pop("problem")[:80]}"')
                st["fails"] = 0
                write_json(path, st)
            if st.get("problem"):
                known.add((voice_part(p["name"], v), st.get("script"), st["problem"]))
    seen, new_block, held_logged, unreadable = set(), False, None, {}
    while True:
        pause_checkpoint()
        second(job, ps)
        busy = blocked = False
        for p in ps:
            try:
                if not ready(p) or not (original_only(p) or drafted(p)):
                    continue
                for voice in job["voices"]:
                    name = variant(job, p, voice)
                    if name is None:
                        blocked = True
                        continue
                    while (state := advance(job, name)) == "busy":
                        busy = True
                    if state == "blocked":
                        blocked = True
                        st = load_json(part_dir(name) / "state.json", {})
                        block = (name, st.get("script"), st.get("problem"))
                        if block not in seen:
                            seen.add(block)
                            log(f"BLOCKED {name}: {st.get('problem')}")
                            new_block |= block not in known
            except ScriptError as error:  # saved between ready()'s look and the render's
                UNREADABLE[p["name"]] = str(error)
        # A script that can't be read may be a save in progress: the part waits. One
        # that stays that way is the director's to fix, like any blocked part.
        unreadable = {name: unreadable.get(name, time.time()) for name in UNREADABLE}
        for name, since in unreadable.items():
            if (name, UNREADABLE[name]) not in seen:
                seen.add((name, UNREADABLE[name]))
                log(f"WAITING {UNREADABLE[name]}")
            if not args.watch or time.time() - since >= UNREADABLE_GRACE:
                blocked = new_block = True
        if not busy:
            # Preparation fills the time no ready part needs: renders never wait for
            # the rest of the video to be prepped.
            step = prepare_step(job, ps)
            if step == "failed":
                return 2
            busy = step == "busy"
        # With --signs, signs.py reads every part before delivery, however early the parts were ready.
        signs_read = not job.get("signs") or all((part_dir(p["name"]) / "signs.json").exists() for p in ps)
        try:
            final = signs_read and all(ready(p) and all(finished(p, v) for v in job["voices"]) for p in ps)
        except ScriptError:
            final = False
        if not final:
            # A part is at work again (its script changed): say once more when it's all
            # final, or a director waiting for that line to release the hold waits on silence.
            held_logged = None
        elif reason := held(job):
            # Everything is rendered and checked: the director audits it before it's packaged.
            if reason != held_logged:
                log(
                    f"every part is final; delivery held ({reason}): "
                    f"scripts/dub_anything.py hold {job['slug']} --release to deliver"
                )
                held_logged = reason
            final = False
            if not args.watch and not busy:
                return 0
        if final:
            if SECOND_RUN.get(job["slug"]):
                SECOND_RUN[job["slug"]][0].wait()
                collect_second(job)
            try:
                if not subtitles_only(job):
                    try:
                        verify_job(job, ps, automatic=True)
                    except (OSError, ValueError) as exc:
                        problem(job, f"pre-delivery verification failed: {exc}")
                        return 2
                if not deliver_job(job, ps):
                    return 2
            except ScriptError as error:  # saved again just as everything was final
                log(f"WAITING {error}")
                continue
            path = report(job, ps, quiet=True)
            done = job["delivered"]
            log(f"delivered {(done.get('published') or done)['path']}; report {path}")
            return 0
        if not blocked:
            new_block = False  # the director fixed it since: nothing left to stop for
        # A block stops the run once nothing else is left to do. Until then the other
        # ready parts render and the rest prepares: stopping at once left a ready part
        # unrendered and three parts undrafted while the director fixed one line.
        if blocked and not busy and (new_block or not args.watch):
            for name in unreadable:
                problem(job, UNREADABLE[name])
            log("waiting on the director: see scripts/dub_anything.py status " + job["slug"])
            report(job, ps, quiet=True)
            return 2
        if not args.watch and not busy:
            left = [p["name"] for p in ps if not ready(p)]
            log(f"nothing more to do now; scripts not ready: {', '.join(left) or 'none'}")
            return 0
        if not busy:
            time.sleep(30)
            job = load_job(job["slug"])


def cmd_report(args):
    job = load_job(args.slug, flat_ok=True)
    report(job, parts(job))


def bulk_folders(slug):
    """A job's own regenerable folders: its bulk/, or for a job made before bulk/
    (core.job_layout) what has gone there since: media/, logs/ and each part's
    references, takes and sign sheets (core.BULKY)."""
    home = job_dir(slug)
    if job_layout(slug) != "folder":
        return [bulk_dir(slug)]
    nested = [part / sub for part in sorted((home / "parts").glob("*")) for sub in core.BULKY]
    return [home / "media", home / "logs"] + nested


def disposable(job):
    """What a job can make again: its bulk/ (bulk_folders) and VoiceStudio's folders
    for its parts (every <slug>-... folder, a re-prep's included). Slugs have no
    hyphen, so another job's folders never match."""
    slug = job["slug"]
    return [d for d in bulk_folders(slug) if d.exists()] + sorted(core.JOBS.glob(f"{slug}-*"))


def tree_size(paths):
    """Bytes under the paths, a file hard-linked twice counted once."""
    seen, total = set(), 0
    for root in paths:
        root = pathlib.Path(root)
        files = [root] if root.is_file() else (pathlib.Path(d) / f for d, _, fs in os.walk(root) for f in fs)
        for f in files:
            try:
                st = os.stat(f, follow_symlinks=False)
            except OSError:
                continue
            if (st.st_dev, st.st_ino) not in seen:
                seen.add((st.st_dev, st.st_ino))
                total += st.st_size
    return total


def gib(n):
    return f"{n / 2**30:.2f} GiB"


def cmd_cleanup(args):
    """List what a delivered job keeps and what it can delete; with --delete, delete it.
    Kept: everything at the top of work/jobs/<slug>/ (scripts, states, the cast, notes,
    scratch, the report) and the dub published in the library. Deleted: the job's
    bulk/ (the source copy, split parts and renders, per-line references, kept takes,
    sign sheets, logs) and VoiceStudio's folders for its parts. Before deleting, the
    published files are checked against the hashes recorded when they were published:
    a dub that exists only in bulk/ is deleted only with --force."""
    job = load_job(args.slug)
    slug = job["slug"]
    home = job_dir(slug)
    own = bulk_folders(slug)
    keep = sorted(p for p in home.iterdir() if p not in own)
    # An earlier layout keeps a part's regenerable folders inside the part's own.
    nested = [d for d in own if d.parent != home and d.exists()]
    print(f"{slug}: keep {gib(tree_size(keep) - tree_size(nested))} in {home}:")
    print("  " + "  ".join(p.name + ("/" if p.is_dir() else "") for p in keep))
    done = job.get("delivered") or {}
    safe = bool(done.get("published"))
    for f in (done.get("published") or {}).get("files", []):
        ok = pathlib.Path(f["path"]).exists() and file_sha256(f["path"]) == f["sha256"]
        safe &= ok
        print(f"  {f['path']}: " + ("published, SHA-256 matches" if ok else "MISSING OR CHANGED since publishing"))
    if not done:
        print("  not delivered yet")
    elif not done.get("published"):
        print(f"  the dub was not published in the library: {done['path']} is the only copy")
    drop = disposable(job)
    sizes = {d: tree_size([d]) for d in drop}
    print(f"delete {gib(sum(sizes.values()))}:")
    backend = [d for d in drop if d.parent == core.JOBS]
    for d in drop:
        if d not in backend and d not in nested:
            print(f"  {d}  {gib(sizes[d])}")
    if nested:
        names = ", ".join(f"{sub}/" for sub in core.BULKY)
        print(f"  {home / 'parts'}: {len(nested)} folders ({names})  {gib(sum(sizes[d] for d in nested))}")
    if backend:
        names = f"{backend[0].name}" + (f" ... {backend[-1].name}" if len(backend) > 1 else "")
        n = sum(sizes[d] for d in backend)
        print(f"  {core.JOBS}: {len(backend)} VoiceStudio folders, {names}  {gib(n)}")
    if not args.delete:
        print("nothing deleted: --delete deletes these" + ("" if safe else " (with --force, see above)"))
        return 0
    if not safe and not args.force:
        raise SystemExit("not deleting: the dub isn't verified in the library (--force deletes anyway)")
    with only_run(slug, "cleanup --delete"):  # not under a run that is still using them
        return delete_bulk(job, drop, own, sizes)


def path_crosses_link(path):
    """Reject redirected ancestors, while allowing Windows short names and case aliases."""
    path = pathlib.Path(path).absolute()
    try:
        for current in (path, *path.parents):
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                return True  # FILE_ATTRIBUTE_REPARSE_POINT includes Windows junctions.
    except OSError:
        return True  # A path we cannot verify is never a deletion target.
    return False


def delete_bulk(job, drop, own, sizes):
    slug = job["slug"]
    own_targets = {d.resolve() for d in own if not path_crosses_link(d)}
    backend_root = None if path_crosses_link(core.JOBS) else core.JOBS.resolve()

    def writable(func, path, _):
        os.chmod(path, 0o666)  # Windows refuses to delete a read-only file
        func(path)

    failed = []
    for d in drop:
        # Only the job's own folders, never through a link to somewhere else.
        target = None if path_crosses_link(d) else d.resolve()
        mine = target in own_targets or (
            target is not None and target.parent == backend_root and target.name.startswith(f"{slug}-")
        )
        if not mine:
            failed.append(f"{d}: not one of the job's own folders")
            continue
        try:
            shutil.rmtree(target, onerror=writable)
        except OSError as error:
            failed.append(f"{d}: {error}")
    freed = sum(n for d, n in sizes.items() if not d.exists())
    job["cleaned"] = {"at": time.strftime("%Y-%m-%d %H:%M"), "freed": freed}
    save_job(job)
    print(f"deleted {gib(freed)}")
    for line in failed:
        print(f"  not deleted: {line}")
    return 1 if failed else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("new")
    a.add_argument("video")
    a.add_argument("--director-model", help="model ID used to direct the dub (written into the delivered video)")
    a.add_argument("--source", default="ja", help="language the video speaks (default ja)")
    a.add_argument("--target", default="en", help="language to dub it into (default en)")
    a.add_argument(
        "--voices",
        choices=["actor", "american", "both", "none"],
        default="actor",
        help="the dub's voices; none subtitles the video instead of dubbing it",
    )
    a.add_argument(
        "--quicktime-audio",
        action="store_true",
        help="tag English original audio as und to prefer the dub in QuickTime",
    )
    a.add_argument("--slug")
    a.add_argument(
        "--voices-from",
        action="append",
        default=[],
        metavar="SLUG",
        help="also cast from another job's voices (an earlier episode); repeatable",
    )
    a.add_argument("--minutes", type=float, default=3)
    a.add_argument("--whole", action="append", default=[], metavar="A-B")
    a.add_argument("--captions", action="store_true", help="the picture carries captions: run subs.py")
    a.add_argument("--auto-text", action="store_true", help="detect caption/subtitle styles and signs automatically")
    a.add_argument(
        "--subtitles",
        action="store_true",
        help="the film subtitles its foreign-language speech in the picture: run subs.py --open",
    )
    a.add_argument(
        "--signs",
        action="store_true",
        help="text in the picture worth translating (signs, diagrams, title cards): run signs.py",
    )
    a.set_defaults(fn=cmd_new)
    for name, fn in (
        ("run", cmd_run),
        ("status", cmd_status),
        ("report", cmd_report),
        ("verify", cmd_verify),
        ("cleanup", cmd_cleanup),
    ):
        b = sub.add_parser(name)
        b.add_argument("slug")
        b.set_defaults(fn=fn)
        if name == "run":
            b.add_argument("--watch", action="store_true", help="keep waiting for scripts until delivered")
        if name == "cleanup":
            b.add_argument("--delete", action="store_true", help="delete what it lists (it only lists without)")
            b.add_argument("--force", action="store_true", help="delete even when the dub isn't safely published")
    h = sub.add_parser("hold", help="hold delivery for the director's audits, or --release it")
    h.add_argument("slug")
    h.add_argument("--reason", help="why delivery waits (shown by status and run)")
    h.add_argument("--release", action="store_true", help="remove the hold: the next run delivers")
    h.set_defaults(fn=cmd_hold)
    c = sub.add_parser("ready")
    c.add_argument("slug")
    c.add_argument("parts", nargs="+")
    c.set_defaults(fn=cmd_ready)
    args = ap.parse_args()
    sys.exit(args.fn(args) or 0)


if __name__ == "__main__":
    main()
