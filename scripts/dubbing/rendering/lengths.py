"""How long a take is, how long one will be, and whether it fits: a take's speech
as VoiceStudio times it (speech_length), where the actor speaks in a window
(actor_spans), the length OmniVoice or IndexTTS will give a line before it is
rendered (take_length, indextts_length), and each line against its room (fit_rows).
"""

import functools
import math
import pathlib
import re

from dubbing import core
from dubbing.casting import references, voicecast
from dubbing.languages import LANGUAGES, PAIRS

FILL_TOL = 0.25  # s; a take ending this close to the actor's last sound is left alone


FILL_SPEED = (0.8, 1.25)  # OmniVoice speeds allowed when re-timing a take (judge by ear)


SOURCE_VAD = {"threshold": 0.5, "min_silence_duration_ms": 120, "speech_pad_ms": 30}
TAKE_VAD = {**SOURCE_VAD, "speech_pad_ms": 0}


def speech_spans(wav, options):
    """CPU Silero speech spans in seconds. QA binds cached detections to these options."""
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    audio = decode_audio(str(wav), sampling_rate=16000)
    return [[s["start"] / 16000, s["end"] / 16000] for s in get_speech_timestamps(audio, VadOptions(**options))]


def spans_in(spans, lines):
    """Seconds from each window's start to the first and last sound of `spans` in it, or None."""
    out = []
    for line in lines:
        inside = [
            (max(a, line["start"]), min(b, line["end"])) for a, b in spans if b > line["start"] and a < line["end"]
        ]
        out.append(
            (min(a for a, _ in inside) - line["start"], max(b for _, b in inside) - line["start"]) if inside else None
        )
    return out


def actor_spans(job_id, lines):
    """Seconds from each window's start to the actor's first and last sound in it
    (Silero VAD on the separated vocals, as audio.py draft uses), or None where it hears
    nothing. A director's checked actor_end overrides the detected endpoint."""
    out = spans_in(speech_spans(core.JOBS / job_id / "vocals.wav", SOURCE_VAD), lines)
    for i, (line, span) in enumerate(zip(lines, out)):
        if "actor_end" in line:
            end = line["actor_end"]
            if isinstance(end, bool) or not isinstance(end, (int, float)) or not line["start"] < end <= line["end"]:
                raise ValueError("actor_end must be a finite time inside the line's window")
            first = span[0] if span and span[0] < end - line["start"] else 0.0
            out[i] = first, end - line["start"]
    return out


def actor_ends(job_id, lines):
    """Seconds from each window's start to the actor's last sound in it, or None."""
    return [span and span[1] for span in actor_spans(job_id, lines)]


def trim_bounds(envelope, sr):
    """VoiceStudio trim start, exclusive end and last audible boundary, in samples.

    Keep 50 ms on either side of activity above -50 dBFS, as in
    services/audio_dsp.trim_speech_padding. Silence retains the full duration.
    """
    import numpy as np

    voiced = np.flatnonzero(envelope > 10 ** (-50 / 20))
    if not len(voiced):
        return 0, len(envelope), None
    margin = int(sr * 0.05)
    end = int(voiced[-1]) + 1
    return max(0, int(voiced[0]) - margin), min(len(envelope), end + margin), end


def speech_length(wav):
    """A take's length in seconds after VoiceStudio's edge trim."""
    import numpy as np
    import soundfile as sf

    audio, sr = sf.read(wav, dtype="float32", always_2d=True)
    first, last, _ = trim_bounds(np.abs(audio).max(axis=1), sr)
    return (last - first) / sr


START_FRAME = 0.01  # s
START_SPEECH_DB = -15  # below the take's loudest 50 ms: this loud is speech, voiced or not
START_VOICED_DB = -25  # a voiced sound (a soft first word) is speech down to here
START_KEEP = 0.15  # s before the first speech left alone: an "f" or "s" is quieter than its vowel
START_GAIN = 0.2  # s; a faint start shorter than this is left alone


