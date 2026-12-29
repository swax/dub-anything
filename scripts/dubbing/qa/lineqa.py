"""Transcribe every rendered line on its own and flag the ones that don't match.

Usage: scripts/qa.py lines <name> [<name> ...] [--all] [--reroll]   (after `dub.py generate`)

Full-mix QA (qa.py transcribe) hides problems that show up clearly per line:
  - extra words before the first expected one, or after a complete English
    or Spanish line. Listen for leakage from the voice reference.
  - dropped or changed words (fast lists), and flipped meanings ("can" heard
    as "can't": any change in negation is flagged, and so is a number heard as
    another, which a long line otherwise hides)
  - words a voice can't say, and silent takes
  - a take that says it right in somebody else's voice, by its pitch (take_pitch.py).
    After two such takes from the actor's own line, the next is made from the voice's
    clips, if that fits: a short or muttered line is often too little to copy a voice from
Takes are heard in the part's target language and compared as its module in
languages/ says (compare). Both sides are normalized first, so digits and
spelling don't count as failures: English and Spanish word by word (numbers
spelled out, contractions expanded, "Dr." = "doctor", compounds joined; Spanish
without accents, as Whisper writes "esta" or "está"), Japanese by its reading in
kana (languages/kana.py: kanji or kana, katakana or hiragana, digits or kanji
numerals), where a take with English in it (the actor's original leaking from
the per-line reference) is flagged too.
--reroll writes the flagged lines to <part>/reroll.json;
the next `dub.py generate` gives them fresh takes. That fixes random glitches,
but a word a voice can't say needs rewording. A fresh take can also come out
worse, so each take a re-roll replaces is kept (<part>/takes/), and the
next check puts the best one back if the new take transcribes worse, or says it
as well further from the actor's pitch; the next `generate` then re-mixes it
without synthesizing anything.
What Whisper heard in each take is kept by the take's hash (<part>/heard.json),
so a check after a round of fresh takes only listens to the takes that changed;
with none changed, Whisper isn't even loaded. On the CPU it listens in int8 (Ear),
and those hearings are kept apart from float32's and the GPU's.
In the "american" voice most flags come from the conversion, not from IndexTTS:
when IndexTTS's own take of a flagged line says it right, the line is queued to
be converted again (conversion is random too), keeping the take; after
RECONVERTS failed tries the take is re-rolled instead.
"""

import argparse
import hashlib
import json
import shutil
import time

import soundfile as sf

from dubbing.core import (
    bulk_of,
    langs,
    load_json,
    part_dir,
    report_result,
    save_json,
    take_wav,
    whisper_setup,
)
from dubbing.fileops import take_fingerprint as file_sha
from dubbing.languages import LANGUAGES
from dubbing.casting.references import off_pitch_file
from dubbing.casting.voicecast import line_id, load_voices
from dubbing.qa import take_pitch
from dubbing.rendering import lengths

whisper_setup()
from dubbing.audio.whisper_safe import WhisperModel, hold_gpu_for_whisper, whisper_on_gpu  # noqa: E402


def rank(take):
    """Orders a line's takes, the best highest: the right words first, then the actor's
    pitch, then the closer match. Among those with wrong words, the closer match first."""
    said = not take["notes"]
    return said, 0 if said else take["ratio"], -take["off"], take["ratio"]


def comparable_settings(settings):
    """A seeded private profile changes performance, not reference or render policy."""
    return {**{k: v for k, v in settings.items() if k != "seed_profile"}, "speed": None, "seed": None}


class Ear:
    """Whisper, loaded (and the GPU waited for) only when a take hasn't been heard before.
    On the CPU (an AMD GPU, a Mac) in int8: CTranslate2 would turn large-v3's float16
    into float32 there, which heard a part's takes 1.4-1.6x as slowly, flagging the same."""

    MODEL = "Systran/faster-whisper-large-v3"

    def __init__(self):
        self.model = None
        self.compute_type = "default" if whisper_on_gpu() else "int8"
        # heard.json keys a hearing by this: one in int8 isn't reused for float32's, or back.
        self.tag = self.MODEL.rsplit("-", 1)[-1] + ("" if self.compute_type == "default" else f"-{self.compute_type}")
        self.load_s = self.hear_s = 0.0  # waiting for the GPU and loading; listening

    def __call__(self, wav, lang):
        if self.model is None:
            t = time.time()
            hold_gpu_for_whisper()
            self.model = WhisperModel(self.MODEL, device="auto", compute_type=self.compute_type)
            self.load_s += time.time() - t
        t = time.time()
        got = hear(self.model, wav, lang)
        self.hear_s += time.time() - t
        return got


