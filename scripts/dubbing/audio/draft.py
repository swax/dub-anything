"""First draft of a clip's script: careful transcript, real timings, suggested cast.

Usage: scripts/audio.py draft <name> [<name> ...] [--cast key,key,...] [--recast]   (after `dub.py prep`)

1. Whisper large-v3 (beam 5, word timings) over the separated vocals, in the
   part's source language (Japanese unless `dub.py prep --source` said otherwise).
2. Silero VAD finds where speech really is. Whisper's times run ~0.4 s early,
   so each phrase is snapped to the VAD onset/offset near it, then pulled back
   to the true attack when the VAD missed a soft onset (see audio.py edges). Speech
   that no phrase covers is re-transcribed on its own, which recovers lines
   the full pass skips.
3. Each phrase is scored against the show's cast in its job's voices.json (WeSpeaker
   embeddings, the model that ships with pyannote): the voices built from the
   show's own parts (<show>-NN), or every voice while the show has none yet;
   --cast picks them by hand. A voice is represented by
   its reference clips plus every line already cast to it in the show's other
   scripts, so casting gets surer with each directed part. The best match and
   runner-up are shown, and weak or short matches are flagged with '?'.
4. Speech already in the target language (English in a Japanese film) is found
   by Whisper's language detection and re-transcribed in that language (forced
   to the source language, Whisper silently *translates* it). Such lines are
   tagged [English]: keep the original, caption it. So is speech in a third
   language (Finnish in a film set in Finland). Either counts only when Whisper
   is also surer of the phrase in that language than in the source language;
   a phrase detected as the target language that fails this keeps its source
   transcript, tagged [English?] with the English reading, to re-listen.
   (Whisper's detection calls short Spanish over music English.)
6. When media.py subs has read the video's burned-in captions (<part>/subs.json),
   each phrase is shown with the captions on screen during it: the
   broadcaster's own text, often with the speaker's name or colour. Phrases
   during a song (♪ captions) are marked to keep the original.
5. A long phrase that is one of Whisper's stock hallucinations usually hides
   real speech, so it's re-transcribed one stretch of speech at a time, in
   the source or the target language, whichever Whisper is surer of. Shorter
   ones are flagged, and so is a recovered phrase that only says thanks
   ("¡Gracias!" on crowd noise) or that is a piece of a stock phrase (each
   uncovered stretch keeps only its own words, so one stock phrase over music
   can come back as several pieces, none of them stock on its own).

--recast keeps an existing draft.json's transcript and windows and only
suggests the speakers again: for a new show, draft the first parts, build their
voices (cast.py cluster), then recast them without transcribing again.

Prints the draft and writes <part>/draft.json ({"lines": [...]} with start,
end, voice, the transcript under the source language's code ("ja", "en" or "es"),
text="" plus score fields). The director still decides: fix mishearings, confirm
the cast, merge or split lines, then write script.json.
"""

import argparse
import re

from dubbing.audio import edges
from dubbing.casting import embeddings
from dubbing.core import JOBS, langs, load_json, part_dir, save_json, whisper_setup
from dubbing.languages import LANGUAGES, NAMES

whisper_setup()
from faster_whisper.audio import decode_audio  # noqa: E402
from faster_whisper.vad import VadOptions, get_speech_timestamps  # noqa: E402
from dubbing.audio.whisper_safe import WhisperModel, hold_gpu_for_whisper  # noqa: E402

SR = embeddings.SR
EARLY = 0.35  # typical Whisper lead when no VAD span is near


def vad_spans(audio):
    opts = VadOptions(threshold=0.5, min_silence_duration_ms=120, speech_pad_ms=30)
    return [(s["start"] / SR, s["end"] / SR) for s in get_speech_timestamps(audio, opts)]


