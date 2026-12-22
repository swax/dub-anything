"""Round-trip QA: transcribe a dubbed MP4 in its language and line it up with the script.

Usage: scripts/qa.py <name> [tag] [--retry-missing] [--save]

--save also keeps the hearings in <part>/mix.json with the hash of the mix they
are of, for hearings.py. mix_watch.py runs this on each part as it becomes final.
"""

import argparse
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile

import soundfile as sf

from core import langs, load_json, out_dir, part_dir, save_json, segments_of, whisper_setup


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


def file_sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def mix_file(name, tag=""):
    """The finished MP4 of a part."""
    return out_dir(segments_of(name)) / f"{name}.{langs(name)[1]}{tag}.mp4"


def saved_hearing(name, mix_sha256):
    """The rows --save kept for this very mix, or None."""
    saved = load_json(part_dir(name) / "mix.json", {})
    return saved["lines"] if saved.get("mix_sha256") == mix_sha256 else None


def in_window(word, line):
    return line["start"] - 0.1 <= word.start < line["end"] + 0.3


def review(model, wav, lines, tgt, retry_missing=False):
    """Print each window's hearing beside its line. Returns them as rows, in script order."""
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
        words = [w for s in segs for w in s.words]
        if lang == tgt:
            heard = words
        else:
            print(f"auto-detected language: {info.language} ({info.language_probability:.2f})")

    with sf.SoundFile(wav) as audio:
        for line in lines:
            got = "".join(w.word for w in heard if in_window(w, line)).strip()
            print(
                f"{line['start']:6.2f}-{line['end']:6.2f} {line['voice']:9s} want: {line['text']}\n{'':26s} got:  {got}"
            )
            row = {"start": line["start"], "end": line["end"], "text": line["text"], "got": got}
            if retry_missing and not got:
                row["crop"] = hear_crop(model, audio, line, tgt)
                print(f"{'':26s} crop: {row['crop']}")
            rows.append(row)
    stray = [w for w in heard if not any(in_window(w, line) for line in lines)]
    if stray:
        print("outside script windows:", " ".join(f"{w.word.strip()}@{w.start:.1f}" for w in stray))
    return rows


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("name")
    ap.add_argument("tag", nargs="?")
    ap.add_argument("--retry-missing", action="store_true", help="also hear empty windows without voice detection")
    ap.add_argument("--save", action="store_true", help="keep the hearings in <part>/mix.json")
    args = ap.parse_args()
    if args.save and args.tag:
        ap.error("--save keeps the hearings of the part's own mix, not of a tagged one")
    whisper_setup()
    from whisper_safe import WhisperModel, hold_gpu_for_whisper

    name = args.name
    tag = f".{args.tag}" if args.tag else ""
    tgt = langs(name)[1]
    mp4 = mix_file(name, tag)
    script = json.loads((part_dir(name) / "script.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        wav = pathlib.Path(tmp) / "mix.wav"
        sha = file_sha256(mp4) if args.save else None
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(mp4), "-ac", "1", "-ar", "16000", str(wav)], check=True
        )
        hold_gpu_for_whisper()
        model = WhisperModel("Systran/faster-whisper-large-v3", device="auto", compute_type="default")
        rows = review(model, wav, script["lines"], tgt, args.retry_missing)
    if args.save:
        if file_sha256(mp4) != sha:
            raise SystemExit(f"{name}: the mix was rendered again while it was heard; nothing saved, run this again")
        save_json(part_dir(name) / "mix.json", {"mix_sha256": sha, "lines": rows})


if __name__ == "__main__":
    main()
