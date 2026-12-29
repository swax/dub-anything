"""What a take is cloned from: a line's own original as its reference (line_refs),
the check that a window is clean enough to be one (unclean_windows), the voice a
line falls back to when it isn't (fallback_voice), and what a rendered take
remembers of all that (reference_settings, reference_signature).
"""

import contextlib
import hashlib
import pathlib
import re
import unicodedata
from collections import Counter

from dubbing import core
from dubbing.casting import voicecast
from dubbing.languages import LANGUAGES

LINE_REF_MAX = 19.5  # s; OmniVoice refuses a reference over 20 s that has a transcript


PROCESSED_SOURCE_EFFECTS = {"echo", "pa", "telephone"}  # use a clean voice before applying the source's effect


# How far Whisper's hearing of a window may be from the line's `ja` (character error
# rate). Where the language has a reading (source_reading), kanji written as kana
# doesn't count against it; elsewhere only gross mismatches fail.
LINE_REF_CER = 0.5


KANA = {c: c - 0x60 for c in range(0x30A1, 0x30F7)}  # katakana -> hiragana, for str.translate


def fallback_voice(line, mode, voices=None):
    """Resolve an optional fallback within the assigned speaker's voice family.

    This changes only the reference used when a clean per-line reference is
    unavailable; it never changes casting or the per-line source checks.
    """
    mapping = mode.get("fallback_voices", {})
    if not isinstance(mapping, dict):
        raise ValueError("render.fallback_voices must be an object")
    original = line["voice"]
    selected = line.get("fallback_voice", mapping.get(original, original))
    if not isinstance(selected, str) or not selected.strip():
        raise ValueError("fallback_voice must name a voice in voices.json")
    if selected == original:
        return selected
    voices = voicecast.load_voices() if voices is None else voices
    if selected not in voices or original not in voices:
        raise ValueError("fallback_voice and the line's voice must be in voices.json")
    if voicecast.character(selected, voices) != voicecast.character(original, voices):
        raise ValueError("fallback_voice must belong to the assigned speaker's family")
    return selected


def reference_name(path):
    """What a take's settings call the per-line reference it was made from: its window,
    cut and audio, without the line's id, which changes with the English."""
    return pathlib.Path(path).stem.split("_", 1)[1]


def off_pitch_file(work):
    """Where qa.py lines notes the per-line references whose takes came out in somebody
    else's pitch twice, by reference_name: line_refs doesn't use them again."""
    return core.bulk_of(work) / "refs" / "off-pitch.json"


def reference_settings(line, mode, own=None):
    """Cache identity of the actual audio reference, including fallback changes."""
    if own:
        return {"line_ref": reference_name(own[0])}
    selected = fallback_voice(line, mode)
    return (
        {"fallback_voice": selected, "fallback_sig": voicecast.voice_sig(selected)} if selected != line["voice"] else {}
    )


def reference_signature(settings):
    """Only the conditioning fields that make a measured take incompatible."""
    return {k: settings[k] for k in ("line_ref", "fallback_voice", "fallback_sig") if k in settings}


def bare(text):
    """Words as a window's check compares them with what Whisper hears: whatever the
    case, without spaces and punctuation, katakana as hiragana (Whisper writes a name
    or a word in either, "タロウ", "ナニ") and Latin letters without their accents
    (it writes "esta" or "está")."""
    text = re.sub(r"[\s、。，；：,.!?！？¿¡…・「」『』【】«»“”()（）ー〜~\-—'\"‘’:;]", "", text.lower())
    text = re.sub(r"[\u0300-\u036f]", "", unicodedata.normalize("NFD", text))
    return unicodedata.normalize("NFC", text).translate(KANA)