def hallucination(text, lang="ja", recovered=False):
    """Whether a phrase holds one of Whisper's stock hallucinations on hums, music
    and silence, told the language (its module's HALLUCINATIONS), or is a recovered
    phrase (speech the full pass skipped) that only says thanks (THANKS): real
    thanks are common in dialogue, so only those are suspect."""
    known = LANGUAGES.get(lang)
    return bool(known) and (
        any(h in text.lower() for h in known.HALLUCINATIONS)
        or (recovered and re.sub(r"[^\w\s]", "", text).strip().lower() in known.THANKS)
    )


def stretches(spans, a, b, pause=1.5, longest=8.0):
    """The VAD spans inside [a, b], joined across pauses shorter than `pause` s
    into stretches of at most `longest` s."""
    out = []
    for s, e in spans:
        s, e = max(s, a), min(e, b)
        if e - s < 0.2:
            continue
        if out and s - out[-1][1] < pause and e - out[-1][0] <= longest:
            out[-1][1] = e
        else:
            out.append([s, e])
    return out


def spoken_language(model, clip):
    """Whisper's language for a phrase, when it is sure (else None)."""
    lang, prob, _ = model.detect_language(clip)
    return lang if prob >= 0.6 else None


def transcribe(model, audio, offset=0.0, language="ja"):
    """Whisper phrases with their words in clip time: {start, end, said, words, logprob}."""
    segs, _ = model.transcribe(
        audio, language=language, beam_size=5, vad_filter=False, condition_on_previous_text=False, word_timestamps=True
    )
    out = []
    for s in segs:
        words = [(w.start + offset, w.end + offset, w.word) for w in (s.words or []) if w.word.strip()]
        if words:
            out.append({**phrase(words), "logprob": s.avg_logprob})
    return out


def confidence(found):
    """Whisper's mean log-probability over transcribed phrases, weighted by length."""
    chars = sum(len(p["said"]) for p in found)
    return sum(p["logprob"] * len(p["said"]) for p in found) / chars if chars else -9.0


def surer(model, clip, offset, src, tgt):
    """Transcribe in the source language, in the target language and in any third
    language Whisper detects, and keep the language Whisper is surer of, as
    (language, phrases). Its language detection calls heavily accented English
    Korean or Breton; its confidence doesn't lie that way."""
    best = None
    # A third language competes too, or Whisper translates it.
    other = spoken_language(model, clip)
    for lang in (src, tgt) + ((other,) if other and other not in (src, tgt) else ()):
        found = transcribe(model, clip, offset, language=lang)
        score = confidence(found)
        if best is None or score > best[0]:
            best = (score, lang, found)
    return best[1], best[2]


def phrase(words):
    return {"start": words[0][0], "end": words[-1][1], "said": "".join(w[2] for w in words).strip(), "words": words}


def snap(p, spans, duration):
    """Move a Whisper phrase onto the speech the VAD found near it."""
    near = [s for s in spans if s[1] > p["start"] - 0.3 and s[0] < p["end"] + 0.8]
    starts = [a for a, _ in near if p["start"] - 0.3 <= a <= p["start"] + 0.8]
    ends = [b for a, b in near if a < p["end"] + 0.4]
    # The onset nearest where Whisper's (early) start says speech should begin.
    expect = p["start"] + EARLY
    p["start"] = round(min(starts, key=lambda a: abs(a - expect)) if starts else expect, 2)
    p["end"] = round(min(duration, max([p["end"] + EARLY] + ends)), 2)
    return p


def true_start(db, start, end, floor_t):
    """Where the voice of a phrase really starts. VAD misses soft onsets, and a window
    that opens mid-sound chops the actor audibly (audio.py edges has the rule). Where it
    found no onset near Whisper's early start, the phrase would open in the silence
    before the line, up to a second or more ahead of the lips."""
    level = edges.line_level(db, start, end)
    onset, from_silence = edges.voiced_onset(db, start, max(floor_t, start - edges.SEARCH), level) or (None, False)
    if onset is None:
        return edges.later_start(db, start, end, level) or start
    k = int(start * SR / edges.HOP)
    limit = edges.MAX_SHIFT_SILENT if from_silence else edges.MAX_SHIFT
    if edges.MIN_SHIFT <= start - onset <= limit and max(db[k - 2 : k]) - level >= edges.CUT_DB:
        return round(onset, 2)
    return start


