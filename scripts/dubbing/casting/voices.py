"""Build and check the cast's voices (the job's voices.json, core.voices_file).

Usage:
  scripts/cast.py voices spans <clip> <a-b> [<a-b> ...]     where the VAD hears speech around candidate clips (CPU)
  scripts/cast.py voices add <key> <from-clip> '<clips>' '<ref_text>' [--replace] [--fallback-of <voice>]
  scripts/cast.py voices check <key> [<key> ...]            transcribe each clip of a voice's joined reference (GPU)
  scripts/cast.py voices sim <key> <key> [<key> ...]        speaker-embedding similarity between voices' references (GPU)
  scripts/cast.py voices score <clip> <a-b> [<a-b> ...]     who each stretch sounds like, against the show's cast (GPU)

spans: a reference clip must start and end in a pause. Each candidate a-b (seconds in
the clip's separated vocals) is shown with the speech spans around it: OK when none
crosses its edges or comes within 0.15 s of them, CROSS when one runs across an edge,
TIGHT when one starts or stops just outside it.

add: '<clips>' is JSON, [[a, b], ["<other clip>", a, b], ...], as in voices.json. The
entry is written under a lock, so directors working on a show in parallel can add
voices at the same time, and the job's voices/<key>.wav is built. An existing key is refused
unless --replace, a borrowed one (job.json "voices_from") too. Replacing a voice
re-renders all its lines. --fallback-of <voice> adds the key as another reference of
that character ("register_of", "register": "conversation"): the complete, ordinary
three-to-five-second utterance a script's render.fallback_voices routes its unsafe
lines to (docs/directing/render.md). Casting and pace estimates count it as the
character; no line is cast to it.

Each command works on the cast of the job its clip belongs to; check and sim, given
only keys, find the job whose cast has them ($DUB_JOB names it when several do).

check: every phrase of a reference must be complete and its ref_text must say exactly
what is said (see "Voice-reference leakage" in docs/directing/gotchas.md).

sim: two references of the same person score well above unrelated voices (in one
film, 0.5 against 0.1-0.3), e.g. when two directors built the same character.

score: the speaker scores audio.py draft gives a line, for any stretch of a clip's vocals
(half of a line, a window you're about to draw), against the show's own voices and the
lines already cast to them in its other parts, best three first.
"""

import json
import sys

from dubbing.casting.voicecast import load_voices, update_voices, voice_clips, voice_wav
from dubbing.core import JOBS, adopt_job, langs, load_json, part_dir, script_files, whisper_setup

SR = 16000


def speech(clip):
    """Where the VAD hears speech in a clip's separated vocals: (start, end) pairs in seconds."""
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    seg = load_json(part_dir(clip) / "segments.json")
    audio = decode_audio(str(JOBS / seg["job_id"] / "vocals.wav"), sampling_rate=SR)
    options = VadOptions(min_silence_duration_ms=120, speech_pad_ms=30)
    return [(s["start"] / SR, s["end"] / SR) for s in get_speech_timestamps(audio, options)]


def spans(clip, ranges):
    found = speech(clip)
    for rng in ranges:
        a, b = (float(x) for x in rng.split("-"))
        near = [(s, e) for s, e in found if e > a - 1.5 and s < b + 1.5]
        edge = 0.02  # VAD times are rounded; a span starting at the clip's start is fine
        cross = any(s < t - edge and e > t + edge for s, e in near for t in (a, b))
        tight = any(a - 0.15 < e <= a - edge or b + edge <= s < b + 0.15 for s, e in near)
        flag = "CROSS" if cross else "TIGHT" if tight else "OK"
        print(f"{clip} {a:.2f}-{b:.2f} {flag:5s} " + " ".join(f"{s:.2f}-{e:.2f}" for s, e in near))


def add(key, src, clips, text, replace, fallback_of=None):
    clips = json.loads(clips)

    def change(voices):
        borrowed = load_voices()
        if key in borrowed and key not in voices:
            raise SystemExit(f"{key} is borrowed from another job's cast: pick another key")
        if key in voices and not replace:
            raise SystemExit(
                f"{key} exists already (from {voices[key].get('from')}): pick another key, "
                f"or --replace a voice you made yourself"
            )
        spec = {"from": src, "clips": clips, "ref_text": text}
        if fallback_of:
            if fallback_of not in borrowed:
                raise SystemExit(f"--fallback-of {fallback_of}: no such voice in the cast")
            if fallback_of == key:
                raise SystemExit("--fallback-of names the voice itself")
            # The character's own key, also when given another of its references.
            spec.update(register_of=borrowed[fallback_of].get("register_of", fallback_of), register="conversation")
        voices[key] = spec

    update_voices(change)
    used = sum(line.get("voice") == key for _, p in script_files() for line in load_json(p)["lines"])
    total = sum(b - a for _, a, b in voice_clips(load_voices()[key]))
    print(
        f"{key}: {total:.1f} s of clips -> {voice_wav(key, rebuild=True)}"
        + (f"; {used} script lines use it and will render again" if used else "")
    )