def cer(a, b):
    """Character error rate of a hearing `b` against the words `a`."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / max(1, len(a))


# Speech running on past a window's end still leaves a clean reference when the
# voice dips to near silence (this far below the line's speech level) within
# DIP_REACH of the end: a turn change, or the actor's tail, too quick for the
# VAD's 50 ms pauses. The line's reference is then cut at the dip.
DIP_DB = 20.0


DIP_REACH = 0.15  # s either side of the window's end


def end_dip(db, start, end):
    """The time of the deepest dip in the voice within DIP_REACH of a window's end
    (5 ms frames of edges.frames_db, smoothed over 20 ms), if it is at least DIP_DB
    below the line's speech level; else None."""
    import numpy as np

    from dubbing.audio import edges

    frame = edges.HOP / edges.SR
    level = edges.line_level(db, start, end)
    lo = max(int((end - DIP_REACH) / frame), int((start + 0.3) / frame))
    hi = min(int((end + DIP_REACH) / frame), len(db))
    if hi - lo < 4:
        return None
    smooth = np.convolve(db[lo:hi], np.ones(4) / 4, mode="same")
    k = int(np.argmin(smooth))
    return round((lo + k) * frame, 3) if smooth[k] - level <= -DIP_DB else None


SURE = "sure"  # a line's "line_ref": the director knows who speaks, whatever the embeddings say


def source_check_keys(work, lines, dips=False, cast_lines=False):
    """Source-check cache keys shared by eligibility and diagnostic reports."""
    src = core.langs(core.part_name(work))[0]
    policy = getattr(LANGUAGES[src], "SOURCE_CHECK_VERSION", "")
    rivals = hashlib.sha1(
        "|".join(f"{v}:{voicecast.voice_sig(v)}" for v in sorted({line["voice"] for line in lines})).encode()
    ).hexdigest()[:8]
    return [
        f"{line['start']:.2f}-{line['end']:.2f}_"
        + hashlib.sha1(
            f"{line['voice']}|{voicecast.voice_sig(line['voice'])}|{core.said(line, src)}".encode()
        ).hexdigest()[:12]
        + f"_{rivals}"
        + ("_dips" if dips else "")
        + ("_cast" if cast_lines else "")
        + ("_sure" if line.get("line_ref") == SURE else "")
        + (f"_{policy}" if policy else "")
        for line in lines
    ]


_kept = None  # what models() loaded, inside keep_models()


@contextlib.contextmanager
def keep_models():
    """Load what unclean_windows listens with once for all the parts checked inside: on a
    feature that is most of a check's time, with the GPU held. Not for a render, whose
    speech model needs the memory."""
    global _kept
    _kept = {}
    try:
        yield
    finally:
        _kept = None


def models():
    """Whisper, the speaker embedder and the voices it has embedded so far."""
    from dubbing.audio import whisper_safe
    from dubbing.casting import embeddings
    from dubbing.runtime.gpulock import hold_gpu

    kept = {} if _kept is None else _kept
    if not kept:
        if whisper_safe.whisper_on_gpu():  # else Whisper and the embeddings both run on the CPU
            hold_gpu("window check")
        embed = embeddings.embedder()
        if embed is None:
            raise SystemExit("no WeSpeaker model in the cache (see audio.py draft)")
        whisper = whisper_safe.WhisperModel("Systran/faster-whisper-large-v3", device="auto", compute_type="default")
        kept.update(whisper=whisper, embed=embed, voices={})
    return kept["whisper"], kept["embed"], kept["voices"]


def second_hearings(second, line):
    """What each second recognizer heard where the line's window is: its texts for the
    draft lines (audio.py second's, from the part's second.json) at least half inside."""
    a, b = line["start"], line["end"]
    inside = [
        x["heard"]
        for x in second
        if min(b, x["end"]) - max(a, x["start"]) >= (x["end"] - x["start"]) / 2 and x["end"] > x["start"]
    ]
    return [" ".join(heard[name][0] for heard in inside if name in heard) for name in (inside[0] if inside else ())]


