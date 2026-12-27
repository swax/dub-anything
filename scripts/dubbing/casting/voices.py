"""Build and check the cast's voices (the job's voices.json, core.voices_file).

Usage:
  scripts/cast.py voices spans <clip> <a-b> [<a-b> ...]     where the VAD hears speech around candidate clips (CPU)
  scripts/cast.py voices add <key> <from-clip> '<clips>' '<ref_text>' [--replace] [--fallback-of <voice>]
  scripts/cast.py voices build <file> [--replace]           add every voice a text file lists, their clips checked
  scripts/cast.py voices fallbacks <key> [<key> ...]        a voice's lines that would make its fallback, as rows for build (CPU)
  scripts/cast.py voices drop <key> [<key> ...]             take voices no script uses out of the cast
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

build: a whole cast at once, a voice a line (# starts a remark):
  <key> | <clip> <a-b> [<a-b> ...][; <clip> <a-b> ...] | <ref_text> [| fallback-of=<voice>; sure]
Every clip gets the check of `spans` first. A voice with a clip that cuts into speech
is not built: move the clip's edge, or add `sure` when the span is the VAD's mistake.
A voice already in the cast as its row has it is left alone, a different one is only
replaced with --replace, so the file can grow with the show and be built again.

fallbacks: the directed lines of a voice that last as long as a fallback should, those
nearest the pace and pitch of all its lines first. A line with a `listen` note (its
speaker may be a guess) or an `effect` (a telephone, a wall) is left out, and so is one
whose window cuts into speech. Read the words before choosing: a complete, ordinary
sentence. For a character the job borrows, the rows name a key that is still free, and
`dub.py write` uses the job's own fallback before the borrowed one. $DUB_JOB names the
job of a voice that isn't built yet.

drop: candidates an audition ruled out. A voice that a script or another voice still
refers to stays, and is named.

Each command works on the cast of the job its clip belongs to; fallbacks, check, sim and
drop, given only keys, find the job whose cast has them ($DUB_JOB names it when several do).

check: every phrase of a reference must be complete and its ref_text must say exactly
what is said (see "Voice-reference leakage" in docs/directing/gotchas.md).

sim: two references of the same person score well above unrelated voices (in one
film, 0.5 against 0.1-0.3), e.g. when two directors built the same character.

score: the speaker scores audio.py draft gives a line, for any stretch of a clip's vocals
(half of a line, a window you're about to draw), against the show's own voices and the
lines already cast to them in its other parts, best three first.
"""

import json
import math
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dubbing.casting.voicecast import is_borrowed, load_voices, update_voices, voice_clips, voice_path, voice_wav
from dubbing.core import JOBS, adopt_job, langs, load_json, part_dir, said, script_files, whisper_setup

SR = 16000
FALLBACK = (2.7, 5.3)  # seconds: a complete utterance, long enough to clone and to set a pace


def speech(clip):
    """Where the VAD hears speech in a clip's separated vocals: (start, end) pairs in seconds."""
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    seg = load_json(part_dir(clip) / "segments.json")
    audio = decode_audio(str(JOBS / seg["job_id"] / "vocals.wav"), sampling_rate=SR)
    options = VadOptions(min_silence_duration_ms=120, speech_pad_ms=30)
    return [(s["start"] / SR, s["end"] / SR) for s in get_speech_timestamps(audio, options)]


def edges(found, a, b):
    """How a clip's edges sit in the speech spans found, and the spans around it."""
    near = [(s, e) for s, e in found if e > a - 1.5 and s < b + 1.5]
    edge = 0.02  # VAD times are rounded; a span starting at the clip's start is fine
    cross = any(s < t - edge and e > t + edge for s, e in near for t in (a, b))
    tight = any(a - 0.15 < e <= a - edge or b + edge <= s < b + 0.15 for s, e in near)
    return "CROSS" if cross else "TIGHT" if tight else "OK", near


def spans(clip, ranges):
    found = speech(clip)
    for rng in ranges:
        a, b = (float(x) for x in rng.split("-"))
        flag, near = edges(found, a, b)
        print(f"{clip} {a:.2f}-{b:.2f} {flag:5s} " + " ".join(f"{s:.2f}-{e:.2f}" for s, e in near))