RECONVERTS = 2  # conversions of one IndexTTS take tried again before it gets a fresh take
# Takes of a flagged line that fail QA before it stops being re-rolled (0: re-roll
# every round). On two films the first fresh take cleared most real glitches and
# later rounds almost none (docs/research/quality.md#finding-22).
SETTLE_TAKES = 2
# The same for a take that says its line, in the wrong pitch: one fresh take mended 17 of 22.
PITCH_TAKES = 3


def rolls_key(lid, settings):
    """A line and the way its takes are made (a seed or speed only tells two rolls apart)."""
    sig = json.dumps(comparable_settings(settings), sort_keys=True)
    return f"{lid}:{hashlib.sha1(sig.encode()).hexdigest()[:8]}"


def next_step(said, own, failed, engine_got, clips_overflow):
    """What a flagged line gets next, and what the report says of it:
    "reconvert"  the same take, converted to the actor's voice again
    "fresh"      another take made the same way
    "clips"      another take, made from the voice's clips instead of the actor's own line
    "settled"    nothing: it stays flagged for the report and the director

    Two failed takes mean a word the voice can't say or a name Whisper doesn't know, which
    further rolls rarely change. A wrong pitch is more often chance, and gets one more: from
    the voice's clips, when the actor's own line gave two of them and a take at the clips'
    pace can fit its room.

    said: the take has the right words, so its pitch is what's wrong. own: it was made from
    the actor's own line. failed: the takes made this way that failed, this one included.
    engine_got: what the engine's own take says, if that is right and can be converted again,
    else None. clips_overflow(): whether a take from the clips would run past its room."""
    if engine_got is not None:
        return "reconvert", f"IndexTTS's take is fine ({engine_got!r}): converting it again"
    if said and own and failed >= SETTLE_TAKES:
        if clips_overflow():
            return "settled", (
                f"failed on {failed} takes from the actor's line, and one from the voice's clips would run "
                "past its room: not re-rolled (shorten it, or leave it to the ear)"
            )
        return "clips", f"failed on {failed} takes from the actor's line: the next is from the voice's clips"
    if SETTLE_TAKES and failed >= (PITCH_TAKES if said else SETTLE_TAKES):
        advice = "look at its reference" if said else "reword it"
        return "settled", f"failed on {failed} takes: not re-rolled ({advice}, or leave it to the ear)"
    return "fresh", None


