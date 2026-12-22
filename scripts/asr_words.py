"""Careful transcription with word timings (beam 5, no VAD filter), in the source language.

Usage: scripts/asr_words.py <wav> [offset_seconds]         a wav file (offset is added to printed times)
       scripts/asr_words.py <clip> <t0> <t1>               a stretch of a prepped clip's separated vocals,
                                                           plus where the VAD hears speech in it
       scripts/asr_words.py <clip> <t0> <t1> <t0> <t1> ... [<clip> <t0> <t1> ...]
                                                           several stretches, of one clip or more, in one
                                                           turn on the GPU: the model loads once, and the
                                                           wait for the GPU lock (minutes while a job
                                                           renders) comes once
Options: --model <repo>  (default Systran/faster-whisper-large-v3)
         --lang en    the language spoken, e.g. for speech already in the target language (default:
                      the clip's source language; for a voice's reference, a job's voices/<key>.wav, the
                      source language of the part it was built from; else ja)
"""

import argparse
import pathlib
import sys

from dubbing.core import JOBS, langs, load_json, part_dir, use_job, whisper_setup
from dubbing.casting.voicecast import load_voices

whisper_setup()  # VoiceStudio's downloaded Whisper + cuDNN 8
from faster_whisper.audio import decode_audio  # noqa: E402
from faster_whisper.vad import VadOptions, get_speech_timestamps  # noqa: E402
from dubbing.audio.whisper_safe import WhisperModel, hold_gpu_for_whisper  # noqa: E402

USAGE = "usage: scripts/asr_words.py <clip> <t0> <t1> [<t0> <t1> ...] [<clip> <t0> <t1> ...]"


def number(text):
    try:
        return float(text)
    except ValueError:
        return None


def stretches(clip, tokens):
    """[(clip, t0, t1)] from the words after the first clip: pairs of times, and
    another clip's name before its own pairs."""
    out, pending, timed = [], [], False
    for token in tokens:
        value = number(token)
        if value is None:
            if pending:
                raise SystemExit(f"{USAGE}\n{clip}: {pending[0]:g} has no end time")
            if not timed:
                raise SystemExit(f"{USAGE}\n{clip}: no times")
            clip, timed = token, False
            continue
        pending.append(value)
        if len(pending) == 2:
            t0, t1 = pending
            if not 0 <= t0 < t1:
                raise SystemExit(f"{clip} {t0:g}-{t1:g}: needs 0 <= t0 < t1")
            out.append((clip, t0, t1))
            pending, timed = [], True
    if pending or not timed:
        raise SystemExit(f"{USAGE}\n{clip}: " + (f"{pending[0]:g} has no end time" if pending else "no times"))
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("source", help="a wav file, or a prepped clip name")
    ap.add_argument(
        "times", nargs="*", help="offset for a wav; t0 t1 for a clip (more pairs, and more clips with theirs)"
    )
    ap.add_argument("--model", default="Systran/faster-whisper-large-v3")
    ap.add_argument("--lang", help="language spoken (default: the clip's source language)")
    args = ap.parse_args()

    seg_doc = part_dir(args.source) / "segments.json"
    wav = pathlib.Path(args.source).resolve()
    if wav.parent.name == "voices" and (wav.parent.parent / "job.json").exists():
        use_job(wav.parent.parent.name)  # a voice's reference: its job's cast says where it's from
    if args.lang is None:
        voice = load_voices().get(pathlib.Path(args.source).stem, {})
        args.lang = (
            langs(args.source)[0] if seg_doc.exists() else langs(voice["from"])[0] if voice.get("from") else "ja"
        )
    if seg_doc.exists():
        jobs, vocals = [], {}
        todo = stretches(args.source, args.times)
        for clip, t0, t1 in todo:
            if clip not in vocals:
                doc = part_dir(clip) / "segments.json"
                if not doc.exists():
                    raise SystemExit(f"{clip}: not prepped (no segments.json)")
                vocals[clip] = decode_audio(str(JOBS / load_json(doc)["job_id"] / "vocals.wav"), sampling_rate=16000)
            audio = vocals[clip][int(t0 * 16000) : int(t1 * 16000)]
            spans = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=120, speech_pad_ms=30))
            heard = " ".join(f"{t0 + s['start'] / 16000:.2f}-{t0 + s['end'] / 16000:.2f}" for s in spans)
            title = f"--- {clip} {t0:.2f}-{t1:.2f}\n" if len(todo) > 1 else ""
            jobs.append((title + "speech: " + heard, audio, t0))
    else:
        if len(args.times) > 1 or (args.times and number(args.times[0]) is None):
            raise SystemExit("usage: scripts/asr_words.py <wav> [offset_seconds]")
        jobs = [(None, args.source, number(args.times[0]) if args.times else 0.0)]

    hold_gpu_for_whisper()
    model = WhisperModel(args.model, device="auto", compute_type="default")
    for header, source, offset in jobs:
        if header:
            print(header)
        segs, _ = model.transcribe(
            source,
            language=args.lang,
            beam_size=5,
            vad_filter=False,
            condition_on_previous_text=False,
            word_timestamps=True,
        )
        for s in segs:
            words = " ".join(f"{w.word}[{w.start + offset:.2f}]" for w in s.words)
            print(f"{s.start + offset:6.2f}-{s.end + offset:6.2f}  {s.text}\n        {words}")


if __name__ == "__main__":
    main()