def window_judge(work, job_id, lines, second, dips, cast_lines):
    """Load a part's sound, its cast's voices and the models. Returns judge(line), which gives
    what refs/clean.json keeps of the line's window (unclean_windows) and what was heard in it,
    None where its end had settled the matter."""
    from dubbing.audio import draft, edges
    from dubbing.casting import embeddings
    from dubbing.casting.reference_review import speech_margins

    src = core.langs(core.part_name(work))[0]
    normalize = getattr(LANGUAGES[src], "normalize_source", lambda text: (text, []))
    # Spelling is not speech: a language that can read its text aloud (Japanese, as kana)
    # compares readings too, so 南条さん heard as なんじょうさん still matches.
    reading = getattr(LANGUAGES[src], "source_reading", None)
    sr = draft.SR
    vocals = core.JOBS / job_id / "vocals.wav"
    source = {"job": job_id, "size": vocals.stat().st_size, "mtime_ns": vocals.stat().st_mtime_ns}
    audio = draft.decode_audio(str(vocals), sampling_rate=sr)
    db = edges.frames_db(audio)
    # 50 ms: a turn change in fast dialogue often leaves no longer pause, and a
    # longer minimum would merge the two speakers into one span.
    opts = draft.VadOptions(threshold=0.5, min_silence_duration_ms=50, speech_pad_ms=0)
    spans = [(s["start"] / sr, s["end"] / sr) for s in draft.get_speech_timestamps(audio, opts)]
    whisper, embed, embedded = models()
    voices = voicecast.load_voices()
    who = {v: voicecast.character(v, voices) for v in {line["voice"] for line in lines}}
    cast = {}
    for v in who:
        sig = (v, voicecast.voice_sig(v, voices))
        if sig not in embedded:
            embedded[sig] = embed(draft.decode_audio(str(voicecast.voice_path(v)), sampling_rate=sr))
        cast[v] = embedded[sig]
    # Exclude this part's own lines: a line mustn't vouch for itself.
    cents = embeddings.cast_centroids(embed, set(who.values()), exclude=core.part_name(work)) if cast_lines else {}

    def apart(line, heard):
        """How far a hearing is from the line's words, by spelling or by reading, and both sides' numbers."""
        (expected, wanted), (observed, numbers) = normalize(core.said(line, src)), normalize(heard)
        err = cer(bare(expected), bare(observed))
        if err > LINE_REF_CER and reading:
            err = min(err, cer(bare(reading(expected)), bare(reading(observed))))
        return err, wanted, numbers

    def heard_right(line, heard):
        err, wanted, numbers = apart(line, heard)
        return err <= LINE_REF_CER and wanted == numbers

    def doubt(line, x, heard):
        """Why a window whose end is clean can't be its line's reference, or None."""
        err, wanted, numbers = apart(line, heard)
        if wanted != numbers:
            return f"number differs: {wanted} -> {numbers}"
        if err > LINE_REF_CER and not any(heard_right(line, h) for h in second_hearings(second or [], line)):
            why = f"heard as '{heard}' ({err:.0%} off)"
            return {"why": why} if second is None else why
        if line["end"] - line["start"] >= 0.6 and line.get("line_ref") != SURE:
            e, mine = embed(x), who[line["voice"]]
            nearest = lambda vectors: max(vectors, key=lambda v: float(e @ vectors[v]))  # noqa: E731
            if who[nearest(cast)] != mine and not (cents and nearest(cents) == mine):
                return f"voice nearer {nearest(cast)}"
        return None

    def judge(line):
        start, end, cut = line["start"], line["end"], None
        if any(a < end - 0.05 and b > end + 0.05 for a, b in spans):
            cut = end_dip(db, start, end) if dips else None
            if cut is None:
                return "speech runs on past the window's end", None
        x = audio[int(start * sr) : int((cut or end) * sr)]
        found = draft.transcribe(whisper, x, language=src)
        heard = "".join(p["said"] for p in found)
        review = {"start": start, "end": cut or end, "voice": line["voice"], "heard": heard, "source": source}
        verdict = doubt(line, x, heard) or ({"cut": cut} if cut else None)
        return verdict, {**review, **speech_margins(found, len(x) / sr)}

    return judge