def listed(text):
    """The voices a cast file lists, as (key, clips, ref_text, voice it is a fallback of, sure)."""
    voices, wrong = [], []
    for n, row in enumerate(text.splitlines(), 1):
        if not row.strip() or row.lstrip().startswith("#"):
            continue
        key, where, said, *extra = [c.strip() for c in row.split("|")] + [""] * 2
        try:
            clips = []
            for group in where.split(";"):
                clip, *ranges = group.split()
                clips += [[clip, *map(float, r.split("-"))] for r in ranges]
            options = [o.strip() for o in " ".join(extra).split(";") if o.strip()]
            fallback_of = next((o.partition("=")[2].strip() for o in options if o.startswith("fallback-of=")), None)
            known = all(o == "sure" or o.startswith("fallback-of=") for o in options)
            if not (key and said and clips and known) or any(len(c) != 3 or c[1] >= c[2] for c in clips):
                raise ValueError
        except ValueError:
            wrong.append(f"row {n}: want <key> | <clip> <a-b> ... | <ref_text> [| fallback-of=<voice>; sure]")
            continue
        voices.append((key, clips, said, fallback_of, "sure" in options))
    if wrong:
        raise SystemExit("\n".join(wrong))
    return voices


def build(voices, replace):
    """Add the voices a file lists; False if one was left out."""
    with ThreadPoolExecutor(4) as pool:
        clips = sorted({c[0] for _, where, *_ in voices for c in where})
        found = dict(zip(clips, pool.map(speech, clips)))
    done = True
    for key, where, ref_text, fallback_of, sure in voices:
        cut = []
        for clip, a, b in where:
            flag, near = edges(found[clip], a, b)
            if flag == "CROSS" and not sure:
                cut.append(
                    f"  {clip} {a:.2f}-{b:.2f} cuts into speech: " + " ".join(f"{s:.2f}-{e:.2f}" for s, e in near)
                )
        if cut:
            print(f"{key}: not built\n" + "\n".join(cut))
            done = False
            continue
        src = where[0][0]
        spec = [[a, b] if clip == src else [clip, a, b] for clip, a, b in where]
        try:
            add(key, src, json.dumps(spec), ref_text, replace, fallback_of, keep=True)
        except SystemExit as error:
            print(f"{key}: not built\n  {error}")
            done = False
    return done


def add(key, src, clips, text, replace, fallback_of=None, keep=False):
    """Write a voice into the cast. `keep` leaves one that is there just so alone."""
    clips = json.loads(clips)

    def change(voices):
        borrowed = load_voices()
        if key in borrowed and key not in voices:
            raise SystemExit(f"{key} is borrowed from another job's cast: pick another key")
        spec = {"from": src, "clips": clips, "ref_text": text}
        if fallback_of:
            if fallback_of not in borrowed:
                raise SystemExit(f"--fallback-of {fallback_of}: no such voice in the cast")
            if fallback_of == key:
                raise SystemExit("--fallback-of names the voice itself")
            # The character's own key, also when given another of its references.
            spec.update(register_of=borrowed[fallback_of].get("register_of", fallback_of), register="conversation")
        if keep and voices.get(key) == spec:
            return False
        if key in voices and not replace:
            raise SystemExit(
                f"{key} exists already (from {voices[key].get('from')}): pick another key, "
                f"or --replace a voice you made yourself"
            )
        voices[key] = spec
        return True

    if not update_voices(change):
        return
    used = sum(line.get("voice") == key for _, p in script_files() for line in load_json(p)["lines"])
    total = sum(b - a for _, a, b in voice_clips(load_voices()[key]))
    print(
        f"{key}: {total:.1f} s of clips -> {voice_wav(key, rebuild=True)}"
        + (f"; {used} script lines use it and will render again" if used else "")
    )


def own_lines(key):
    """The lines cast to a voice in the job's scripts, each (clip, line, pace in units/s, pitch in Hz or None)."""
    from dubbing.qa import take_pitch
    from dubbing.rendering import lengths

    weight = lengths._omnivoice()[0].calculate_total_weight
    found = []
    for clip, path in script_files():
        lines, src = load_json(path)["lines"], langs(clip)[0]
        if not any(line["voice"] == key for line in lines):
            continue
        pitches = take_pitch.measure(clip, lines) or [None] * len(lines)
        for line, hz in zip(lines, pitches):
            if line["voice"] == key and said(line, src) and line["end"] - line["start"] >= 1.5:
                pace = weight(said(line, src)) / (line["end"] - line["start"])
                found.append((clip, line, pace, hz))
    return found


