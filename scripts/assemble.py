"""Package dubbed clips as one video: dub + original audio, subtitles in both languages.

Usage: scripts/assemble.py <stem> [--voice actor|american] [--parts 1-4] [--out FILE] [--sub FILE.srt:lang[:title]] ...

<stem> is a job or a split video (its parts.json from split.py: core.split_dir) or a
single prepped clip. --voice american assembles the parts' American renders
(<part>.us, see core.voice_part). The result has:
  - the source video (stream-copied when starting at 0, so no seams at part cuts)
  - audio 1: the dub (default), audio 2: the original soundtrack
  - soft subtitles: the dub's text and the corrected original from script.json
    (its "lines" plus any caption-only "captions" left in the original audio),
    any text subtitle tracks already in the source, and any --sub files
    (timed to the source video)
plus sidecar .srt files named for their language (.en.srt, .ja.srt), and when
any part has "signs" (translations of text in the picture) or "subtitle_layout",
the styled track of the dub's language (.en.ass, or .ja.ass). With signs, it
also writes the signs alone, .signs.ass (see ass.py). The languages are the
parts' audio-prep or text-scan metadata, and the track names theirs (TITLES in languages/<code>.py).
Output defaults to the parts' `dubbed` folder.

Every subtitle track is timed for reading (subtitles.timed): a cue stays up
long enough to read and closes small gaps to the next, so text doesn't flash,
but never past the end of the video.

--subtitles is for a job that subtitles the video instead of dubbing it: no
audio is mixed and no video written, only the subtitle files beside
<stem>.subtitled.mkv (the name deliver.py is given): the .en.srt (the
translation, with the signs at the top of the picture, {\\an8}, for players that
read SRT alone), the transcript's .srt and, with signs or layout, the styled
.en.ass.
"""

import argparse
import json
import math
import pathlib
import re
import subprocess
import sys

import ass
import subtitles
from core import (
    split_dir,
    VOICE_LABEL,
    base_part,
    load_json,
    original_audio_language,
    out_dir,
    part_dir,
    report_result,
    said,
    srt_time,
    voice_part,
)
from languages import ISO3, LANGUAGES, PAIR, pair_of

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
TEXT_SUBS = {"subrip", "ass", "ssa", "mov_text", "webvtt", "text"}


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "format=duration:stream=index,codec_type,codec_name,width,height:stream_tags=language,title,handler_name",
                          "-of", "json", str(path)], capture_output=True, encoding="utf-8", check=True).stdout  # fmt: skip
    return json.loads(out)


def language_pair(parts):
    """Use audio metadata, or text-scan metadata when all parts keep their audio."""
    for filename in ("segments.json", "signs.json"):
        for part in parts:
            for name in (part["name"], base_part(part["name"])):
                doc = load_json(part_dir(name) / filename)
                if doc:
                    return pair_of(doc)
    return PAIR


def pick(parts, spec):
    if not spec:
        return parts
    a, _, b = spec.partition("-")
    return parts[int(a) - 1 : int(b or a)]


def write_srt(path, cues):
    with open(path, "w", encoding="utf-8") as f:
        for n, (a, b, text) in enumerate(cues, 1):
            f.write(f"{n}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n\n")


def offset_sign(sign, offset):
    """Move the sign and its observed motion into the assembled timeline."""
    shifted = {**sign, "start": sign["start"] + offset, "end": sign["end"] + offset}
    if sign.get("seen"):
        shifted["seen"] = [t + offset for t in sign["seen"]]
    return shifted


