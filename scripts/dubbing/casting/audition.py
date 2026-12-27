"""Hear actor references on target-language lines in a separate VoiceStudio job.

    cast.py audition sample-01 --lines 2 7 8
    cast.py audition sample-01 --phrases work/jobs/sample/scratch/trial.json

Line numbers start at zero. A phrases file maps exact cast keys to lists of
short translations. No production takes, queue, American fork or script edits.
Each take's pitch is shown in semitones from the one its actor usually speaks at,
once `qa.py check` has measured the actor's lines: a clip in an ordinary pitch can
still give short lines that aren't.
"""

import argparse
import os
import secrets
import statistics
import string
import subprocess
import sys
from pathlib import Path

import requests
import soundfile as sf

from dubbing import core
from dubbing.audio import pitch
from dubbing.casting.references import fallback_voice
from dubbing.casting.voicecast import line_id, load_voices, spoken_text, voice_sig
from dubbing.qa import take_pitch
from dubbing.rendering import client, part_setup


def selections(script, indices, phrases, voices):
    if phrases is not None:
        if (
            not isinstance(phrases, dict)
            or not phrases
            or any(not isinstance(rows, list) or not rows for rows in phrases.values())
        ):
            raise ValueError("expected a nonempty list of phrases per voice")
        pairs = [(key, text) for key, rows in phrases.items() for text in rows]
    else:
        pairs = []
        if not indices:
            raise ValueError("choose at least one line or give a phrases file")
        for i in indices:
            if not script or not 0 <= i < len(script["lines"]):
                raise ValueError(f"no directed line {i}")
            line = script["lines"][i]
            pairs.append((fallback_voice(line, script.get("render", {}), voices), spoken_text(line)))
    for key, text in pairs:
        if key not in voices or not isinstance(text, str) or not text.strip():
            raise ValueError(f"unknown voice or empty phrase for {key!r}")
    return pairs


def trial_script(pairs, source, duration):
    lines = []
    for i, (key, text) in enumerate(pairs):
        start = 1 + i * 7
        if start + 5.5 > duration:
            raise ValueError("choose fewer lines or a longer prepped part")
        lines.append(
            {
                "start": start,
                "end": start + 5.5,
                "voice": key,
                "text": text,
                source: "",
                "line_ref": False,
                "take": i + 1,
            }
        )
    return {
        "lines": lines,
        "render": {
            "voice": "actor",
            "line_ref": False,
            "ref_prefix": False,
            "fill": False,
            "predict_speed": False,
            "dips": True,
            "cast_lines": True,
        },
    }


def away(wav, key, voices, usual):
    """How many semitones a take is from the pitch its actor usually speaks at (`usual`:
    {voice: Hz}), or None with nothing voiced in it or nothing known of the actor."""
    normal = usual.get(voices[key].get("register_of", key))
    hz = pitch.median(*pitch.read(wav)) if normal else None
    return round(take_pitch.semitones(hz, normal), 1) if hz else None


def heights(manifest):
    """A row for each reference: where its takes lie from the actor's usual pitch, nearest first."""
    by = {}
    for item in manifest:
        if item["semitones"] is not None:
            by.setdefault(item["voice"], []).append(item["semitones"])
    middle = {key: statistics.median(found) for key, found in by.items()}
    return [
        f"  {key}  {middle[key]:+.1f}, furthest {max(by[key], key=abs):+.1f}"
        for key in sorted(by, key=lambda key: abs(middle[key]))
    ]


def reel(trial, job_id, target, voices, folder, seed, usual):
    """Concatenate the takes and record the exact reference, offset and pitch of each."""
    samples = bytearray()
    manifest = []
    for line in trial["lines"]:
        key = line["voice"]
        wav = core.take_wav(job_id, line_id(line, voices), target)
        pcm = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-i", str(wav),
                                       "-ac", "1", "-ar", "24000", "-f", "s16le", "-"])  # fmt: skip
        if not pcm:
            raise ValueError(f"empty take {wav}")
        if samples:
            samples.extend(bytes(14400))
        manifest.append(
            dict(
                at=len(samples) / 48000,
                voice=key,
                reference=voice_sig(key, voices),
                seed=seed,
                text=line["text"],
                semitones=away(wav, key, voices, usual),
            )
        )
        samples.extend(pcm)
    out = folder / "audition.mp3"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", "-",
                    "-af", "loudnorm=I=-18:LRA=12:TP=-1.5", "-ar", "24000", "-b:a", "96k", str(out)],
                   input=samples, check=True)  # fmt: skip
    core.save_json(folder / "index.json", manifest)
    for item in manifest:
        off = "" if item["semitones"] is None else f"{item['semitones']:+5.1f}  "
        print(f"{item['at']:6.2f}s  {item['voice']}  {off}{item['text']}")
    if rows := heights(manifest):
        print("semitones from the actor's usual pitch, each reference's median:\n" + "\n".join(rows))
    print(out)


def audition(part, indices=None, phrases=None, seed=None):
    slug = core.job_of(part)
    if not slug or "." in part or not core.segments_of(part) or core.segments_of(part).get("subtitles_only"):
        raise ValueError("choose a prepped base part of a dub job")
    core.use_job(slug)
    src, tgt = core.langs(part)
    voices = load_voices()
    script = core.load_json(core.part_dir(part) / "script.json")
    pairs = selections(script, indices, phrases, voices)
    if seed is not None and (not 0 <= seed < 2**31 or any("clips" not in voices[k] for k, _ in pairs)):
        raise ValueError("fixed seeds require recorded clips and an integer from 0 through 2**31-1")
    duration = sf.info(core.vocals_wav(part)).duration
    trial = trial_script(pairs, src, duration)
    name = part + ".audition" + "".join(secrets.choice(string.ascii_lowercase) for _ in range(10))
    dest = core.job_dir(slug) / "scratch" / name
    dest.mkdir(parents=True)
    work = core.part_dir(name)
    work.mkdir()
    print(f"Audition in {dest}", flush=True)
    try:
        part_setup.fork(name, source=part)
        job = core.segments_of(name)["job_id"]
        with (work / f"{src}.srt").open("rb") as f:
            requests.post(
                f"{client.API}/dub/import-srt/{job}",
                files={"file": ("source.srt", f, "application/x-subrip")},
                timeout=30,
            ).raise_for_status()
        core.save_json(work / "script.json", trial)
        env = dict(os.environ, DUB_JOB=slug)
        generate = ["dub.py", "generate", name, "--voice", "actor", "--no-export"]
        if seed is not None:
            generate.extend(["--seed", str(seed)])

        def run(cmd):
            subprocess.run([sys.executable, str(core.HERE / cmd[0]), *cmd[1:]], cwd=core.ROOT, env=env, check=True)

        run(generate)
        reel(trial, job, tgt, voices, dest, seed, take_pitch.usual(part))
        print("Ready to listen. Line QA pending.", flush=True)
        run(["qa.py", "lines", name, "--all"])
    finally:
        work.rename(dest / "records")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("part")
    parser.add_argument("--seed", type=int, help="use the same OmniVoice seed across references with recorded clips")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--lines", type=int, nargs="+")
    source.add_argument("--phrases", type=Path)
    args = parser.parse_args()
    try:
        if args.phrases and not args.phrases.is_file():
            parser.error(f"missing {args.phrases}")
        audition(args.part, args.lines, core.load_json(args.phrases) if args.phrases else None, args.seed)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
