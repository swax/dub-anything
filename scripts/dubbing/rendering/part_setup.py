"""Prepare source audio, register shared media and fork a second voice variant."""

import json
import pathlib
import re
import shutil
import subprocess
import time

import requests

from dubbing import core
from dubbing.audio import ambience
from dubbing.core import ROOT, base_part, load_json, new_vs_job_id, part_dir, report_result, save_json, srt_time
from dubbing.languages import LANGUAGES, NAMES, PAIRS
from dubbing.rendering import client
from dubbing.runtime import backend, gpu

# How VoiceStudio's transcription says it found no speech (its error event has no code for it).
NO_SPEECH = "produced no segments"


def prep_subtitles(video, work, src, tgt):
    """A part to subtitle, not dub: no voices are cloned, so nothing needs VoiceStudio.
    Its job folder (<part>-local, beside VoiceStudio's own) holds the audio as
    VoiceStudio would (audio_hq.wav); audio.py separate adds the stems and audio.py draft
    transcribes, and every tool that reads a part's vocals finds them there."""
    for code in (src, tgt):
        if code not in LANGUAGES:
            raise SystemExit(f"no languages/{code}.py: the scripts know {', '.join(sorted(LANGUAGES))}")
    job_id = re.sub(r"[^A-Za-z0-9_-]", "-", video.stem)[:56] + "-local"
    folder = core.JOBS / job_id
    folder.mkdir(parents=True, exist_ok=True)
    print(f"{video.name}: audio only, for subtitles ({NAMES[src]} -> {NAMES[tgt]}); job {job_id}")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-map", "0:a:0", "-vn",
                    "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(folder / "audio_hq.wav")], check=True)  # fmt: skip
    doc = {
        "job_id": job_id,
        "video": str(video),
        "source_lang": src,
        "target_lang": tgt,
        "subtitles_only": True,
        "segments": [],
    }
    save_json(work / "segments.json", doc, indent=2)


def cmd_prep(args):
    video = pathlib.Path(args.video)
    work = part_dir(video.stem)
    work.mkdir(parents=True, exist_ok=True)
    if args.subtitles_only:
        return prep_subtitles(video, work, args.source, args.target)
    if base_part(video.stem) != video.stem:
        return fork(video.stem)
    if (args.source, args.target) not in PAIRS:
        raise SystemExit(f"{args.source} -> {args.target}: the scripts know {sorted(PAIRS)}")
    require_shared_media()
    # Before the backend loads anything for it, so a prep that fails halfway counts too.
    backend.mark_prep()

    print(f"upload {video.name} ({NAMES[args.source]} -> {NAMES[args.target]})")
    with open(video, "rb") as f:
        r = requests.post(
            f"{client.API}/dub/upload",
            files={"video": (video.name, f, "video/mp4")},
            # Named for the part, so VoiceStudio's folder says whose it is. Not separated
            # there: the Roformer stems from audio.py separate replace htdemucs's, which only cost GPU time.
            data={
                "source_lang": args.source,
                "input_type": "video",
                "job_id": new_vs_job_id(video.stem),
                "external_stems": "true",
            },
            timeout=300,
        )
    r.raise_for_status()
    job = r.json()
    job_id = job["job_id"]
    print(f"  job {job_id}")
    client.wait_task(job["task_id"], {"ready"})
    separate(video.stem, job_id)

    print("transcribe + diarize")
    client.ensure_diarizer()
    # VoiceStudio's per-segment references serve only renders without a script (auto:
    # profiles). Cutting and transcribing them cost 7 minutes a part with Whisper on the CPU.
    params = {"per_segment_refs": "true" if args.segment_refs else "false"}
    if args.speakers:
        params["num_speakers"] = args.speakers
    final, t0 = None, time.time()
    with requests.get(
        f"{client.API}/dub/transcribe-stream/{job_id}", params=params, stream=True, timeout=(10, 3600)
    ) as r:
        r.raise_for_status()
        for ev, d in client.sse(r):
            if ev == "final":
                final = d
            elif ev == "warning":
                print(f"  [{time.time() - t0:5.0f}s] warning: {json.dumps(d, ensure_ascii=False)[:300]}")
            elif ev == "error":
                if isinstance(d, dict) and not d.get("code") and NO_SPEECH in str(d.get("detail", "")):
                    report_result(no_speech=True)  # the runner leaves the part in the original
                raise RuntimeError(f"transcribe error: {json.dumps(d, ensure_ascii=False)}")
            elif ev == "start":
                print(f"  [{time.time() - t0:5.0f}s] start {d}")
            elif ev == "done":
                break
    if final is None:
        raise RuntimeError("transcription ended without a final event")
    print(f"  [{time.time() - t0:5.0f}s] final: {len(final['segments'])} segments")

    doc = {
        "job_id": job_id,
        "video": str(video),
        "source_lang": args.source,
        "target_lang": args.target,
        "speaker_clones": final.get("speaker_clones"),
        "segments": final["segments"],
    }
    save_json(work / "segments.json", doc, indent=2)

    with open(work / f"{args.source}.srt", "w", encoding="utf-8") as f:
        for i, s in enumerate(final["segments"], 1):
            f.write(f"{i}\n{srt_time(s['start'])} --> {srt_time(s['end'])}\n[{s.get('speaker_id')}] {s['text']}\n\n")
    for s in final["segments"]:
        print(
            f"{s['id']}  {s['start']:6.2f}-{s['end']:6.2f}  {s.get('speaker_id')}  "
            f"{s.get('profile_id') or '-'}  {s['text']}"
        )


