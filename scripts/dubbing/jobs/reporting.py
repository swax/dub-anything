"""Write the director’s report with film times and the remaining listening checks."""

from dubbing.casting.voicecast import line_id, load_voices
from dubbing.core import VOICE_LABEL, job_dir, langs, load_json, part_dir, take_wav, voice_part
from dubbing.jobs import job_state
from dubbing.jobs.directed_script import subtitles_only
from dubbing.languages import NAMES
from dubbing.rendering.lengths import actor_ends, speech_length
from dubbing.subtitles import reading as subtitles

EARLY = 0.9  # s a take stops before its actor does, from which the report names the line
NAMED = 20  # lines it names at most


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
    src, tgt = job_state.job_langs(job)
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
    film = job.get("delivered", {}).get("film", [])  # what qa.py film found in the finished film
    problems += [f"the finished film, {row['track']}: {message}" for row in film for message in row["found"]]
    listen, original, flags, cues = [], [], {v: [] for v in job["voices"]}, []
    timing = {v: [] for v in job["voices"]}
    early = {v: [] for v in job["voices"]}
    for p in ps:
        try:
            script = job_state.load_script(p["name"])
        except job_state.ScriptError as error:
            problems.append(str(error))
            continue
        if script is None:
            problems.append(f"{p['name']}: not directed yet")
            continue
        for line in script["lines"] + script.get("captions", []):
            if line.get("listen"):
                listen.append((p["start"] + line["start"], line["text"], line["listen"]))
        if not script["lines"]:
            original.append(f"{job_state.film_time(p['start'])}-{job_state.film_time(p['end'])}")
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
                heard = f'heard as "{r.get("got", "")}"' + (f"; pitch: {r['pitch']}" if r.get("pitch") else "")
                flags[voice].append((p["start"] + r["start"], r["text"], heard))
            seg = load_json(part_dir(name) / "segments.json")
            if seg and st.get("stage") == "final":
                lines = load_json(part_dir(name) / "script.json")["lines"]
                voices = load_voices()
                for line, end in zip(lines, actor_ends(seg["job_id"], lines)):
                    wav = take_wav(seg["job_id"], line_id(line, voices), langs(name)[1])
                    if end is not None and wav.exists():
                        left = end - speech_length(wav)
                        timing[voice].append(left)
                        if left >= EARLY:
                            early[voice].append((left, p["start"] + line["start"], line["text"]))
    if problems:
        md += ["## Needs attention", ""] + [f"- {t}" for t in problems] + [""]
    md += ["## Check against the original" if subtitles_only(job) else "## Listen for", ""]
    if listen:
        md += (
            ["Director's notes:", ""]
            + [f'- {job_state.film_time(t)} "{text}": {why}' for t, text, why in sorted(listen)]
            + [""]
        )
    for voice in job["voices"]:
        if flags[voice]:
            md += [
                f"Still flagged by QA after a fresh take ({VOICE_LABEL[voice]}): names Whisper doesn't know "
                "and near-misses, garbles, or a take far from its actor's pitch:",
                "",
            ]
            md += [f'- {job_state.film_time(t)} "{text}" {heard}' for t, text, heard in sorted(flags[voice])] + [""]
    if not listen and not any(flags.values()):
        md += ["Nothing flagged.", ""]
    md += ["## Numbers", ""]
    if cues:
        md.append("- " + subtitles.summary(cues, tgt))
    md += [f"- The finished film, {row['track']}: {row['rest']}" for row in film]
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
            worst = sorted(sorted(early[voice], reverse=True)[:NAMED], key=lambda e: e[1])
            if worst:
                md.append(
                    f"- {len(early[voice])} stop {EARLY} s or more before the actor does. "
                    "Read these against the original, in case the translation left something out:"
                )
                md += [f'  - {job_state.film_time(t)} "{text}" ({left:.1f} s)' for left, t, text in worst]
    if original:
        what = "Not subtitled" if subtitles_only(job) else "Left in the original (not dubbed)"
        md += ["", f"{what}: {', '.join(original)}"]
    path = job_dir(job["slug"]) / "report.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    if not quiet:
        print("\n".join(md))
    return path
