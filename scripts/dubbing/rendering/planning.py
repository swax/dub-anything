"""Build the segments, reference settings and regeneration list for a render pass."""

import pathlib
import re
import secrets
from collections import Counter

import numpy as np
import soundfile as sf

from dubbing import core
from dubbing.casting import voicecast
from dubbing.casting.references import fallback_voice, line_refs, reference_settings, reference_signature
from dubbing.casting.voicecast import load_voices, voice_wav
from dubbing.core import bulk_of, load_json, part_dir, selected_indices
from dubbing.fileops import take_fingerprint
from dubbing.languages import LANGUAGES
from dubbing.rendering import lengths, options, pacing, voice_profiles
from dubbing.rendering.lengths import (
    FILL_SPEED,
    FILL_TOL,
    SPEED_EXPONENT,
    actor_spans,
    guard_speed,
    indextts_length,
    part_length,
    room,
    speech_length,
    take_length,
)


def emo_refs(work, job_id, lines, ids, alpha):
    """Cut each line's original delivery from the job's separated vocals, for an
    engine that takes an emotion reference (IndexTTS 2). A line's own "emo_alpha"
    overrides the default; 0 turns it off. Returns {id: (path, alpha)}."""
    vocals = core.JOBS / job_id / "vocals.wav"
    info = sf.info(str(vocals))
    emo = bulk_of(work) / "emo"
    emo.mkdir(parents=True, exist_ok=True)
    refs = {}
    for line, i in zip(lines, ids):
        a = line.get("emo_alpha", alpha)
        if not a:
            continue
        path = emo / f"{i}_{line['start']:.2f}-{line['end']:.2f}.wav"
        if not path.exists():
            audio, sr = sf.read(
                str(vocals),
                start=int(line["start"] * info.samplerate),
                stop=int(line["end"] * info.samplerate),
                dtype="float32",
            )
            sf.write(str(path), audio, sr)
        refs[i] = (str(path), a)
    return refs


def incremental_baseline(work, job_id, lines, target):
    """Fail closed before a backend can widen selected-only regen to every line."""
    receipt = load_json(work / "generate-result.json", {}).get("client", {})
    if receipt.get("job_id") != job_id or receipt.get("wav_kind") != "natural":
        raise ValueError("--only needs a completed natural-rate baseline from the current dub.py client")
    voices = load_voices()
    takes = []
    for line in lines:
        lid = voicecast.line_id(line, voices)
        wav = core.take_wav(job_id, lid, target)
        try:
            info = sf.info(wav)
            audio, _ = sf.read(wav, dtype="float32")
            intact = info.frames > 0 and len(audio) == info.frames and np.isfinite(audio).all()
        except (OSError, RuntimeError):
            intact = False
        if not intact:
            raise ValueError(f"--only cannot repair an incomplete/corrupt baseline: {wav}")
        takes.append((lid, wav))
    return takes