def unclean_windows(work, job_id, lines, dips=False, cast_lines=False):
    """Whether each line's window can be its own reference, as (why, cut) per line.
    `why` says why it can't, or is None if it can: speech running on past the
    window's end (the reference would end mid-sound, which OmniVoice finishes at
    the start of the take), Whisper hearing something else than the line's
    original words (crosstalk, another voice) where no second recognizer heard them
    either (second_hearings: Whisper alone mishears many short windows), or a voice nearer
    another of the clip's characters. With `dips`, speech running on doesn't count where the voice dips
    to near silence right at the end (end_dip); `cut` is then where the line's
    reference ends, instead of the window's end. With `cast_lines`, a voice is
    only nearer another character when the characters' cast centroids (their clips
    plus lines cast to them in the show's other parts, embeddings.cast_centroids) say so
    too: a reference alone can miss much of a character's range. A line with
    "line_ref": "sure" skips that comparison: the director has settled the speaker from
    the picture, pitch or story, and a shout or a breathless line only sounds nearer a bit
    part's short, noisy clip. Its other checks stay. Cached in
    refs/clean.json by what the check reads (window, voice and its clips, original
    words, the language's source-check policy, and the clips of every voice it's
    compared with), not by the take: rewording the
    dub's text keeps it, and rebuilding another of the clip's voices checks its lines
    again. Lines cast in other parts aren't in the key, so a decision stays put
    while the show's other parts are directed. "Heard as" said before the second
    recognizers have heard the part is kept as {"why": ...} and judged again once they have.
    Whisper listens in the part's source language, and the line's original words are its
    field named for it."""
    cache_path = core.bulk_of(work) / "refs" / "clean.json"
    cache = core.load_json(cache_path, {})
    second = core.load_json(work / "second.json", {}).get("lines")
    if second is not None:
        cache = {k: v for k, v in cache.items() if not (isinstance(v, dict) and "why" in v)}
    keys = source_check_keys(work, lines, dips, cast_lines)
    if any(k not in cache for k in keys):
        judge = window_judge(work, job_id, lines, second, dips, cast_lines)
        review_path = core.bulk_of(work) / "refs" / "source-review.json"
        reviews = core.load_json(review_path, {})
        for line, key in zip(lines, keys):
            if key not in cache:
                cache[key], review = judge(line)
                if review:
                    reviews[key] = review
        core.save_json(cache_path, cache)
        core.save_json(review_path, reviews)
    kept = [cache[k] for k in keys]
    return [(v.get("why"), v.get("cut")) if isinstance(v, dict) else (v, None) for v in kept]


