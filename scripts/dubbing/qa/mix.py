"""Round-trip QA: transcribe a dubbed MP4 in its language and line it up with the script.

Usage: scripts/qa.py transcribe <name> [tag] [--retry-missing] [--save]

--save also keeps the hearings in <part>/mix.json with the hash of the mix they
are of, for qa.py hearings. qa.py watch runs this on each part as it becomes final.
"""

import argparse
import pathlib
import re
import subprocess
import sys
import tempfile

import soundfile as sf

from dubbing.core import langs, load_json, out_dir, part_dir, save_json, segments_of, whisper_setup
from dubbing.fileops import file_sha256
from dubbing.languages import LANGUAGES


def hear_crop(model, audio, line, tgt):
    """A separate hearing with a little context. Never prompt with the expected words."""
    rate = audio.samplerate
    lo = max(0, round((line["start"] - 0.2) * rate))
    hi = min(len(audio), round((line["end"] + 0.3) * rate))
    if hi <= lo:
        return ""
    audio.seek(lo)
    segs, _ = model.transcribe(
        audio.read(hi - lo, dtype="float32"),
        language=tgt,
        beam_size=5,
        vad_filter=False,
        condition_on_previous_text=False,
    )
    return "".join(s.text for s in segs).strip()


def mix_file(name, tag=""):
    """The finished MP4 of a part."""
    return out_dir(segments_of(name)) / f"{name}.{langs(name)[1]}{tag}.mp4"


def saved_hearing(name, mix_sha256):
    """The rows --save kept for this very mix, or None."""
    saved = load_json(part_dir(name) / "mix.json", {})
    return saved["lines"] if saved.get("mix_sha256") == mix_sha256 else None


def tokens(text):
    """A text's words in small letters. Kana and Chinese characters, which aren't spaced, one by one."""
    return re.findall(r"[\u3040-\u30ff\u3400-\u9fff]|[^\W_\u3040-\u30ff\u3400-\u9fff]+", text.lower())


NEAR = 1.5  # s a word may be stamped before or after the line it belongs to
RUN = 0.2  # what a match following another in its line is worth beside the match itself


def by_line(lines, words):
    """What was heard of each line, from the whole mix's words in order (with .start, .end and .word).

    Whisper often stamps a sentence's first word early, inside the line before it. So the
    script and the hearing are laid along each other in order, and each word goes to the line
    that says it. One no line says goes to the nearest line between its neighbours'."""
    order = sorted(range(len(lines)), key=lambda i: lines[i]["start"])
    # A word stamped too early still ends where it was said.
    at = [max((w.start + w.end) / 2, w.end - 0.3) for w in words]

    def apart(i, n):
        return max(lines[i]["start"] - at[n], at[n] - lines[i]["end"], 0)

    said = [(token, i) for i in order for token in tokens(lines[i]["text"])]
    heard = [(token, n) for n, w in enumerate(words) for token in tokens(w.word)]
    # best[a][b]: the most of said[a:] and heard[b:] that can be matched. pair[a][b]: the same with a
    # and b matched, and whether that goes straight on to the next of both.
    best = [[0] * (len(heard) + 1) for _ in range(len(said) + 1)]
    pair = [[(0, False)] * (len(heard) + 1) for _ in range(len(said) + 1)]
    for a in range(len(said) - 1, -1, -1):
        token, i = said[a]
        goes_on = a + 1 < len(said) and said[a + 1][1] == i
        for b in range(len(heard) - 1, -1, -1):
            if heard[b][0] == token:
                far, after = apart(i, heard[b][1]), pair[a + 1][b + 1][0]
                run = after + RUN if goes_on and after else 0
                # Far from its line a word counts only when the next one follows it: Whisper
                # stamped it with the sentence before.
                rest = best[a + 1][b + 1] if far <= NEAR else 0
                if run or far <= NEAR:
                    pair[a][b] = 1 - 0.1 * min(far / NEAR, 1) + max(run, rest), run >= rest and run > 0
            best[a][b] = max(best[a + 1][b], best[a][b + 1], pair[a][b][0])
    owner, a, b, run = {}, 0, 0, False
    while a < len(said) and b < len(heard):
        if run or (pair[a][b][0] and pair[a][b][0] == best[a][b]):
            owner.setdefault(heard[b][1], said[a][1])
            run = pair[a][b][1]
            a, b = a + 1, b + 1
        elif best[a + 1][b] >= best[a][b + 1]:
            a += 1
        else:
            b += 1

    place = {i: p for p, i in enumerate(order)}
    out, last = [""] * len(lines), 0
    for n, w in enumerate(words):
        if (i := owner.get(n)) is None:
            following = next((place[owner[m]] for m in range(n + 1, len(words)) if m in owner), len(order) - 1)
            i = min(order[last : following + 1], key=lambda i: apart(i, n), default=None)
            if i is None or apart(i, n) > NEAR:
                continue
        last = place[i]
        out[i] += w.word
    return [text.strip() for text in out]