def without_repeated_words(phrases):
    """Drop single-word recoveries already heard at the same time in another pass.

    Adjacent gap searches include context. A repeated fragment can snap onto
    the next onset or cut a whole sentence down to its first syllable. Compare
    the original word times before trimming any windows to their neighbours.
    """

    def fragment(p):
        return p.get("recovered") and len(p.get("words", ())) == 1

    def key(p, word):
        return p.get("lang"), word.strip().rstrip(".,!?。、！？")

    # Prefer full-pass evidence and complete phrases over an isolated recovery.
    seen = {}
    for p in phrases:
        if not fragment(p):
            for a, b, word in p.get("words", ()):
                seen.setdefault(key(p, word), []).append((a, b))

    keep = []
    for p in phrases:
        if fragment(p):
            ((start, end, word),) = p["words"]
            times = seen.setdefault(key(p, word), [])
            # Require at least half of both words to coincide. A real repeat
            # can have the same text and even snap to the same VAD onset.
            if (
                key(p, word)[1]
                and end > start
                and any(2 * (min(end, b) - max(start, a)) >= max(end - start, b - a) for a, b in times)
            ):
                continue
            times.append((start, end))
        keep.append(p)
    return keep


def settle(phrases):
    """Time order, no overlaps."""
    phrases = without_repeated_words(phrases)
    phrases.sort(key=lambda p: p["start"])
    for a, b in zip(phrases, phrases[1:]):
        a["end"] = min(a["end"], b["start"])
    return phrases


def uncovered(phrases, spans, min_len=0.3):
    gaps = []
    for a, b in spans:
        cur = a
        for p in phrases:
            if p["end"] <= cur or p["start"] >= b:
                continue
            if p["start"] - cur >= min_len:
                gaps.append((cur, p["start"]))
            cur = max(cur, p["end"])
        if b - cur >= min_len:
            gaps.append((cur, b))
    return gaps


def on_screen(subs, p):
    """Captions (from media.py subs) shown during a phrase; song markers left out."""
    return [e for e in subs if e["text"] != "♪" and e["start"] < p["end"] + 0.3 and e["end"] > p["start"] - 0.3]


def in_song(subs, p):
    return any(e["text"] == "♪" and e["start"] < p["end"] and e["end"] > p["start"] for e in subs)


def caption(e):
    who = ("≪" if e["off"] else "") + (f"({e['name']})" if e["name"] else "")
    kind = f" [{e['kind']} appearance]" if e.get("kind") else ""
    return f"{who}{e['text']} [{e['color']}]" + kind


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="+", metavar="name", help="one or more prepped clips (the models load once)")
    ap.add_argument(
        "--cast",
        help="comma-separated voice keys to consider (default: the show's own voices, or all while it has none)",
    )
    ap.add_argument("--model", default="Systran/faster-whisper-large-v3", help="Whisper model (default: large-v3)")
    ap.add_argument(
        "--recast",
        action="store_true",
        help="keep each clip's draft.json transcript and only suggest speakers again (after "
        "building voices for a new show's first drafts)",
    )
    args = ap.parse_args()
    if not args.recast:
        hold_gpu_for_whisper()  # the speaker embeddings wait for the GPU themselves (embedder)
    model = None if args.recast else WhisperModel(args.model, device="auto", compute_type="default")
    loaded = []

    def embed_once():
        if not loaded:
            embed = embeddings.embedder()
            loaded.append(embeddings.cached_embedder(embed) if embed is not None and len(args.names) > 1 else embed)
        return loaded[0]

    for name in args.names:
        if len(args.names) > 1:
            print(f"=== {name}")
        draft(name, args.cast, model, embed_once)