class RenderPlan:
    """The part, its take cache and the synthesis request for each pass.

    Planning reads the previous pass and resolves the references, pace and
    settings for the next one. PartRender executes the resulting requests.
    """

    def __init__(self, args):
        self.args = args
        self.work = work = part_dir(args.name)
        self.doc = load_json(work / "segments.json")
        if self.doc.get("subtitles_only"):
            raise SystemExit(f"{args.name} was prepped for subtitles only: prep a dub job to render voices")
        self.job_id = job_id = self.doc["job_id"]
        self.tgt = core.langs(args.name)[1]
        self.script = script = load_json(work / "script.json")
        self.lines = script["lines"] if script else []
        self.only = selected_indices(getattr(args, "only", None), len(self.lines))
        self.explicit_seed = getattr(args, "seed", None)
        audition = getattr(args, "no_export", False) and re.fullmatch(r"\.audition[a-z]{10}", work.suffix)
        if self.explicit_seed is not None and (
            (self.only is None and not audition) or not 0 <= self.explicit_seed < 2**31
        ):
            raise ValueError("--seed requires --only or an isolated audition and a seed from 0 through 2**31-1")
        # A selected-only render puts back any unselected take the backend changes.
        self.protected = self._protected_takes() if self.only is not None else {}
        self.mode = mode = (
            options.render_mode(work, script, args, core.langs(args.name))
            if script
            else {"line_ref": False, "fill": False, "predict_speed": False, "voice": "actor"}
        )
        self.american = mode["voice"] == "american"
        if args.engine is None:
            args.engine = "indextts2" if self.american else "omnivoice"
        if self.explicit_seed is not None and (args.engine != "omnivoice" or self.american):
            raise ValueError("--seed currently supports actor/OmniVoice only")
        if args.emo_alpha is None:
            args.emo_alpha = 0.9 if self.american and args.engine != "omnivoice" else 0.0
        # Takes whose seg_<target> file holds a voice-converted copy (id -> its hash); the
        # engine's own take is kept beside it as src_<target>_<id>.wav.
        self.converted_path = work / "converted.json"
        self.converted = load_json(self.converted_path, {})
        self.rendered_path = work / "rendered.json"  # synthesis settings each cached line was made with
        self.rendered = load_json(self.rendered_path, {})
        # Takes qa.py lines --reroll flagged: synthesized again (on the first pass) for a fresh roll,
        # or, when only the voice conversion garbled them, converted again.
        self.queued = load_json(work / "reroll.json", []) if script else []
        self.reroll = {r["id"] for r in self.queued if not r.get("reconvert") and not r.get("settled")}
        self.forced_regeneration = args.full or self.only is not None or bool(self.reroll)
        self.pending_rerolls = bool(self.reroll)
        self.reconvert = {r["id"] for r in self.queued if r.get("reconvert")}
        self.fitting_paces = {}  # rejected automatic adjustments can reuse a validated published pace
        self.first_paces = {}  # first takes the backend measured too long, and the speed that should fit them
        self.first_tries = Counter()  # and how often each has been asked for again
        self.fresh_paces = {}  # the same speeds for the fresh takes QA asked for
        self.spans = actor_spans(job_id, self.lines) if mode["fill"] else None
        self.ends = [span and span[1] for span in self.spans] if self.spans else None
        for line in self.lines:
            if re.search(r"(\.\.\.|…)\s*$", line["text"]):
                print(f"  warning {line['start']}: ends in '…'; the last word tends to get swallowed")

    def _protected_takes(self):
        """--only re-renders chosen lines of a part that is rendered, whole and intact."""
        args, work, job_id, tgt = self.args, self.work, self.job_id, self.tgt
        if args.full:
            raise ValueError("--only cannot be combined with --full")
        if not self.script or not load_json(work / "rendered.json"):
            raise ValueError("--only requires an already rendered full-part baseline")
        takes = incremental_baseline(work, job_id, self.lines, tgt)
        counts = Counter(lid for lid, _ in takes)
        if any(counts[takes[i][0]] != 1 for i in self.only):
            raise ValueError("--only needs unique line ids; distinguish repeated text with the line's take field")
        return {lid: (wav, wav.read_bytes()) for i, (lid, wav) in enumerate(takes) if i not in self.only}

    # ---- takes on disk ----

    def engine_take(self, i):
        """The engine's own take. A converted copy can start or end a little
        differently, so fill judges timing by the take it was made from."""
        seg, src = core.take_wav(self.job_id, i, self.tgt), core.take_wav(self.job_id, i, self.tgt, "src")
        if src.exists() and seg.exists() and self.converted.get(i) == take_fingerprint(seg):
            return src
        return seg

    # ---- what a pass sends ----

    def plan(self, first):
        """One pass: the segments to send, their ids, the settings each take is made
        with, and the ids to synthesize (None: all)."""
        if not self.script:
            return self._undirected()
        # Hand-directed lines: own timing, speaker and text per line.
        voices = load_voices()
        profile = voice_profiles.pass_profiles(self.work)
        segments, ids, settings = self._segments(first, voices, profile)
        refs = self._references(first, segments, ids, settings, profile)
        if self.mode["fill"]:
            self._fill(segments, ids, settings, refs, voices)
        for seg, lid, line in zip(segments, ids, self.lines):
            if lid in self.fitting_paces:
                pacing.override_speed(seg, settings[lid], self.fitting_paces[lid])
            if "speed" in line:
                pacing.override_speed(seg, settings[lid], line["speed"])
        stuck = self._stuck(first, ids, settings)
        if self.args.engine == "indextts2":
            self._seed(first, segments, ids, settings, stuck)
        if self.args.full and first:
            return segments, ids, settings, None
        return segments, ids, settings, self._to_synthesize(first, ids, settings, stuck)

    def _undirected(self):
        """A part without a script: VoiceStudio's own segments, with <target>.json's text."""
        segments, ids = [], []
        dubbed = load_json(self.work / f"{self.tgt}.json")
        for s in self.doc["segments"]:
            text = dubbed.get(s["id"], "").strip()
            if text:
                segments.append(
                    {
                        "start": s["start"],
                        "end": s["end"],
                        "text": text,
                        "profile_id": s.get("profile_id") or "",
                        "target_lang": self.tgt,
                    }
                )
                ids.append(s["id"])
        return segments, ids, {}, None

    def _segments(self, first, voices, profile):
        """Each line as the backend takes it, its id, and the settings its take is made with."""
        args, tgt, only = self.args, self.tgt, self.only
        segments, ids, settings = [], [], {}
        for line_index, line in enumerate(self.lines):
            # The take keeps its line's id (line_id), whatever text the engine gets.
            seg = {
                "start": line["start"],
                "end": line["end"],
                "text": LANGUAGES[tgt].speakable(voicecast.spoken_text(line)),
                "profile_id": profile(line["voice"], None),
                "target_lang": tgt,
                "effect_preset": line.get("effect", args.effect),
            }
            if instruct := options.check_instruct(line):
                seg["instruct"] = instruct
            segments.append(seg)
            lid = voicecast.line_id(line, voices)
            ids.append(lid)
            settings[lid] = {
                "steps": args.steps,
                "effect": seg["effect_preset"],
                "instruct": seg.get("instruct", ""),
            }
            if "say" in line:
                settings[lid]["say"] = line["say"]  # respelled: that take is made again, no other
            if args.engine != "omnivoice":
                settings[lid]["engine"] = args.engine
            if args.engine == "omnivoice":
                seed = (
                    self.explicit_seed
                    if (only is not None and line_index in only) or (only is None and self.explicit_seed is not None)
                    else self.rendered.get(lid, {}).get("seed")
                )
                if self.explicit_seed is None and first and lid in self.reroll and seed is not None:
                    seed = secrets.randbelow(2**31)
                if seed is not None:
                    seg["profile_id"] = profile(line["voice"], seed)
                    settings[lid]["seed"] = seed
                    settings[lid]["seed_profile"] = seg["profile_id"]
        return segments, ids, settings

    def _references(self, first, segments, ids, settings, profile):
        """Give each line what its take follows: an emotion reference for an engine
        that takes one, its own original as the reference to clone, or the voice it
        falls back to. Returns the per-line references, {id: (path, transcript)}."""
        args, mode = self.args, self.mode
        # Emotion references: each line's own original, for engines that take one.
        emo = emo_refs(self.work, self.job_id, self.lines, ids, args.emo_alpha) if args.engine != "omnivoice" else {}
        for seg, i in zip(segments, ids):
            if i in emo:
                seg["emo_audio"], seg["emo_alpha"] = emo[i]
                settings[i]["emo_alpha"] = emo[i][1]
        # Per-line references: the voice's clips plus the line's own original.
        refs = (
            line_refs(
                self.work,
                self.job_id,
                self.lines,
                ids,
                verbose=first,
                dips=mode["dips"],
                cast_lines=mode["cast_lines"],
                prefix=mode.get("ref_prefix", True),
                default_effect=args.effect,
            )
            if mode["line_ref"]
            else {}
        )
        for seg, i in zip(segments, ids):
            if i in refs:
                seg["ref_audio"], seg["ref_text"] = refs[i]
                # The window, optional cut, and fingerprint of the voice audio.
                settings[i]["line_ref"] = pathlib.Path(refs[i][0]).stem.split("_", 1)[1]
        if not self.american:
            for seg, i, line in zip(segments, ids, self.lines):
                settings[i].update(reference_settings(line, mode, refs.get(i)))
                if selected := settings[i].get("fallback_voice"):
                    seed = settings[i].get("seed")
                    seg["profile_id"] = profile(selected, seed)
                    if seed is not None:
                        settings[i]["seed_profile"] = seg["profile_id"]
        return refs

    def _fill(self, segments, ids, settings, refs, voices):
        """Re-time takes that stop well short of the actor or run past them:
        render them at the speed that lands their end on the actor's last sound.
        With predict_speed, a line with no take yet starts at the speed its
        predicted length (take_length, or indextts_length) asks for, and every
        correction follows at_speed rather than assuming length changes in
        proportion to speed. IndexTTS's duration factor is exact: it does.
        An OmniVoice take nobody has measured also starts fast enough to stay in its
        room if it runs as long as estimates have been wrong, or as long as a quiet
        reference can make it (guard_speed), whether or not the actor's end is
        known: a first render that overflows on one line publishes nothing. The
        passes after it re-time the take as measured."""
        mode, american, rendered = self.mode, self.american, self.rendered
        power = 1 / SPEED_EXPONENT if mode["predict_speed"] and not american else 1.0
        rows = zip(segments, ids, self.ends, self.lines, self.spans)
        total = part_length(self.job_id)
        for k, (seg, i, end, line, span) in enumerate(rows):
            prev, quiet = rendered.get(i, {}).get("speed"), None
            speed, wav = prev, self.engine_take(i)
            compatible = reference_signature(rendered.get(i, {})) == reference_signature(settings[i])
            length = speech_length(wav) if wav.exists() and compatible else None
            measured = length is not None
            if not compatible:
                prev, speed = None, None
            if length is None and end and mode["predict_speed"] and american:
                length, prev, speed = indextts_length(voicecast.spoken_text(line), span[1] - span[0]), None, None
            elif (
                length is None
                and mode["predict_speed"]
                and not american
                and (i in refs or "clips" in voices[line["voice"]])
            ):
                selected = fallback_voice(line, mode)
                ref = refs.get(i) or (voice_wav(selected), voices[selected].get("ref_text", ""))
                # The prediction is at natural pace, whatever speed a lost take had.
                words = voicecast.spoken_text(line)
                length, prev, speed = take_length(*ref, words, lang=self.tgt), None, None
                quiet = take_length(*ref, words, lang=self.tgt, gain=True)
            if end and length and abs(length - end) > FILL_TOL:
                speed = pacing.fill_speed(length, end, prev, power=power, measured=measured)
            if length and not measured and mode["predict_speed"] and not american and "speed" not in line:
                guard = guard_speed(length, room(self.lines, k, self.args.overflow, total), quiet=quiet)
                if guard and guard > (speed or 1.0):
                    speed = guard
            fresh = self.pending_rerolls and i in self.reroll
            refit = self.fresh_paces.get(i) if fresh else None if measured else self.first_paces.get(i)
            if refit and refit > (speed or 1.0):
                speed = refit
            if speed and abs(speed - 1) >= 0.01:
                seg["speed"] = settings[i]["speed"] = round(speed, 2)

    def _stuck(self, first, ids, settings):
        """A take that overflows its room at fill's fastest speed can't be re-timed:
        give it a fresh take instead (takes of one line differ by a few tenths)."""
        if not self.mode["fill"] or first:
            return set()
        return {
            ids[row["i"]]
            for row in lengths.fit_rows(self.args.name, self.args.overflow)
            if row["flag"] == "OVER"
            and "speed" not in self.lines[row["i"]]
            and self.rendered.get(ids[row["i"]], {}).get("speed")
            == settings[ids[row["i"]]].get("speed")
            == FILL_SPEED[1]
        }

    def _seed(self, first, segments, ids, settings, stuck):
        """Seeded takes (IndexTTS): fill re-times a line without changing its performance
        (its duration factor stretches the same take); only a re-roll draws a new one."""
        for seg, i in zip(segments, ids):
            seed = self.rendered.get(i, {}).get("seed")
            if (first and i in self.reroll) or i in stuck:
                seed = secrets.randbelow(2**31)
            elif seed is None:
                seed = int(i[1:], 16) % 2**31
            seg["seed"] = settings[i]["seed"] = seed

    def _to_synthesize(self, first, ids, settings, stuck):
        """Missing clips, clips made with other settings, or queued re-rolls;
        an empty list re-mixes cached speech without synthesizing anything."""
        regen = [
            i
            for i in ids
            if not core.take_wav(self.job_id, i, self.tgt).exists()
            or (first and i in self.reroll)
            or i in stuck
            or self.rendered.get(i, {"steps": 16, "effect": "broadcast", "instruct": ""}) != settings[i]
        ]
        if self.only is not None:
            permitted = {ids[i] for i in self.only}
            regen = [i for i in regen if i in permitted]
            if first and self.explicit_seed is not None:
                regen = [i for i in ids if i in permitted]
        return regen