def upload_fields(spec):
    """The form fields POST /dub/upload takes, from a backend's OpenAPI document."""
    body = spec.get("paths", {}).get("/dub/upload", {}).get("post", {}).get("requestBody", {})
    schema = body.get("content", {}).get("multipart/form-data", {}).get("schema", {})
    if "$ref" in schema:
        schema = spec.get("components", {}).get("schemas", {}).get(schema["$ref"].rsplit("/", 1)[-1], {})
    return set(schema.get("properties", {}))


def shared_media_gaps(spec):
    """What a backend's OpenAPI document lacks of the three things prep and a second
    voice need: an upload that waits for the client's stems, attaching them, forking."""
    paths = spec.get("paths", {})
    gaps = []
    if "external_stems" not in upload_fields(spec):
        gaps.append("upload for external stems")
    if "/dub/stems/{job_id}" not in paths:
        gaps.append("attach stems")
    if "/dub/fork/{job_id}" not in paths:
        gaps.append("fork jobs")
    return gaps


def require_shared_media():
    """The pinned VoiceStudio fork uploads without separating, takes a client's stems
    and forks jobs; an older checkout would separate with htdemucs, transcribe that
    and upload every voice again."""
    try:
        spec = client.backend_get("/openapi.json").json()
    except (requests.RequestException, ValueError):
        return  # can't tell: the requests below fail on their own if it's missing
    gaps = shared_media_gaps(spec if isinstance(spec, dict) else {})
    if gaps:
        raise SystemExit(
            f"this VoiceStudio can't {', '.join(gaps)}: update vendor/VoiceStudio "
            "(python scripts/setup.py --init-only) and restart the backend"
        )


def separate(name, job_id):
    """Separate a part's voices with audio.py separate (its own environment; this
    process's GPU hold covers it) and make its stems the job's voices and bed,
    which VoiceStudio transcribes, diarizes and mixes over."""
    print("separate the voices (audio.py separate)")
    try:
        subprocess.run(gpu.separate_command() + [name, "--job", job_id], cwd=ROOT, check=True)
    except OSError:
        raise SystemExit("separating the voices needs uv on PATH (see docs/setup/environments.md)") from None
    r = requests.post(
        f"{client.API}/dub/stems/{job_id}", json={"vocals": "vocals.wav", "no_vocals": "no_vocals.wav"}, timeout=120
    )
    if not r.ok:
        raise RuntimeError(f"attach stems to {job_id}: {r.status_code} {r.text[:300]}")
    print("  stems attached")


def fork(name, *, source=None):
    """Another voice of a prepped part (<part>.us): a VoiceStudio job over the part's
    media, hard-linked by the backend, so nothing is uploaded, extracted or separated
    again. It takes the part's transcript and pair (the renders send their own lines)."""
    base = source or base_part(name)
    doc = load_json(part_dir(base) / "segments.json")
    if not doc:
        raise SystemExit(f"{name}: prep {base} first")
    require_shared_media()
    # The backend refuses an id it still knows (409): in its history, when cleanup
    # deleted that job's folder, or held by a delete. The next number is free.
    taken = set()
    while True:
        job_id = new_vs_job_id(name, taken)
        with ambience.stable_bed(core.JOBS / doc["job_id"]):
            r = requests.post(f"{client.API}/dub/fork/{doc['job_id']}", json={"job_id": job_id}, timeout=300)
        if r.status_code != 409 or len(taken) == 20:
            break
        taken.add(job_id)
    if not r.ok:
        raise RuntimeError(f"fork {doc['job_id']} as {job_id}: {r.status_code} {r.text[:300]}")
    marker = core.JOBS / doc["job_id"] / "separator.json"
    if marker.exists():  # Dub Anything's own record of which separator made the stems
        shutil.copy2(marker, core.JOBS / job_id / "separator.json")
    work = part_dir(name)
    work.mkdir(parents=True, exist_ok=True)
    src = core.langs(base)[0]
    save_json(work / "segments.json", {**doc, "job_id": job_id}, indent=2)
    if (part_dir(base) / f"{src}.srt").exists():
        shutil.copy2(part_dir(base) / f"{src}.srt", work / f"{src}.srt")
    print(
        f"{name}: job {job_id}, forked from {doc['job_id']}; transcript from {base} ({len(doc['segments'])} segments)"
    )