def draft(name, cast, model, embed_once):
    work = part_dir(name)
    job = load_json(work / "segments.json")["job_id"]
    src, tgt = langs(name)
    audio = decode_audio(str(JOBS / job / "vocals.wav"), sampling_rate=SR)
    duration = len(audio) / SR
    if model is None:
        # --recast: the transcript and windows stay; only the speakers are suggested again.
        phrases = [
            {
                **{k: v for k, v in line.items() if k not in ("voice", "score", "alt", "alt_score", "text", src)},
                "said": line.get(src, ""),
            }
            for line in load_json(work / "draft.json")["lines"]
        ]
        return suggest(name, work, audio, phrases, vad_spans(audio), cast, embed_once)

    spans = vad_spans(audio)
    phrases = settle([snap(p, spans, duration) for p in transcribe(model, audio, language=src)])
    # Focused passes (with 1 s of context) over speech the full pass skipped;
    # keep only the words that land in the gap.
    for a, b in uncovered(phrases, spans):
        lo, hi = max(0.0, a - 1.0), min(duration, b + 1.0)
        for p in transcribe(model, audio[int(lo * SR) : int(hi * SR)], lo, language=src):
            words = [w for w in p["words"] if a - 0.2 <= (w[0] + w[1]) / 2 + EARLY <= b + 0.2]
            if words:
                phrases.append(
                    {
                        **snap(phrase(words), spans, duration),
                        "recovered": True,
                        **({"suspect": True} if hallucination(p["said"], src) else {}),
                    }
                )
    phrases = settle(phrases)
    # A hallucination over a long stretch hides real speech (a whole phone call
    # in accented English became "ご視聴ありがとうございました"): redo it a
    # stretch at a time, in whichever language Whisper is surer of.
    for p in [p for p in phrases if hallucination(p["said"], src) and p["end"] - p["start"] > 3.0]:
        phrases.remove(p)
        for a, b in stretches(spans, p["start"], p["end"]):
            lang, found = surer(model, audio[int(a * SR) : int(b * SR)], a, src, tgt)
            for q in found:
                if not hallucination(q["said"], lang):
                    phrases.append(
                        {**snap(q, spans, duration), "recovered": True, **({"lang": lang} if lang != src else {})}
                    )
    phrases = settle(phrases)
    # Speech already in the target language, or in a third language (a film set
    # abroad): forced to the source language, Whisper translates it.
    for p in phrases:
        if p.get("lang") or p["end"] - p["start"] < 1.0:
            continue
        clip = audio[int(p["start"] * SR) : int(p["end"] * SR)]
        lang = spoken_language(model, clip)
        if lang and lang != src:
            # A second opinion: the language counts only when Whisper transcribes the
            # phrase more surely in it than in the source language. Its detection calls
            # short Spanish over music English, and forced to English it translates.
            found = transcribe(model, clip, language=lang)
            if found and confidence(found) > confidence(transcribe(model, clip, language=src)):
                p["lang"] = lang
                p["said"] = " ".join(q["said"] for q in found)
            elif found and lang == tgt:
                # The target language stays a question for the director, not a verdict.
                p["maybe"] = {"lang": lang, "said": " ".join(q["said"] for q in found)}
    db = edges.frames_db(audio)
    for i, p in enumerate(phrases):
        p["start"] = true_start(db, p["start"], p["end"], phrases[i - 1]["end"] if i else 0.0)
    suggest(name, work, audio, phrases, spans, cast, embed_once)