class PartCheck:
    """A part's takes held against its script, and the records of the takes it had before."""

    def __init__(self, name, ear):
        self.ear, self.work = ear, part_dir(name)
        self.job = load_json(self.work / "segments.json")["job_id"]
        self.tgt = langs(name)[1]
        self.script = load_json(self.work / "script.json")
        self.lines = self.script["lines"]
        self.voices = load_voices()
        self.actors = take_pitch.Actors(name, self.lines)
        # What Whisper heard in each take, by the take's hash: the same audio is heard the
        # same way, so only new takes need listening to (a round re-rolls a few lines).
        self.heard = load_json(self.work / "heard.json", {})
        self.tag = getattr(ear, "tag", Ear.MODEL.rsplit("-", 1)[-1])
        self.new = 0
        self.rendered = load_json(self.work / "rendered.json", {})
        self.converted = load_json(self.work / "converted.json", {})  # "american": the take is a converted copy
        # Takes re-rolled before, so a worse roll never replaces a better one: before a
        # flagged line is re-rolled its take is kept in takes/, with the settings it was
        # made with, and the best of them is put back if the fresh take is worse.
        self.takes = bulk_of(self.work) / "takes"
        self.kept = load_json(self.takes / "kept.json", {})
        self.rolls = load_json(self.takes / "rolls.json", {})  # fresh takes each flagged line has had (rolls_key)
        self.off_pitch = load_json(off_pitch_file(self.work), {})
        self.given_up = len(self.off_pitch)
        self.restored = 0

    def files(self, lid):
        """A line's take, and the engine's own one beside it when the take is a converted copy."""
        return take_wav(self.job, lid, self.tgt), take_wav(self.job, lid, self.tgt, "src")

    def listen(self, wav):
        """What Whisper hears in a take, and the take's hash."""
        sha = file_sha(wav)
        key = f"{self.tag}:{self.tgt}:{sha}"
        if key not in self.heard:
            self.heard[key] = self.ear(wav, self.tgt)
            self.new += 1
        return self.heard[key], sha

    def score(self, i, wav, got):
        """How a take that was heard as `got` compares with its line and its actor."""
        notes, ratio = LANGUAGES[self.tgt].compare(self.lines[i]["text"], got)
        off, pitch = self.actors.off(i, wav)  # semitones, when it's too far from the actor's pitch
        return {"notes": notes, "ratio": round(ratio, 3), "off": off, "pitch": pitch}

    def take(self, i, lid):
        """The take a line has now: what is heard in it, its score and how it was made."""
        wav, _ = self.files(lid)
        got, sha = self.listen(wav)
        return {**self.score(i, wav, got), "got": got, "sha": sha, "settings": self.rendered.get(lid, {})}

    def put_back(self, i, lid, take):
        """Put the best take kept of a line back if it beats the one there now. Returns the one that stands."""
        # Only takes made the same way count (a moved window re-renders the line anyway);
        # a seed only tells two rolls apart.
        way = comparable_settings(take["settings"])
        kept = [k for k in self.kept.get(lid, []) if k["sha"] != take["sha"]]
        earlier = [k for k in kept if comparable_settings(k["settings"]) == way]
        # Stored scores predate later language-normalization fixes. Compare all
        # candidates with today's rules before choosing or restoring a take.
        for k in earlier:
            k.update(self.score(i, self.takes / k["file"], k["got"]))
        best = max(earlier, key=rank, default=None)
        if not best or rank(best) <= rank(take):
            return take
        wav, src = self.files(lid)
        shutil.copy2(self.takes / best["file"], wav)
        if best.get("src"):
            shutil.copy2(self.takes / best["src"], src)
            self.converted[lid] = file_sha(wav)
        self.rendered[lid] = best["settings"]
        self.restored += 1
        print(
            f"L{i:02d} {self.lines[i]['start']:7.2f} put back an earlier take (match {best['ratio']:.2f} "
            f"over {take['ratio']:.2f}: {best['got']!r})" + (f"; the fresh one: {take['pitch']}" if take["off"] else "")
        )
        return best

    def keep(self, lid, take):
        """Keep a flagged take before a fresh one replaces it. Returns its entry in kept.json."""
        kept = self.kept.setdefault(lid, [])
        for k in kept:
            if k["sha"] == take["sha"]:
                return k
        wav, src = self.files(lid)
        self.takes.mkdir(parents=True, exist_ok=True)
        take["file"] = f"{lid}_{len(kept)}.wav"
        shutil.copy2(wav, self.takes / take["file"])
        if lid in self.converted and src.exists():
            take["src"] = f"{lid}_{len(kept)}.src.wav"
            shutil.copy2(src, self.takes / take["src"])
        kept.append(take)
        return take

    def engine_got(self, i, lid, take):
        """What the engine's own take of a garbled conversion says, if that is right and
        it hasn't been converted again RECONVERTS times, else None."""
        src, seed = self.files(lid)[1], take["settings"].get("seed")
        tries = sum(k.get("reconverted", 0) for k in self.kept.get(lid, []) if k["settings"].get("seed") == seed)
        if not take["notes"] or lid not in self.converted or not src.exists() or tries >= RECONVERTS:
            return None
        got, _ = self.listen(src)
        return None if LANGUAGES[self.tgt].compare(self.lines[i]["text"], got)[0] else got

    def queue(self, i, lid, take):
        """Decide a flagged line's next_step and record it. Returns the step and its note."""
        engine_got = self.engine_got(i, lid, take)
        entry = self.keep(lid, take)
        rkey, own = rolls_key(lid, take["settings"]), take["settings"].get("line_ref")
        step, note = next_step(
            said=not take["notes"],
            own=own,
            failed=1 + self.rolls.get(rkey, 0),
            engine_got=engine_got,
            clips_overflow=lambda: lengths.clips_overflow(
                self.lines, i, self.script.get("render", {}), self.voices, self.job, self.tgt
            ),
        )
        if step == "reconvert":
            entry["reconverted"] = entry.get("reconverted", 0) + 1
        elif step == "fresh":
            self.rolls[rkey] = self.rolls.get(rkey, 0) + 1
        elif step == "clips":
            self.off_pitch[own] = take["pitch"]
        return step, note

    def save(self):
        save_json(self.work / "heard.json", self.heard)
        if self.kept:
            save_json(self.takes / "kept.json", self.kept)
        if self.rolls:
            save_json(self.takes / "rolls.json", self.rolls)
        if len(self.off_pitch) > self.given_up:
            off_pitch_file(self.work).parent.mkdir(parents=True, exist_ok=True)
            save_json(off_pitch_file(self.work), self.off_pitch)
        if self.restored:
            save_json(self.work / "rendered.json", self.rendered)
            if self.converted:
                save_json(self.work / "converted.json", self.converted)