def fallbacks(key, show=4):
    """Print a voice's lines most like all its others, as rows for a cast file; False if there are none."""
    lines = own_lines(key)
    heard = [hz for *_, hz in lines if hz]
    if not lines or not heard:
        print(f"{key}: no lines to compare yet")
        return False
    pace, pitch = statistics.median(row[2] for row in lines), statistics.median(heard)
    print(f"# {key}: {len(lines)} lines, usually {pace:.1f} units/s at {pitch:.0f} Hz")
    near = []
    for clip, line, rate, hz in lines:
        if hz and FALLBACK[0] <= line["end"] - line["start"] <= FALLBACK[1] and not {"listen", "effect"} & set(line):
            off = 12 * math.log2(hz / pitch)
            # A tone too high or low is about as audible as a sixth too fast or slow.
            near.append((6 * abs(math.log2(rate / pace)) + abs(off) / 2, clip, line, rate / pace - 1, off))
    near = sorted(near, key=lambda row: row[0])[: 3 * show]
    with ThreadPoolExecutor(4) as pool:
        clips = sorted({row[1] for row in near})
        found = dict(zip(clips, pool.map(speech, clips)))
    whole = [row for row in near if edges(found[row[1]], row[2]["start"], row[2]["end"])[0] != "CROSS"][:show]
    name = next(n for n in (f"{key}_fb{x or ''}" for x in (0, *range(2, 99))) if not is_borrowed(n))
    for _, clip, line, faster, off in whole:
        a, b = line["start"], line["end"]
        print(f"# {b - a:.1f} s, pace {faster:+.0%}, pitch {off:+.1f} semitones")
        print(f"{name} | {clip} {a:.2f}-{b:.2f} | {said(line, langs(clip)[0])} | fallback-of={key}")
    if not whole:
        print(
            f"# none of {FALLBACK[0]}-{FALLBACK[1]} s starts and ends in a pause; look for a phrase inside a longer line"
        )
    return bool(whole)


def users(key, voices):
    """What still refers to a voice: parts whose scripts speak or fall back to it, and voices it is the character of."""
    found = [other for other, spec in voices.items() if other != key and spec.get("register_of") == key]
    for name, path in script_files():
        script = load_json(path)
        said = {line.get(field) for line in script["lines"] for field in ("voice", "fallback_voice")}
        if key in said | set((script.get("render") or {}).get("fallback_voices", {}).values()):
            found.append(name)
    return found


def drop(keys):
    """Take voices out of the cast; False if one is still used."""

    def change(voices):
        gone = [key for key in keys if key in voices and not used[key]]
        for key in gone:
            del voices[key]
        return gone

    cast = load_voices()
    used = {key: users(key, cast) for key in keys}
    built = {key: voice_path(key) for key in keys}
    gone = update_voices(change)
    for key in keys:
        if key in gone:
            built[key].unlink(missing_ok=True)
            print(f"{key}: dropped")
        else:
            print(f"{key}: kept, " + (f"used by {', '.join(used[key])}" if used[key] else "borrowed from another job"))
    return len(gone) == len(keys)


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
    if {"-h", "--help"} & set(args):  # before a command waits for the GPU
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
    if cmd != "build":  # its clips are in the file
        only_keys = cmd in ("fallbacks", "check", "sim", "drop")
        adopt_job(words if only_keys else words[1:2] if cmd == "add" else words[:1])
    if cmd in ("check", "sim", "drop") and not set(words) <= set(load_voices()):
        raise SystemExit("no job's cast has all these keys (set DUB_JOB to the job's slug)")
    if cmd == "build":
        voices = listed(Path(words[0]).read_text(encoding="utf-8")) if len(words) == 1 else []
        if not voices:
            raise SystemExit(__doc__)
        adopt_job([voices[0][1][0][0]])
        raise SystemExit(0 if build(voices, "--replace" in args) else 1)
    if cmd == "spans" and len(args) >= 3:
        spans(args[1], args[2:])
    elif cmd == "add" and len([a for a in args if a != "--replace"]) == 5:
        add(*[a for a in args[1:] if a != "--replace"], "--replace" in args, fallback_of)
    elif cmd == "check" and len(args) >= 2:
        check(args[1:])
    elif cmd == "sim" and len(args) >= 3:
        sim(args[1:])
    elif cmd == "fallbacks" and words:
        raise SystemExit(0 if all([fallbacks(key) for key in words]) else 1)
    elif cmd == "drop" and words:
        raise SystemExit(0 if drop(words) else 1)
    elif cmd == "score" and len(args) >= 3:
        score(args[1], args[2:])
    else:
        raise SystemExit(__doc__)