def suggest(name, work, audio, phrases, spans, cast, embed_once):
    """Score each phrase against the cast, print the draft and write draft.json."""
    src = langs(name)[0]
    # A part to subtitle has no voices to cast its lines to.
    subtitles = load_json(work / "segments.json", {}).get("subtitles_only")
    embed = None if subtitles else embed_once()
    cents = (
        embeddings.cast_centroids(
            embed, set(cast.split(",")) if cast else embeddings.show_cast(name) or None, exclude=name
        )
        if embed
        else {}
    )
    for p in phrases:
        if not cents or p["end"] - p["start"] < 0.3:
            continue
        v = embed(audio[int(p["start"] * SR) : int(p["end"] * SR)])
        ranked = sorted(((float(v @ c), k) for k, c in cents.items()), reverse=True)
        p["voice"], p["score"] = ranked[0][1], round(ranked[0][0], 2)
        if len(ranked) > 1:
            p["alt"], p["alt_score"] = ranked[1][1], round(ranked[1][0], 2)

    subs = load_json(work / "subs.json", {}).get("events", [])
    if not subtitles:
        print(
            "cast considered: "
            + (
                ", ".join(f"{k} ({embeddings.cast_centroids.counts[k]})" for k in cents)
                or "(none – no usable voices yet)"
            )
        )
    for i, p in enumerate(phrases):
        sure = (
            p.get("score", 0) >= 0.3
            and p["end"] - p["start"] >= 0.6
            and p.get("score", 0) - p.get("alt_score", -1) >= 0.15
        )
        who = f"{p.get('voice', '-'):>10s} {p.get('score', 0):4.2f}{' ' if sure else '?'}"
        alt = f"({p['alt']} {p['alt_score']:.2f})" if "alt" in p else ""
        tag = " [recovered]" if p.get("recovered") else ""
        if p.get("lang"):
            tag += f" [{NAMES.get(p['lang'], p['lang'])}: keep the original, caption it]"
        elif p.get("maybe"):
            tag += (
                f' [{NAMES.get(p["maybe"]["lang"], p["maybe"]["lang"])}?: "{p["maybe"]["said"]}", '
                f"but Whisper is surer of it in {NAMES.get(src, src)}; re-listen]"
            )
        if p.get("suspect") or hallucination(p["said"], p.get("lang", src), p.get("recovered")):
            p["suspect"] = True
            tag += " [likely Whisper hallucination]"
        if in_song(subs, p):
            # Lyrics stay in the original audio; don't copy them into the notes.
            p["song"] = True
            print(f"L{i:02d} {p['start']:7.2f}-{p['end']:7.2f}  [song: keep the original]")
            continue
        cols = "" if subtitles else f"{who} {alt:18s} "
        print(f"L{i:02d} {p['start']:7.2f}-{p['end']:7.2f}  {cols}{p['said']}{tag}")
        if on_screen(subs, p):
            p["cc"] = " / ".join(caption(e) for e in on_screen(subs, p))
            print(f"{'':45s}cc: {p['cc']}")
    shown = {id(e) for p in phrases for e in on_screen(subs, p)}
    missed = [e for e in subs if e["text"] != "♪" and id(e) not in shown and not in_song(subs, e)]
    if missed:
        print("captions outside every line (missed speech, or a caption shown early/late):")
        for e in missed:
            print(f"    {e['start']:7.2f}-{e['end']:7.2f}  {caption(e)}")
    gaps = uncovered(phrases, spans)
    if gaps:
        print("speech not in any line (hums/laughs, or missed words):", " ".join(f"{a:.2f}-{b:.2f}" for a, b in gaps))
    lines = [
        {
            "start": p["start"],
            "end": p["end"],
            "voice": p.get("voice", ""),
            src: p["said"],
            "text": "",
            **{
                k: p[k]
                for k in ("score", "alt", "alt_score", "recovered", "suspect", "lang", "maybe", "cc", "song")
                if k in p
            },
            # Whisper's own word times (they run early), for aligning a corrected line within its phrase.
            **({"words": [[round(a, 2), round(b, 2), w] for a, b, w in p["words"]]} if p.get("words") else {}),
        }
        for p in phrases
    ]
    # In one step: the runner takes the file's being there for a part that is drafted.
    save_json(work / "draft.json", {"lines": lines})