def check(name, ear, show_all, reroll):
    """Check every take of a part; with `reroll`, queue the flagged lines for the next generate."""
    part = PartCheck(name, ear)
    flagged = []
    for i, line in enumerate(part.lines):
        lid = line_id(line, part.voices)
        wav, _ = part.files(lid)
        if not wav.exists():
            print(f"L{i:02d} {line['start']:7.2f}  (not rendered)  {line['text']}")
            continue
        take = part.put_back(i, lid, part.take(i, lid))
        notes = take["notes"] + ([f"pitch: {take['pitch']}"] if take["off"] else [])
        if notes:
            flag = {"id": lid, "start": line["start"], "text": line["text"], "got": take["got"]}
            if take["off"]:
                flag["pitch"] = take["pitch"]
            if reroll:
                step, note = part.queue(i, lid, take)
                if step in ("reconvert", "settled"):
                    flag[step] = True
                if note:
                    notes.append(note)
            flagged.append(flag)
        if notes or show_all:
            dur = sf.info(wav).duration
            print(
                f"L{i:02d} {line['start']:7.2f} {line['voice']:10s} {dur:4.2f}s  {'; '.join(notes) or 'ok'}\n"
                f"      want: {line['text']}\n      got:  {take['got']}"
            )
    timing = (
        f" in {ear.hear_s:.0f} s, after {ear.load_s:.0f} s waiting for the GPU and loading"
        if part.new and hasattr(ear, "hear_s")
        else ""
    )
    print(
        f"{len(flagged)} of {len(part.lines)} lines flagged "
        f"({part.new} takes heard{timing}, the rest as in earlier checks)"
    )
    part.save()
    if part.restored:
        print(f"put back {part.restored} earlier takes: the next `scripts/dub.py generate {name}` re-mixes them")
    if reroll and flagged:
        queue_rerolls(name, flagged)
    # Takes put back are only mixed in by the next generate: the runner re-mixes on "restored".
    return {"flagged": len(flagged), "restored": part.restored}


def queue_rerolls(name, flagged):
    """Write the flagged lines to reroll.json. Settled ones are listed too (for the
    report) but get no fresh take."""
    save_json(part_dir(name) / "reroll.json", flagged)
    again = sum(1 for f in flagged if f.get("reconvert"))
    settled = sum(1 for f in flagged if f.get("settled"))
    what = [
        f"{n} {kind}"
        for n, kind in ((len(flagged) - again - settled, "for fresh takes"), (again, "to be converted again"))
        if n
    ]
    if what:
        print(
            f"queued {' and '.join(what)} on the next `scripts/dub.py generate {name}` "
            f"(their current takes are kept, and put back if the new ones are worse)"
        )
    if settled:
        print(f"{settled} settled: not re-rolled")


def hear(model, wav, lang="en"):
    segs, _ = model.transcribe(str(wav), language=lang, beam_size=5, vad_filter=False, condition_on_previous_text=False)
    return LANGUAGES[lang].JOIN.join(s.text.strip() for s in segs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="+", metavar="name", help="one or more rendered parts (Whisper loads once)")
    ap.add_argument("--all", action="store_true", help="print every line, not just flagged ones")
    ap.add_argument("--reroll", action="store_true", help="queue flagged lines for fresh takes")
    args = ap.parse_args()
    ear = Ear()
    summary = {}
    for name in args.names:
        if len(args.names) > 1:
            print(f"=== {name}")
        summary[name] = check(name, ear, args.all, args.reroll)
    report_result(parts=summary)