def check(keys):
    whisper_setup()
    from faster_whisper.audio import decode_audio

    from dubbing.audio.whisper_safe import WhisperModel, hold_gpu_for_whisper

    hold_gpu_for_whisper()

    model = WhisperModel("Systran/faster-whisper-large-v3", device="auto", compute_type="default")
    for k in keys:
        # A director can replace a reference while this check queues or transcribes another voice.
        # Keep each decoded waveform with the clip list that was current when it was read.
        while True:
            spec = load_voices()[k]
            audio = decode_audio(str(voice_wav(k)), sampling_rate=SR)
            if load_voices()[k] == spec:
                break
        print(f"=== {k}  {len(audio) / SR:.1f} s  ref_text: {spec['ref_text']}")
        t = 0.0
        for clip, a, b in voice_clips(spec):
            piece = audio[int(t * SR) : int((t + b - a) * SR)]
            segs, _ = model.transcribe(
                piece, language=langs(clip)[0], beam_size=5, vad_filter=False, condition_on_previous_text=False
            )
            print(f"   {clip} {a:.2f}-{b:.2f} ({b - a:.1f} s): {''.join(s.text for s in segs).strip()}")
            t += b - a + 0.3


def sim(keys):
    from faster_whisper.audio import decode_audio

    from dubbing.casting import embeddings

    embed = embeddings.embedder()
    if embed is None:
        raise SystemExit("no WeSpeaker model in the cache (see audio.py draft)")
    vecs = {k: embed(decode_audio(str(voice_wav(k)), sampling_rate=SR)) for k in keys}
    width = max(len(k) for k in keys)
    print(" " * width + "".join(f" {k:>{max(6, len(k))}s}" for k in keys))
    for a in keys:
        print(f"{a:{width}s}" + "".join(f" {float(vecs[a] @ vecs[b]):>{max(6, len(b))}.2f}" for b in keys))


def score(clip, ranges):
    from faster_whisper.audio import decode_audio

    from dubbing.casting import embeddings

    embed = embeddings.embedder()
    if embed is None:
        raise SystemExit("no WeSpeaker model in the cache (see audio.py draft)")
    cents = embeddings.cast_centroids(embed, embeddings.show_cast(clip) or None, exclude=clip)
    seg = load_json(part_dir(clip) / "segments.json")
    audio = decode_audio(str(JOBS / seg["job_id"] / "vocals.wav"), sampling_rate=SR)
    for rng in ranges:
        a, b = (float(x) for x in rng.split("-"))
        v = embed(audio[int(a * SR) : int(b * SR)])
        ranked = sorted(((float(v @ c), k) for k, c in cents.items()), reverse=True)[:3]
        print(
            f"{clip} {a:.2f}-{b:.2f}  "
            + "  ".join(f"{k} {s:.2f}" for s, k in ranked)
            + ("  (under 0.6 s: unreliable)" if b - a < 0.6 else "")
        )


def main():
    args = sys.argv[1:]
    if args in (["-h"], ["--help"]):
        print(__doc__)
        return
    cmd = args[0] if args else ""
    fallback_of = None
    if "--fallback-of" in args:
        at = args.index("--fallback-of")
        if cmd != "add" or at + 1 >= len(args):
            raise SystemExit(__doc__)
        fallback_of = args[at + 1]
        del args[at : at + 2]
    words = [a for a in args[1:] if not a.startswith("--")]
    adopt_job(words if cmd in ("check", "sim") else words[1:2] if cmd == "add" else words[:1])
    if cmd in ("check", "sim") and not set(words) <= set(load_voices()):
        raise SystemExit("no job's cast has all these keys (set DUB_JOB to the job's slug)")
    if cmd == "spans" and len(args) >= 3:
        spans(args[1], args[2:])
    elif cmd == "add" and len([a for a in args if a != "--replace"]) == 5:
        add(*[a for a in args[1:] if a != "--replace"], "--replace" in args, fallback_of)
    elif cmd == "check" and len(args) >= 2:
        check(args[1:])
    elif cmd == "sim" and len(args) >= 3:
        sim(args[1:])
    elif cmd == "score" and len(args) >= 3:
        score(args[1], args[2:])
    else:
        raise SystemExit(__doc__)