def _voiced(audio, sr, at, low=70, high=400):
    """Whether the 40 ms around sample `at` repeats at a voice's pitch, as a vowel does and a breath doesn't."""
    import numpy as np

    width, lags = int(sr * 0.04), range(int(sr / high), int(sr / low))
    first = max(0, at - width // 2)
    x = audio[first : first + width + lags.stop]
    if len(x) < width + lags.stop:
        return False
    x = x - x.mean()
    windows = np.lib.stride_tricks.sliding_window_view(x, width)[lags.start : lags.stop]
    norms = np.linalg.norm(windows, axis=1) * np.linalg.norm(x[:width])
    return bool((windows @ x[:width] > 0.6 * norms + 1e-9).any())


def faint_start(audio, sr):
    """Samples at a take's start that hold only a breath, a click or silence before its
    first word: 0 when there are none worth removing. OmniVoice begins some takes with a
    sound just above the level VoiceStudio trims at, and the line then waits behind it."""
    import numpy as np

    size = int(sr * START_FRAME)
    count = len(audio) // size
    if count < 10:
        return 0
    power = (audio[: count * size].reshape(count, size).astype("float64") ** 2).mean(axis=1)
    smooth = np.convolve(power, np.ones(5) / 5, "same")
    level = 10 * np.log10(smooth / max(smooth.max(), 1e-12) + 1e-9)
    run = 0
    for i, db in enumerate(level):
        speech = db > START_SPEECH_DB or (db > START_VOICED_DB and _voiced(audio, sr, i * size + size // 2))
        run = run + 1 if speech else 0
        if run == 3:
            break
    else:
        return 0
    cut = (i - 2) * size - int(START_KEEP * sr)
    kept, _, _ = trim_bounds(np.abs(audio), sr)
    return cut if cut - kept >= START_GAIN * sr else 0


def quiet_start(wav):
    """Silence a take's faint start in place, so that VoiceStudio's trim takes it off and
    the line begins on time. Its length and file time stay. Returns the seconds it held
    the first word back, 0 when the take is left alone."""
    import os

    import numpy as np
    import soundfile as sf

    info = sf.info(wav)
    audio, sr = sf.read(wav, dtype="float32", always_2d=True)
    cut = faint_start(audio.mean(axis=1), sr)
    if not cut:
        return 0
    kept, _, _ = trim_bounds(np.abs(audio).max(axis=1), sr)
    fade = min(int(0.01 * sr), cut)
    audio[: cut - fade] = 0
    audio[cut - fade : cut] *= np.linspace(0, 1, fade, dtype="float32")[:, None]
    stat, temp = os.stat(wav), wav.with_name(wav.name + ".start.tmp")
    sf.write(temp, audio, sr, format=info.format, subtype=info.subtype)
    os.utime(temp, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    temp.replace(wav)
    return (cut - kept) / sr


OMNIVOICE_SR, OMNIVOICE_FPS = 24000, 25  # OmniVoice's audio tokenizer: 24 kHz, 960-sample frames


STRETCH_USED = 0.5  # share of OmniVoice's stretch of short lines that a take actually speaks


SPEED_EXPONENT = 0.7  # a take asked for at speed s changes length by 1/s**0.7, not 1/s


def part_length(job_id):
    """How many seconds a prepped part runs, or infinity without its separated voices."""
    import soundfile as sf

    vocals = core.JOBS / job_id / "vocals.wav"
    return sf.info(str(vocals)).duration if vocals.is_file() else math.inf


def room(lines, i, overflow=0.3, length=math.inf):
    """The time concise timing gives line i (VoiceStudio's rule, dub_generate.py): its
    window, up to 0.25 s of the gap before the next line (less a 0.05 s buffer), and
    the overflow budget. A take can't run on after the part has ended (`length`): the
    mix is cut there."""
    line = lines[i]
    gap = lines[i + 1]["start"] - line["end"] if i + 1 < len(lines) else 0.0
    borrow = min(gap - 0.05, 0.25) if gap > 0.05 else 0.0
    return min(line["end"] - line["start"] + borrow + overflow, length - line["start"])


QUIET_MARGIN = 0.3  # s; 19 in 20 natural-pace takes ran no longer past the quiet estimate


def first_take_bound(length, quiet=None):
    """How long a line's first take may come out, given its estimate (take_length).
    Estimates are typically within 0.2 s and nine in ten within 0.4 s, but a two- to
    four-word line runs 30-60% long: one estimated at 1.1 s came out at 1.63 s. A first
    render that overflows publishes nothing, so one such line costs the whole pass.
    `quiet` is the estimate with OmniVoice's level raise on a quiet reference
    (take_length with gain): the take can run QUIET_MARGIN past that however far it
    is from `length`. In one film the three first takes that overflowed were
    estimated at 2.74, 2.93 and 3.24 s and ran 3.36, 4.10 and 4.14 s; with the gain
    they were estimated at 3.43, 4.39 and 4.09 s, and no take of 494 ran more than
    0.36 s past that estimate."""
    bound = length + max(0.4, 0.5 * length if length < 1.3 else 0.0)
    return max(bound, quiet + QUIET_MARGIN) if quiet else bound


def guard_speed(length, available, exponent=SPEED_EXPONENT, quiet=None):
    """The speed to ask of a take nobody has measured yet so that it still fits
    `available` seconds if it runs as long as first_take_bound allows (`quiet` as
    there); None when it fits at natural pace. Capped at fill's fastest: beyond that
    the text has to change (fit_rows flags it). Fill re-times the published take
    against the actor afterwards, so a guard that wasn't needed costs one more take."""
    bound = first_take_bound(length, quiet)
    if available <= 0 or bound <= available:
        return None
    return min((bound / available) ** (1 / exponent), FILL_SPEED[1])


def at_speed(natural, speed, exponent=SPEED_EXPONENT):
    """A take's length at `speed`, from its length at natural pace. It changes
    less than the speed asks: slowed, OmniVoice often says the words at its own
    pace and leaves the extra time silent, which is trimmed; sped up, it
    shortens less too. (IndexTTS's duration factor is exact: exponent 1.)"""
    return natural / speed**exponent


def crowding(length, available, fastest=FILL_SPEED[1], exponent=SPEED_EXPONENT, sure=False):
    """What to flag an estimated take in `available` seconds with: "OVER?" when it overflows
    even at the fastest speed, "risk" when it comes within 0.3 s of that, or could overflow if
    it ran as long as such estimates have been wrong (first_take_bound; not when `sure`)."""
    if at_speed(length, fastest, exponent) > available:
        return "OVER?"
    unsure = length if sure else first_take_bound(length)
    risky = at_speed(length, fastest, exponent) > available - 0.3 or at_speed(unsure, fastest, exponent) > available
    return "risk" if risky else ""


def longest(available):
    """The longest estimate that crowding lets into `available` seconds without a flag."""
    return next((n / 50 for n in range(round(available * 75), 0, -1) if not crowding(n / 50, available)), 0.0)


def clips_overflow(lines, i, mode, voices, job_id, lang="en", overflow=0.3):
    """Whether line i's take, made from the voice's clips instead of the line's own
    original, would run past its room at the fastest speed it may have. A line hurried in
    a crowded window can fit only at the actor's own pace; from the clips it would stop the part."""
    key = references.fallback_voice(lines[i], mode, voices)
    if "clips" not in voices[key]:
        return False
    words = voicecast.spoken_text(lines[i])
    length = take_length(voicecast.voice_wav(key), voices[key].get("ref_text", ""), words, lang=lang)
    fastest = lines[i].get("speed", FILL_SPEED[1] if mode.get("fill", True) else 1.0)
    return crowding(length, room(lines, i, overflow, part_length(job_id)), fastest) == "OVER?"


def _voicestudio_normalizer(backend):
    """Load the checkout's normalizer without replacing this module's globals."""
    import importlib.util

    # VoiceStudio's normalizer imports helpers such as core.language_variants.
    # It loads them lazily. Keep the checkout importable under its own
    # package name and leave dubbing.core independent of that package.
    import sys

    if str(backend) not in sys.path:
        sys.path.append(str(backend))
    path = pathlib.Path(backend) / "services" / "text_normalization.py"
    spec = importlib.util.spec_from_file_location("voicestudio_text_normalization", path)
    norm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(norm)
    return norm.normalize_text


@functools.lru_cache(maxsize=1)
def _omnivoice():
    """OmniVoice's length rule and reference helpers, and VoiceStudio's text
    normalization, from the VoiceStudio checkout this Python runs from."""
    import omnivoice
    from omnivoice.utils.audio import remove_silence_safe
    from omnivoice.utils.duration import RuleDurationEstimator
    from omnivoice.utils.text import add_punctuation

    backend = pathlib.Path(omnivoice.__file__).parents[1] / "backend"
    return RuleDurationEstimator(), add_punctuation, remove_silence_safe, _voicestudio_normalizer(backend)


QUIET_RMS = 0.1  # OmniVoice raises a reference quieter than this to it before the silence trim


def clip_frames(audio, sr, gain=False):
    """A reference's length in OmniVoice frames, prepared as OmniVoice prepares it
    (create_voice_clone_prompt): mono at 24 kHz, pauses over 0.2 s shortened and
    the edges trimmed. OmniVoice first raises a clip quieter than QUIET_RMS to it,
    which only `gain` does here: on a quiet clip more of it then survives the
    trim, and its takes come out longer. Leaving that out predicts most takes
    better (docs/research/timing.md#finding-27), but a quiet clip's take can then run a second
    past the estimate, so the first take's guard covers both (first_take_bound)."""
    if not len(audio):
        return 0  # a draft line that starts and ends at one time
    import torch
    import torchaudio

    wav = torch.from_numpy(audio.mean(axis=1) if audio.ndim > 1 else audio)[None]
    wav = torchaudio.functional.resample(wav, sr, OMNIVOICE_SR)
    rms = torch.sqrt(torch.mean(torch.square(wav))).item() if gain else QUIET_RMS
    if 0 < rms < QUIET_RMS:
        wav = wav * (QUIET_RMS / rms)
    wav = _omnivoice()[2](wav, OMNIVOICE_SR, mid_sil=200, lead_sil=100, trail_sil=200)
    return wav.size(-1) * OMNIVOICE_FPS // OMNIVOICE_SR


@functools.lru_cache(maxsize=512)
def _ref_frames(path, mtime, gain=False):
    """clip_frames of a reference's file, as it was at `mtime`."""
    import soundfile as sf

    return clip_frames(*sf.read(path, dtype="float32"), gain)


def take_length(ref_audio, ref_text, text, speed=1.0, lang="en", gain=False):
    """How long a take of `text` (in language `lang`) cloned from this reference
    will be, in seconds of trimmed speech (as speech_length measures it). OmniVoice
    fixes a take's length before generating it (omnivoice/utils/duration.py): the
    reference's length times the text's weight over the transcript's weight. A
    kanji weighs 3, kana 2.2, a digit 3.5, a Latin letter 1 and a space 0.2, so
    English follows how dense the actor's Japanese is and how fast they said it
    (and Japanese how many letters the actor's English took, and how fast).
    Anything under 2 s is stretched towards 2 s; takes speak about half of that
    stretch. Fitted on about 1,000 Japanese -> English takes: typically within
    0.2 s, nine in ten within 0.4 s, about as close as two takes of one line are
    to each other. With `gain`, the reference is measured after OmniVoice's level
    raise on a quiet clip (_ref_frames): the longest a first take may run."""
    estimator, add_punctuation, _, normalize = _omnivoice()
    ref = pathlib.Path(ref_audio)
    frames = _ref_frames(str(ref), ref.stat().st_mtime, gain)
    text, ref_text = normalize(LANGUAGES[lang].speakable(text), lang), add_punctuation(ref_text)
    plain = estimator.estimate_duration(text, ref_text, frames, low_threshold=None)
    stretched = estimator.estimate_duration(text, ref_text, frames)
    return at_speed((stretched - STRETCH_USED * (stretched - plain)) / OMNIVOICE_FPS, speed)


def weight_for(seconds, frames, ref_text):
    """The OmniVoice weight of the text whose take speaks for `seconds` on a reference of
    `frames` with this transcript: take_length turned round."""
    estimator, add_punctuation, _, _ = _omnivoice()
    rate = estimator.calculate_total_weight(add_punctuation(ref_text)) / (frames / OMNIVOICE_FPS)
    low, high = 0.0, seconds  # by weight alone: the stretch of a short line only adds to it
    for _ in range(20):
        middle = (low + high) / 2
        stretched = 2 * (middle / 2) ** (1 / 3) if middle < 2 else middle
        if middle + STRETCH_USED * (stretched - middle) < seconds:
            low = middle
        else:
            high = middle
    return low * rate


def budgets(vocals, lines, spans, src, tgt):
    """How much text each line's time holds when its own original is the reference (line_ref),
    as (characters, at most): what ends with the actor's last sound, and the most that fits
    the line's room without a flag (crowding). None for a line without words or speech, and for
    all of them in a language with no CHARACTER_WEIGHT. `vocals` is the part's separated voices,
    `spans` the speech found in them."""
    import soundfile as sf

    each = getattr(LANGUAGES[tgt], "CHARACTER_WEIGHT", None)
    if not each or not lines:
        return [None] * len(lines)
    audio, sr = sf.read(vocals, dtype="float32")
    found = []
    for i, (line, span) in enumerate(zip(lines, spans_in(spans, lines))):
        text = line.get(src, "").strip()
        frames = clip_frames(audio[int(line["start"] * sr) : int(line["end"] * sr)], sr) if text and span else 0
        if not frames:
            found.append(None)
            continue
        times = span[1], longest(room(lines, i, length=len(audio) / sr))
        found.append(tuple(round(weight_for(t, frames, text) / each) for t in times))
    return found


# The "american" voice's engine, IndexTTS 2.5, fixes no length before it speaks. Following
# each line's original as its emotion reference, it keeps much of the actor's pace, so
# its takes follow both the English and how long the actor speaks in the window. Fitted
# on about 780 takes from an animated series and a live-action film: typically within
# 0.2 s, nine in ten within 0.5 s, and a fit on either show predicts the other as well.
IDX_LENGTH = (0.33, 0.10, 0.44)  # s: base, per English syllable, per second of the actor's speech


def syllables(text):
    """English syllables, counted by vowel groups (a number as two per digit)."""
    n = 0
    for word in re.findall(r"[A-Za-z']+|\d+", text):
        if word.isdigit():
            n += 2 * len(word)
            continue
        word = word.lower().replace("'", "")
        count = len(re.findall(r"[aeiouy]+", word))
        if word.endswith("e") and not word.endswith(("le", "ee", "ye")) and count > 1:
            count -= 1  # a silent e
        n += max(count, 1)
    return n


def indextts_length(text, actor, speed=1.0):
    """How long an IndexTTS take of `text` will be, in seconds of trimmed speech,
    when the actor speaks for `actor` seconds in the window. Its duration factor
    (VoiceStudio's speed, with the pinned fork) scales a take exactly."""
    base, per_syllable, per_actor = IDX_LENGTH
    return (base + per_syllable * syllables(text) + per_actor * actor) / speed


SHORT_BY = 0.5  # s of the actor's speech left uncovered that makes a line "SHORT"


def fit_rows(name, overflow=0.3, predict=False, short=False, voice=None, notes=None):
    """Each rendered clip's length vs its window, and the room concise timing
    allows: VoiceStudio's own rule (dub_generate.py) of the window, plus up to
    0.25 s of the gap before the next line (less a 0.05 s buffer), plus the
    overflow budget. Takes are measured with their edge silence trimmed, as
    VoiceStudio does. With `predict`, lines not rendered yet get the length
    OmniVoice will give them at natural pace ("est", take_length), from the
    reference the render will use: the line's own original when the part renders
    with per-line references and its window is clean (fallbacks are printed, as
    generate prints them), otherwise the voice's clips. They're flagged "OVER?"
    if the estimate exceeds the room, "risk" if within 0.3 s of it. When the part
    renders with fill, a line only overflows if it would even at fill's fastest
    speed. With `short`, a line whose English ends more than SHORT_BY before the
    actor stops is flagged "SHORT" (the take as rendered) or "SHORT?" (the
    estimate at natural pace), with the actor's end in "actor". Review meaning,
    source pauses and quiet-reference estimation before expanding the text;
    complete translations do not need invented padding. Estimates get no credit
    for fill's slowing: slowed takes often come out little longer, so the text
    has to fill the time by itself.
    A part in the "american" voice is estimated with IndexTTS's length
    (indextts_length) instead. Its duration factor scales a take exactly, so
    there fill's slowest speed is credited, and "SHORT?" means even that ends
    SHORT_BY early. `voice` estimates the part in another voice than its own
    renders (the director's script in the American voice, with each line's
    "text_us"): its takes are ignored and every line is estimated. `notes`
    collects the per-line reference notes generate would print (references.line_refs)."""
    work = core.part_dir(name)
    job = core.load_json(work / "segments.json")["job_id"]
    pair = core.langs(name)
    tgt = pair[1]
    script = core.load_json(work / "script.json")
    lines = script["lines"]
    rendered = core.load_json(work / "rendered.json", {})
    mode = script.get("render", {})
    other = voice is not None and voice != mode.get("voice", "actor")
    if other:
        # Another voice's render: nothing of this one's applies, and it renders with fill.
        rendered, mode = {}, {"fill": True, "voice": voice}
        if voice == "american":
            lines = [{**line, "text": line.get("text_us", line["text"])} for line in lines]
    fill = mode.get("fill", not rendered)
    fastest = FILL_SPEED[1] if fill else 1.0
    american = mode.get("voice") == "american"
    exponent = 1.0 if american else SPEED_EXPONENT
    slowest = FILL_SPEED[0] if fill and american else 1.0
    voices = voicecast.load_voices()
    ids = [voicecast.line_id(line, voices) for line in lines]
    own, base = {}, {}  # per-line references by line id, voices' references by key
    check_references = (
        bool(mode.get("fallback_voices"))
        or any("fallback_voice" in line for line in lines)
        or any("fallback_voice" in settings for settings in rendered.values())
    )
    if predict and not american:
        todo = [
            k
            for k, i in enumerate(ids)
            if (check_references or not core.take_wav(job, i, tgt).exists()) and "clips" in voices[lines[k]["voice"]]
        ]
        keys = {references.fallback_voice(lines[k], mode, voices) for k in todo}
        base = {
            key: (voicecast.voice_wav(key), voices[key].get("ref_text", "")) for key in keys if "clips" in voices[key]
        }
        if todo and mode.get("line_ref", not rendered and PAIRS[pair]["line_ref"]):
            # Generation checks the full cast, including lines with cached takes.
            # Keep those rivals and their cached source checks after a rewording.
            own = references.line_refs(
                work,
                job,
                lines,
                ids,
                dips=mode.get("dips", not rendered),
                cast_lines=mode.get("cast_lines", not rendered),
                prefix=mode.get("ref_prefix", True),
                notes=notes,
            )
    spans = actor_spans(job, lines) if short or (predict and american) else [None] * len(lines)
    total = part_length(job)
    rows = []
    for i, (line, sid, span) in enumerate(zip(lines, ids, spans)):
        line_fastest = line.get("speed", fastest)
        line_slowest = line.get("speed", slowest)
        wav = core.take_wav(job, sid, tgt)
        if other:
            wav = core.JOBS / job / "none"
        end = span and span[1] if short else None
        row = {
            "i": i,
            "start": line["start"],
            "text": line["text"],
            "window": line["end"] - line["start"],
            "actor": end,
        }
        row["room"] = room(lines, i, overflow, total)
        length = None
        stale = (
            predict
            and not american
            and check_references
            and references.reference_signature(rendered.get(sid, {}))
            != references.reference_settings(line, mode, own.get(sid))
        )
        if stale:
            row["stale_reference"] = True
        if wav.exists() and not stale:
            length = row["speech"] = speech_length(wav)
            row["flag"] = "OVER" if row["speech"] > row["room"] else ("tight" if row["speech"] > row["window"] else "")
        else:
            row["speech"], row["flag"] = None, ""
            ref = own.get(sid) or base.get(references.fallback_voice(line, mode))
            if american and predict:
                time = span[1] - span[0] if span else row["window"]
                length = row["est"] = indextts_length(voicecast.spoken_text(line), time)
            elif ref:
                length = row["est"] = take_length(*ref, voicecast.spoken_text(line), lang=tgt)
            if length:
                if "speed" in line:
                    row["est"] = at_speed(length, line["speed"], exponent)
                # An OmniVoice estimate is least sure for a short line.
                sure = american or "speed" in line
                row["flag"] = crowding(length, row["room"], line_fastest, exponent, sure)
        # A take as rendered; an estimate as slow as fill can make it (American: exact).
        ends_at = at_speed(length, line_slowest, exponent) if length and row["speech"] is None else length
        if short and end and length and not row["flag"] and ends_at < end - SHORT_BY:
            row["flag"] = "SHORT" if row["speech"] is not None else "SHORT?"
        rows.append(row)
    return rows
