"""Round-trip QA: transcribe a dubbed MP4 in its language and line it up with the script.

Usage: scripts/qa.py <name> [tag] [--retry-missing]
"""

import argparse
import json
import pathlib
import subprocess
import sys
import tempfile

import soundfile as sf

from core import langs, out_dir, part_dir, whisper_setup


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


def in_window(word, line):
    return line["start"] - 0.1 <= word.start < line["end"] + 0.3


def review(model, wav, lines, tgt, retry_missing=False):
    heard = []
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
            if retry_missing and not got:
                print(f"{'':26s} crop: {hear_crop(model, audio, line, tgt)}")
    stray = [w for w in heard if not any(in_window(w, line) for line in lines)]
    if stray:
        print("outside script windows:", " ".join(f"{w.word.strip()}@{w.start:.1f}" for w in stray))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("name")
    ap.add_argument("tag", nargs="?")
    ap.add_argument("--retry-missing", action="store_true", help="also hear empty windows without voice detection")
    args = ap.parse_args()
    whisper_setup()
    from whisper_safe import WhisperModel, hold_gpu_for_whisper

    name = args.name
    tag = f".{args.tag}" if args.tag else ""
    doc = json.loads((part_dir(name) / "segments.json").read_text(encoding="utf-8"))
    tgt = langs(name)[1]
    mp4 = out_dir(doc) / f"{name}.{tgt}{tag}.mp4"
    script = json.loads((part_dir(name) / "script.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        wav = pathlib.Path(tmp) / "mix.wav"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(mp4), "-ac", "1", "-ar", "16000", str(wav)], check=True
        )
        hold_gpu_for_whisper()
        model = WhisperModel("Systran/faster-whisper-large-v3", device="auto", compute_type="default")
        review(model, wav, script["lines"], tgt, args.retry_missing)


if __name__ == "__main__":
    main()