def part_audio_chain(index, duration, script):
    """Mix optional, hand-selected room tone under a dub without altering the takes."""
    chain = f"[{index + 1}:a:0]atrim=duration={duration:.3f},asetpts=PTS-STARTPTS,apad=whole_dur={duration:.3f}"
    fills = script.get("room_tone", [])
    if not isinstance(fills, list):
        raise ValueError("room_tone must be a list")
    if not fills:
        return chain + f"[a{index}];"
    # Use an undubbed stretch of this very mix. Never loop a background
    # conversation or let an offset move the dialogue or the next part.
    labels = [f"room{index}_{i}" for i in range(len(fills))]
    chain += f",asplit={len(fills) + 1}[dry{index}]" + "".join(f"[{k}]" for k in labels) + ";"
    speech = script.get("lines", []) + script.get("captions", [])
    for label, fill in zip(labels, fills):
        if not isinstance(fill, dict):
            raise ValueError("each room_tone entry must be an object")
        values = [fill.get(k) for k in ("source_start", "start", "end", "gain_db")]
        if not all(type(v) in (int, float) and math.isfinite(v) for v in values):
            raise ValueError("room_tone needs finite source_start, start, end and gain_db")
        src, a, b, db = values
        length = b - a
        if not (0 <= a < b <= duration and length >= 0.1 and 0 <= src <= duration - length and db <= 0):
            raise ValueError("room_tone needs in-part windows of at least 0.1 s and nonpositive gain_db")
        if any(min(src + length, l["end"]) > max(src, l["start"]) for l in speech):
            raise ValueError("room_tone source overlaps dialogue or a caption")
        fade = min(0.16, length / 3)
        chain += (
            f"[{label}]atrim=start={src:.6f}:duration={length:.6f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:d={fade:.6f},afade=t=out:st={length - fade:.6f}:d={fade:.6f},"
            f"volume={db:.3f}dB,adelay={round(1000 * a)}:all=1[{label}wet];"
        )
    chain += f"[dry{index}]" + "".join(f"[{k}wet]" for k in labels)
    return chain + f"amix=inputs={len(fills) + 1}:duration=first:normalize=0[a{index}];"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stem")
    ap.add_argument(
        "--voice",
        choices=list(VOICE_LABEL),
        default="actor",
        help="which voice's renders to assemble (default: the actor's voice)",
    )
    ap.add_argument("--parts", help="range of split parts, e.g. 1-4 (default: all)")
    ap.add_argument("--out")
    ap.add_argument(
        "--quicktime-audio",
        action="store_true",
        help="tag English original audio as und to prefer the dub in QuickTime",
    )
    ap.add_argument(
        "--sub",
        action="append",
        default=[],
        help="extra subtitle file timed to the source video: FILE.srt:lang[:title]",
    )
    ap.add_argument(
        "--encoder", default="auto", help="video encoder when the range doesn't start at 0 (else stream copy)"
    )
    ap.add_argument(
        "--subtitles",
        action="store_true",
        help="a job that subtitles the video, not dubs it: write only the subtitle files",
    )
    args = ap.parse_args()

    manifest = split_dir(args.stem) / "parts.json"
    if manifest.exists():
        pj = load_json(manifest)
        source, parts = pathlib.Path(pj["video"]), pick(pj["parts"], args.parts)
    else:
        doc = load_json(part_dir(args.stem) / "segments.json")
        source = pathlib.Path(doc["video"])
        parts = [{"name": args.stem, "start": 0.0, "end": float(probe(source)["format"]["duration"])}]
    parts = [{**p, "name": voice_part(p["name"], args.voice)} for p in parts]
    t0, t1 = parts[0]["start"], parts[-1]["end"]
    src, tgt = language_pair(parts)

    dubs, dubbed, original, signs, subtitle_layout = [], [], [], [], []
    audio_chains = []
    for p in parts:
        # A part left as it is needs no prep: its own file stands in for the job's.
        doc = load_json(part_dir(p["name"]) / "segments.json") or {"video": p.get("file", source)}
        script = load_json(part_dir(p["name"]) / "script.json")
        if args.subtitles:
            if script is None:
                raise SystemExit(f"{p['name']}: no script.json yet")
        else:
            mp4 = out_dir(doc) / f"{p['name']}.{tgt}.mp4"
            if not mp4.exists() and script is not None and not script["lines"] and p.get("file"):
                # A part directed to stay as it is (commercials, credits): its original audio.
                print(f"  {p['name']}: no lines to dub, original audio")
                mp4 = pathlib.Path(p["file"])
            if not mp4.exists():
                raise SystemExit(f"{p['name']}: no dub yet ({mp4})")
            duration = p["end"] - p["start"]
            audio_chains.append(part_audio_chain(len(dubs), duration, script or {}))
            dubs.append((mp4, duration))
        off = p["start"] - t0
        # "captions": speech left in the original (another language already,
        # names, whispers) that still belongs in the subtitles.
        for line in sorted(script["lines"] + script.get("captions", []), key=lambda l: l["start"]):
            dubbed.append((line["start"] + off, line["end"] + off, LANGUAGES[tgt].subtitle(line["text"])))
            if said(line, src):
                original.append((line["start"] + off, line["end"] + off, LANGUAGES[src].subtitle(said(line, src))))
        signs += [offset_sign(s, off) for s in script.get("signs", [])]
        subtitle_layout += [
            {**s, "start": s["start"] + off, "end": s["end"] + off} for s in script.get("subtitle_layout", [])
        ]

    dubbed, original = subtitles.timed(dubbed, tgt, t1 - t0), subtitles.timed(original, src, t1 - t0)
    first_doc = load_json(part_dir(parts[0]["name"]) / "segments.json") or {"video": parts[0].get("file", source)}
    dest = out_dir(first_doc)
    suffix = f".p{args.parts}" if args.parts else ""
    variant = "" if args.voice == "actor" else f".{args.voice}"
    kind = "subtitled" if args.subtitles else "dubbed"
    out = (
        pathlib.Path(args.out)
        if args.out
        else dest
        / f"{args.stem}{'' if args.subtitles else variant}.{kind}{suffix}.{'mkv' if args.subtitles else 'mp4'}"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    subs = []
    for lang, cues in ((tgt, dubbed), (src, original)):
        if args.subtitles and lang == tgt:
            # Read alone, the .srt carries the signs too, at the top of the picture.
            cues = sorted(cues + [(s["start"], s["end"], "{\\an8}" + s["text"].replace("\\n", "\n")) for s in signs])
        if cues:
            srt = out.with_suffix(f".{lang}.srt")
            write_srt(srt, cues)
            subs.append((srt, ISO3[lang], LANGUAGES[lang].NATIVE, 0.0))
    styled = [out.with_suffix(f".{tgt}.ass"), out.with_suffix(".signs.ass")]
    if signs or subtitle_layout:
        video = next(s for s in probe(source)["streams"] if s["codec_type"] == "video")
        ass.write(styled[0], video["width"], video["height"], dubbed, signs, lang=tgt, subtitle_layout=subtitle_layout)
        if signs and not args.subtitles:  # the signs alone are for watching a dub with subtitles off
            ass.write(styled[1], video["width"], video["height"], (), signs, lang=tgt)
        else:
            styled[1].unlink(missing_ok=True)
        print(f"  styled subtitles: {', '.join(p.name for p in styled if p.exists())}")
    else:
        for path in styled:  # left from an earlier assembly whose signs/layout were removed
            path.unlink(missing_ok=True)
    if args.subtitles:
        for path, *_ in subs:
            print(f"  {path.name}")
        print(f"subtitles for {len(parts)} part(s), {t0:.2f}-{t1:.2f}s -> {out}")
        report_result(output=str(out))
        return
    for s in args.sub:
        m = re.match(r"^(.+\.(?:srt|ass|ssa|vtt))(?::([^:]+))?(?::(.+))?$", s, re.IGNORECASE)
        if not m:
            raise SystemExit(f"--sub {s}: expected FILE.srt:lang[:title]")
        path, lang, title = m.groups()
        lang3 = ISO3.get(lang or "und", lang or "und")
        native = LANGUAGES[lang].NATIVE if lang in LANGUAGES else ""
        subs.append((pathlib.Path(path), lang3, title or native, -t0))

    info = probe(source)
    src_subs = [s for s in info["streams"] if s["codec_type"] == "subtitle"]
    skipped = [s for s in src_subs if s["codec_name"] not in TEXT_SUBS]
    src_subs = [s for s in src_subs if s["codec_name"] in TEXT_SUBS]
    if skipped:
        print(f"  skipping {len(skipped)} image-based subtitle track(s) (MP4 can't hold them)")

    copy_video = t0 == 0
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{t0:.3f}", "-t", f"{t1 - t0:.3f}", "-i", str(source)]
    for mp4, _ in dubs:
        cmd += ["-i", str(mp4)]
    for path, _, _, shift in subs:
        cmd += (["-itsoffset", f"{shift:.3f}"] if shift else []) + ["-i", str(path)]
    chain = "".join(audio_chains)
    chain += "".join(f"[a{i}]" for i in range(len(dubs))) + f"concat=n={len(dubs)}:v=0:a=1[dub]"
    cmd += ["-filter_complex", chain, "-map", "0:v:0", "-map", "[dub]", "-map", "0:a:0"]
    for s in src_subs:
        cmd += ["-map", f"0:{s['index']}"]
    for k in range(len(subs)):
        cmd += ["-map", f"{1 + len(dubs) + k}:0"]
    encoder = args.encoder
    if encoder == "auto":
        if sys.platform == "darwin":
            vt = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=256x256:duration=0.1",
                                 "-c:v", "h264_videotoolbox", "-f", "null", "-"], capture_output=True)  # fmt: skip
            encoder = "h264_videotoolbox" if vt.returncode == 0 else "libx264"
        else:
            nvenc = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=256x256:duration=0.1",
                                    "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True)  # fmt: skip
            encoder = "h264_nvenc" if nvenc.returncode == 0 else "libx264"
    cmd += (
        ["-c:v", "copy"]
        if copy_video
        else ["-c:v", encoder, "-cq", "19"]
        if "nvenc" in encoder
        else ["-c:v", encoder, "-q:v", "65"]
        if "videotoolbox" in encoder
        else ["-c:v", encoder, "-crf", "18"]
    )
    cmd += [
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-c:s",
        "mov_text",
        "-t",
        f"{t1 - t0:.3f}",
        "-disposition:a:0",
        "default",
        "-disposition:a:1",
        "0",
    ]

    def label(spec, lang, title):
        # MP4 players show handler_name as the track name; title for everyone else.
        return [f"-metadata:s:{spec}", f"language={lang}"] + (
            [f"-metadata:s:{spec}", f"title={title}", f"-metadata:s:{spec}", f"handler_name={title}"] if title else []
        )

    orig_lang = original_audio_language(ISO3[src], src, args.quicktime_audio)
    cmd += label("a:0", ISO3[tgt], LANGUAGES[tgt].TITLES["dub"][args.voice]) + label(
        "a:1", orig_lang, LANGUAGES[src].TITLES["original"]
    )
    sub_meta = [
        ((s.get("tags") or {}).get("language", "und"), (s.get("tags") or {}).get("title", "")) for s in src_subs
    ]
    sub_meta += [(lang, title) for _, lang, title, _ in subs]
    for k, (lang, title) in enumerate(sub_meta):
        cmd += label(f"s:{k}", lang, title) + [f"-disposition:s:{k}", "0"]
    cmd += ["-movflags", "+faststart", str(out)]

    print(f"assemble {len(parts)} part(s), {t0:.2f}-{t1:.2f}s -> {out}")
    subprocess.run(cmd, check=True)
    info = probe(out)
    for s in info["streams"]:
        tags = s.get("tags") or {}
        name = tags.get("title") or tags.get("handler_name", "")
        print(f"  #{s['index']} {s['codec_type']:8s} {s['codec_name']:10s} {tags.get('language', ''):4s} {name}")
    print(f"  duration {float(info['format']['duration']):.2f}s")
    report_result(output=str(out))


if __name__ == "__main__":
    main()