def differs(tgt, text, heard):
    """Whether a line sounds different in the mix. A window's edges take in a neighbour's
    words, so a line heard whole is fine whatever is around it, and extra words at the ends say nothing."""
    space = LANGUAGES[tgt].JOIN  # where words are spaced they match whole: "can" isn't heard in "can't"

    def letters(s):
        words = ("".join(c for c in word if c.isalnum()) for word in s.lower().split())
        return space.join(["", *filter(None, words), ""])

    if letters(text).strip() and letters(text) in letters(heard):
        return False
    notes, _ = LANGUAGES[tgt].compare(text, heard)
    return any(not note.startswith(("leading extra", "trailing extra")) for note in notes)


def review(model, wav, lines, tgt, retry_missing=False):
    """Print what was heard of each line beside it. Returns that as rows, in script order."""
    heard, rows = [], []
    for lang in (tgt, None):
        segs, info = model.transcribe(
            str(wav),
            language=lang,
            beam_size=5,
            vad_filter=True,
            word_timestamps=True,
            condition_on_previous_text=False,
        )
        if lang == tgt:
            heard = [w for s in segs for w in s.words]
        else:  # the language alone: reading the segments would transcribe it all again
            print(f"auto-detected language: {info.language} ({info.language_probability:.2f})")

    with sf.SoundFile(wav) as audio:
        for line, got in zip(lines, by_line(lines, heard)):
            print(
                f"{line['start']:6.2f}-{line['end']:6.2f} {line['voice']:9s} want: {line['text']}\n{'':26s} got:  {got}"
            )
            row = {"start": line["start"], "end": line["end"], "text": line["text"], "got": got}
            if retry_missing and differs(tgt, line["text"], got):
                row["crop"] = hear_crop(model, audio, line, tgt)
                print(f"{'':26s} crop: {row['crop']}")
            rows.append(row)
    return rows


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("name")
    ap.add_argument("tag", nargs="?")
    ap.add_argument("--retry-missing", action="store_true", help="hear each line that differs again, by itself")
    ap.add_argument("--save", action="store_true", help="keep the hearings in <part>/mix.json")
    args = ap.parse_args()
    if args.save and args.tag:
        ap.error("--save keeps the hearings of the part's own mix, not of a tagged one")
    whisper_setup()
    from dubbing.audio.whisper_safe import WhisperModel, hold_gpu_for_whisper, qa_compute_type

    name = args.name
    tag = f".{args.tag}" if args.tag else ""
    tgt = langs(name)[1]
    mp4 = mix_file(name, tag)
    script = load_json(part_dir(name) / "script.json")
    with tempfile.TemporaryDirectory() as tmp:
        wav = pathlib.Path(tmp) / "mix.wav"
        sha = file_sha256(mp4) if args.save else None
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(mp4), "-ac", "1", "-ar", "16000", str(wav)], check=True
        )
        hold_gpu_for_whisper()
        model = WhisperModel("Systran/faster-whisper-large-v3", device="auto", compute_type=qa_compute_type())
        rows = review(model, wav, script["lines"], tgt, args.retry_missing)
    if args.save:
        if file_sha256(mp4) != sha:
            raise SystemExit(f"{name}: the mix was rendered again while it was heard; nothing saved, run this again")
        save_json(part_dir(name) / "mix.json", {"mix_sha256": sha, "lines": rows})