def line_refs(
    work, job_id, lines, ids, verbose=True, dips=False, cast_lines=False, prefix=True, notes=None, default_effect=None
):
    """Per-line references: the voice's own clips (voice_path: voices/<key>.wav), a 0.3 s
    pause, then this line's original from the job's separated vocals, with the
    line's original words (`ja`, or the field of the part's source language) after
    the voice's transcript. OmniVoice copies its reference's
    delivery, so the take follows the actor on this line while the clips hold the
    voice steady. Lines with a hall or handset effect or "line_ref": false keep the voice's
    reference, as do lines whose window isn't clean (unclean_windows; with `dips`,
    a window whose speech runs on into a near-silent dip is clean, and its
    original is cut at the dip), lines too long to fit OmniVoice's limit with
    the clips and, unless their "line_ref" is "sure", those whose takes came out in the
    wrong pitch twice (off_pitch_file). Returns {id: (path, transcript)}; the path records the window,
    cut and voice-audio fingerprint, which dub.py saves with the take. Rebuilding
    a voice must not reuse a cached reference containing its old audio.
    With prefix=False (or a line's ref_prefix=False), use only that line's
    original audio/transcript. Source cleanliness checks still apply.
    With `notes` (a dict), what verbose would print goes into it instead, as
    {line index: [note, ...]}, for a caller that reports by line (qa.py check)."""
    import numpy as np
    import soundfile as sf

    voices = voicecast.load_voices()
    for line in lines:
        if line.get("line_ref", True) not in (True, False, SURE):
            raise ValueError(f'line_ref at {line["start"]} must be true, false or "{SURE}"')
    src = core.langs(core.part_name(work))[0]
    vocals, sr = sf.read(core.JOBS / job_id / "vocals.wav", dtype="float32")
    refs_dir = core.bulk_of(work) / "refs"
    refs_dir.mkdir(parents=True, exist_ok=True)
    refs = {}
    repeated = {key for key, count in Counter(ids).items() if count > 1}
    checks = unclean_windows(work, job_id, lines, dips, cast_lines)
    reviews = core.load_json(refs_dir / "source-review.json", {})
    off_pitch = core.load_json(off_pitch_file(work), {})
    keys = source_check_keys(work, lines, dips, cast_lines) if reviews else [None] * len(lines)
    source_stat = (core.JOBS / job_id / "vocals.wav").stat()
    source = {"job": job_id, "size": source_stat.st_size, "mtime_ns": source_stat.st_mtime_ns}

    def note(k, kind, detail):
        if notes is not None:
            notes.setdefault(k, []).append(f"{kind}: {detail}")
        elif verbose:
            print(f"  {kind} at {lines[k]['start']}: {detail}")

    for k, (line, i, key, (why, cut)) in enumerate(zip(lines, ids, keys, checks)):
        if not line.get("line_ref", True) or line.get("effect", default_effect) in PROCESSED_SOURCE_EFFECTS:
            continue
        if why:
            note(k, "line ref skipped", why)
            continue
        review = reviews.get(key, {})
        own = vocals[int(line["start"] * sr) : int((cut or line["end"]) * sr)]
        if (verbose or notes is not None) and review.get("source") == source and review.get("review_tail"):
            from dubbing.casting.reference_review import audible_tail

            tail = audible_tail(own, sr, review)
        else:
            tail = {"review_tail": False}
        if tail["review_tail"]:
            note(
                k,
                "reference review",
                f"{review['trailing_seconds']:.2f} s after the last recognized word; "
                f"{tail['tail_active_seconds']:.2f} s has audible energy; "
                "check for laughter, crosstalk, noise or missed speech (reference unchanged)",
            )
        with_prefix = line.get("ref_prefix", prefix)
        if not isinstance(with_prefix, bool):
            raise ValueError("ref_prefix must be true or false")
        transcript = core.said(line, src)
        if with_prefix:
            base_path = voicecast.voice_path(line["voice"])
            base, base_sr = sf.read(base_path, dtype="float32")
            if base_sr != sr or base.shape[1:] != own.shape[1:]:
                note(k, "line ref skipped", f"{base_path.name} isn't in the vocals' format")
                continue
            duration = (len(base) + len(own)) / sr + 0.3
            reference_sig = "v" + hashlib.sha1(base.tobytes()).hexdigest()[:12]
            gap = np.zeros((int(0.3 * sr),) + own.shape[1:], dtype="float32")
            audio = np.concatenate([base, gap, own])
            transcript = f"{voices[line['voice']]['ref_text']} {transcript}"
        else:
            duration = len(own) / sr
            reference_sig = "own" + hashlib.sha1(own.tobytes() + transcript.encode()).hexdigest()[:12]
            audio = own
        if duration > LINE_REF_MAX:
            note(k, "line ref skipped", f"over {LINE_REF_MAX:.0f} s")
            continue
        if i in repeated:
            raise ValueError(
                f"Repeated line {i} would share a per-line source reference; add distinct take values to its occurrences"
            )
        path = refs_dir / f"{i}_{line['start']:.2f}-{line['end']:.2f}{f'_{cut:.2f}' if cut else ''}_{reference_sig}.wav"
        if reference_name(path) in off_pitch and line.get("line_ref") != SURE:
            note(k, "line ref skipped", "two takes from it came out in the wrong pitch")
            continue
        if not path.exists():
            sf.write(path, audio, sr)
        refs[i] = (str(path), transcript)
    return refs
