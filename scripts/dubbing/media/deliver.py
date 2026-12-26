"""Put the finished dubs into the source video itself, renamed "<name> (dubbed)".

Usage: scripts/media.py deliver <source video> <voice>=<assembled.mp4> [<voice>=<assembled.mp4> ...] [--default VOICE]
                          [--source ja --target en]

Each <assembled.mp4> is the output of media.py assemble for one voice ("actor" or
"american"), with its subtitles beside it, named for their languages (.en.srt
and .ja.srt for a dub between Japanese and English, .en.srt and .ko.srt from
Korean), and its
.en.ass (.ja.ass, dubbing into Japanese) when the parts need styled placement,
and .signs.ass when they translate text in the picture. The result keeps every
stream of the source as it is (video, audio, its own subtitles) and adds, in
this order:
  - audio: one dub per voice, the default voice's first and marked
    default (some players ignore the flag and play the first track), then the
    source's own audio (its first track, which media.py split cut the parts from,
    tagged with the source language);
  - subtitles: the dub's per voice (the default voice's first and on by
    default), the corrected transcript of the source, then the source's own.
Track names are in each track's language (TITLES in languages/<code>.py).
Delivery always uses Matroska ("<name> (dubbed).mkv"). When a variant has
styled subtitles, its ASS track preserves their placement. With signs, a
signs-only track follows, marked forced for players that show forced subtitles
when subtitles are off.
Nothing is re-encoded; the new subtitles are written in the container's format.
Every copied stream is checked against its input (MD5) before the new file
replaces the source; the source's name gets " (dubbed)" (once). Delivering
again to a "(dubbed)" file replaces the dub tracks it already has.

deliver_subtitles() does the same for a job that subtitles the video instead
(dub_anything.py's --voices none): the source's own streams, then the
translation (the styled .en.ass with the signs placed when there are signs,
else the .en.srt; on by default) and the transcript, in Matroska,
"<name> (subtitled).mkv", with the translation's .srt beside it
("<name> (subtitled).en.srt", signs at the top) for players that read
subtitles from a file.
"""

import argparse
import json
import pathlib
import re
import shutil
import statistics
import subprocess

from dubbing.core import VOICE_LABEL, original_audio_language
from dubbing.languages import ISO3, LANGUAGES, PAIR, PAIRS
from dubbing.media.provenance import container_tags, dub_metadata

SUFFIX = " (dubbed)"
SUBTITLED = " (subtitled)"
# Match only known technical labels at the end. A year or parenthesized
# translation can be part of the title, and different cuts need distinct names.
TRAILING_LABEL = re.compile(r"\s+(?:\(([^()]+)\)|\[([^\[\]]+)\])$")
DUB_LABEL = re.compile(
    r"dubbed|[248]K|(?:Full )?HD|UHD|(?:720|1080|2160)p|Blu[- ]?ray|"
    r"(?:(?:[248]K|HD|UHD|Digital(?:ly)?)\s+)*(?:Remaster(?:ed)?|Restoration|Restored)(?: Edition| Version)?",
    re.IGNORECASE,
)
LEGACY = re.compile(r"^(English dub \(.*\)|English \(.* dub\)|English \(signs only\)|日本語 \(transcript\))$")


def ours(name):
    """Whether a track is one we delivered (a dub, its subtitles, the signs, a transcript)."""
    every = [m.TITLES for m in LANGUAGES.values()]
    titles = {t for lang in every for kind in ("dub", "subs") for t in lang.get(kind, {}).values()}
    titles |= {lang[kind] for lang in every for kind in ("signs", "transcript") if kind in lang}
    return name in titles or bool(LEGACY.match(name))


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "format=duration:format_tags:stream=index,codec_type,codec_name,extradata_hash:stream_tags=language,title,handler_name"
                          ":stream_disposition=attached_pic", "-show_data_hash", "sha256", "-of", "json", str(path)],
                         capture_output=True, encoding="utf-8", check=True).stdout  # fmt: skip
    return json.loads(out)


GENERIC = {
    "SoundHandler",
    "VideoHandler",
    "SubtitleHandler",
    "Core Media Audio",
    "Core Media Video",
    "ISO Media file produced by Google Inc.",
    "Mainconcept MP4 Sound Media Handler",
}


def name_of(stream):
    """A track's name, or "" for the generic handler names muxers write."""
    tags = stream.get("tags") or {}
    name = tags.get("title") or tags.get("handler_name") or ""
    return "" if name in GENERIC else name


def md5(path, index):
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:{index}", "-c", "copy", "-f", "md5", "-"],
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout.strip()


def picture_times(path):
    """When a file's first pictures show, in the order they are stored, in s from its own start."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "V:0", "-read_intervals", "%+2",
                          "-show_entries", "packet=pts_time:format=start_time", "-of", "json", str(path)],
                         capture_output=True, encoding="utf-8", check=True).stdout  # fmt: skip
    found = json.loads(out)
    start = float(found["format"].get("start_time") or 0)
    return [float(p["pts_time"]) - start for p in found["packets"] if "pts_time" in p]


def moved(source, dub):
    """How much later the source's pictures are than the same ones in the dub's file, in s.

    An AAC track opens with its encoder's lead-in, before zero. Older ffmpeg versions
    leave nothing before zero in a Matroska file and move everything 21 ms later instead. A
    film delivered once has that behind it, so the next dub for it has to move along."""
    apart = [a - b for a, b in zip(picture_times(source), picture_times(dub))]
    return statistics.median(apart) if apart else 0.0


def verify_subtitle_packets(path, video_indices, subtitle_indices):
    """Reject new subtitle packets stored after their video playback time.

    Extracting a complete track cannot detect this: offline readers can recover
    late packets that a streaming player has already missed.
    """
    cmd = ["ffprobe", "-v", "error", "-show_packets", "-show_entries",
           "packet=stream_index,pts_time,dts_time", "-of", "compact=p=0", str(path)]  # fmt: skip
    latest_video, worst = float("-inf"), None
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8") as proc:
        for line in proc.stdout:
            fields = dict(part.split("=", 1) for part in line.strip().split("|") if "=" in part)
            index = int(fields.get("stream_index", -1))
            timestamp = fields.get("pts_time")
            if index in video_indices:
                timestamp = fields.get("dts_time", timestamp)
                if timestamp not in (None, "N/A"):
                    latest_video = max(latest_video, float(timestamp))
            elif index in subtitle_indices and timestamp not in (None, "N/A"):
                delay = latest_video - float(timestamp)
                if delay > 1 and (worst is None or delay > worst[0]):
                    worst = delay, index, float(timestamp)
        error = proc.stderr.read()
        if proc.wait():
            raise subprocess.CalledProcessError(proc.returncode, cmd, stderr=error)
    if worst:
        delay, index, timestamp = worst
        raise SystemExit(
            f"subtitle stream {index} at {timestamp:.3f}s arrives {delay:.3f}s after its video; the source is untouched"
        )


def delivered_name(source, suffix=SUFFIX):
    """Use the same movie title for the working package and library publication."""
    stem = source.stem.removesuffix(suffix)
    if suffix == SUFFIX:
        while match := TRAILING_LABEL.search(stem):
            label = match[1] or match[2]
            if not DUB_LABEL.fullmatch(label.strip()) or not stem[: match.start()].strip():
                break
            stem = stem[: match.start()]
    return source.with_name(f"{stem}{suffix}.mkv")


def deliver(source, dubs, default, pair=PAIR, quicktime_audio=False, metadata=None):
    """dubs: {voice: assembled mp4}; pair: (source, target) languages. Returns the
    delivered file's path."""
    src, tgt = pair
    titles = LANGUAGES[tgt].TITLES
    source = pathlib.Path(source)
    voices = sorted(dubs, key=lambda v: v != default)
    info = probe(source)
    metadata = container_tags(
        metadata or dub_metadata(pair=pair, voices=voices, default=default), info["format"].get("tags", {})
    )
    duration = float(info["format"]["duration"])
    for v in voices:
        d = float(probe(dubs[v])["format"]["duration"])
        if abs(d - duration) > 0.1:
            raise SystemExit(f"{dubs[v]} runs {d:.2f} s, the source {duration:.2f} s: assemble it from the same video")
    keep = [s for s in info["streams"] if not ours(name_of(s))]
    dropped = len(info["streams"]) - len(keep)
    vids = [s for s in keep if s["codec_type"] == "video"]
    auds = [s for s in keep if s["codec_type"] == "audio"]
    subs = [s for s in keep if s["codec_type"] == "subtitle"]
    extras = [s for s in keep if s["codec_type"] not in ("video", "audio", "subtitle")]
    signs = next((p for v in voices if (p := dubs[v].with_suffix(".signs.ass")).exists()), None)
    styled = {v: dubs[v].with_suffix(f".{tgt}.ass") for v in voices}
    out = delivered_name(source)
    tmp = out.with_name(out.stem + ".delivering" + out.suffix)

    later = moved(source, dubs[voices[0]])
    in_step = ["-itsoffset", f"{later:.3f}"] if abs(later) >= 0.002 else []
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(source)]
    for v in voices:
        cmd += [*in_step, "-i", str(dubs[v])]
    srts = [
        (styled[v] if styled[v].exists() else dubs[v].with_suffix(f".{tgt}.srt"), ISO3[tgt], titles["subs"][v])
        for v in voices
    ]
    if signs:
        srts.append((signs, ISO3[tgt], titles["signs"]))
    transcript = dubs[voices[0]].with_suffix(f".{src}.srt")
    if transcript.exists():
        srts.append((transcript, ISO3[src], LANGUAGES[src].TITLES["transcript"]))
    for path, _, _ in srts:
        if not path.exists():
            raise SystemExit(f"no subtitles at {path}")
        cmd += [*in_step, "-i", str(path)]
    for s in vids:
        cmd += ["-map", f"0:{s['index']}"]
    for k in range(len(voices)):
        cmd += ["-map", f"{1 + k}:a:0"]
    for s in auds:
        cmd += ["-map", f"0:{s['index']}"]
    for k in range(len(srts)):
        cmd += ["-map", f"{1 + len(voices) + k}:0"]
    for s in subs + extras:
        cmd += ["-map", f"0:{s['index']}"]
    # Long, overlapping subtitle events can hold back later packets. Do not
    # flush video ahead of subtitles that the input scheduler has not read yet.
    cmd += ["-c", "copy", "-max_interleave_delta", "0"]
    for k, (path, _, _) in enumerate(srts):  # ours are .srt and .ass files
        cmd += [f"-c:s:{k}", "ass" if path.suffix == ".ass" else "srt"]
    for k, s in enumerate(subs, len(srts)):  # the source's own stay as they are, unless Matroska can't hold them
        if s["codec_name"] == "mov_text":
            cmd += [f"-c:s:{k}", "srt"]

    def label(spec, lang, title):
        return [
            f"-metadata:s:{spec}",
            f"language={lang}",
            f"-metadata:s:{spec}",
            f"title={title}",
            f"-metadata:s:{spec}",
            f"handler_name={title}",
        ]

    for k, v in enumerate(voices):
        cmd += label(f"a:{k}", ISO3[tgt], titles["dub"][v]) + [f"-disposition:a:{k}", "default" if k == 0 else "0"]
    for k, s in enumerate(auds, len(voices)):
        tags = s.get("tags") or {}
        lang = tags.get("language") if tags.get("language") not in (None, "und") else ISO3[src]
        if k == len(voices) and lang != ISO3[src]:
            # The track the parts were cut from speaks the source language, whatever its tag
            # says (a web download can tag every track with the uploader's default).
            print(f"  the original audio was tagged {lang!r}: tagging it {ISO3[src]!r}")
            lang = ISO3[src]
        lang = original_audio_language(lang, src, quicktime_audio)
        cmd += label(f"a:{k}", lang, name_of(s) or LANGUAGES[src].TITLES["original"]) + [f"-disposition:a:{k}", "0"]
    for k, (_, lang, title) in enumerate(srts):
        cmd += label(f"s:{k}", lang, title) + [
            f"-disposition:s:{k}",
            "default" if k == 0 else "forced" if title == titles["signs"] else "0",
        ]
    for k, s in enumerate(subs, len(srts)):
        cmd += [f"-disposition:s:{k}", "0"]
    for key, value in metadata.items():
        cmd += ["-metadata", f"{key}={value}"]
    cmd.append(str(tmp))
    print(
        f"deliver {', '.join(voices)} into {source.name}"
        + (f" (replacing {dropped} earlier dub tracks)" if dropped else "")
    )
    subprocess.run(cmd, check=True)

    # Every stream copied, not converted, must match its input exactly.
    output = probe(tmp)
    tags = {k.upper(): v for k, v in output["format"].get("tags", {}).items()}
    if any(tags.get(k) != v for k, v in metadata.items()):
        tmp.unlink(missing_ok=True)
        raise SystemExit("dub metadata did not survive packaging")
    got = output["streams"]
    by_type = {t: [s for s in got if s["codec_type"] == t] for t in ("video", "audio", "subtitle")}
    checks = [(source, s["index"], by_type["video"][k]["index"]) for k, s in enumerate(vids)]
    checks += [(dubs[v], "a:0", by_type["audio"][k]["index"]) for k, v in enumerate(voices)]
    checks += [(source, s["index"], by_type["audio"][len(voices) + k]["index"]) for k, s in enumerate(auds)]
    checks += [
        (source, s["index"], by_type["subtitle"][k]["index"])
        for k, s in enumerate(subs, len(srts))
        if s["codec_name"] != "mov_text"
    ]
    extra_output = [s for s in got if s["codec_type"] not in by_type]
    for s, copied in zip(extras, extra_output, strict=True):
        if s["codec_type"] != copied["codec_type"] or s.get("extradata_hash") != copied.get("extradata_hash"):
            raise SystemExit(f"stream {s['index']} of {source.name} changed in the copy")
        if s["codec_type"] != "attachment":
            checks.append((source, s["index"], copied["index"]))
    for path, index, out_index in checks:
        if md5(path, index) != md5(tmp, out_index):
            tmp.unlink(missing_ok=True)
            raise SystemExit(f"stream {index} of {path.name} changed in the copy; the source is untouched")
    if len(by_type["subtitle"]) != len(srts) + len(subs):
        tmp.unlink(missing_ok=True)
        raise SystemExit("subtitle tracks went missing; the source is untouched")
    verify_subtitle_packets(
        tmp, {s["index"] for s in by_type["video"]}, {s["index"] for s in by_type["subtitle"][: len(srts)]}
    )
    tmp.replace(out)
    if out != source:
        source.unlink()
    for s in got:
        print(
            f"  #{s['index']} {s['codec_type']:8s} {s['codec_name']:10s} {(s.get('tags') or {}).get('language', ''):4s}"
            f" {name_of(s)}"
        )
    print(f"  wrote {out} (every copied stream verified)")
    return out


def deliver_subtitles(source, base, pair=PAIR):
    """Deliver the <stem>.subtitled.mkv from media.py assemble --subtitles,
    whose subtitle files lie beside it. Returns the delivered file's path."""
    src, tgt = pair
    source = pathlib.Path(source)
    styled, srt, transcript = (base.with_suffix(f".{x}") for x in (f"{tgt}.ass", f"{tgt}.srt", f"{src}.srt"))
    if not srt.exists():
        raise SystemExit(f"no subtitles at {srt}")
    tracks = [(styled if styled.exists() else srt, ISO3[tgt], LANGUAGES[tgt].TITLES["subtitles"])]
    if transcript.exists():
        tracks.append((transcript, ISO3[src], LANGUAGES[src].TITLES["transcript"]))
    # Tracks an earlier delivery of subtitles added; a dub's tracks are another delivery's.
    mine = {m.TITLES[k] for m in LANGUAGES.values() for k in ("subtitles", "signs", "transcript") if k in m.TITLES}
    info = probe(source)
    keep = [s for s in info["streams"] if not (s["codec_type"] == "subtitle" and name_of(s) in mine)]
    vids = [s for s in keep if s["codec_type"] == "video"]
    auds = [s for s in keep if s["codec_type"] == "audio"]
    subs = [s for s in keep if s["codec_type"] == "subtitle"]
    out = delivered_name(source, suffix=SUBTITLED)
    tmp = out.with_name(out.stem + ".delivering" + out.suffix)

    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(source)]
    for path, _, _ in tracks:
        cmd += ["-i", str(path)]
    for s in vids + auds:
        cmd += ["-map", f"0:{s['index']}"]
    for k in range(len(tracks)):
        cmd += ["-map", f"{1 + k}:0"]
    for s in subs:
        cmd += ["-map", f"0:{s['index']}"]
    cmd += ["-c", "copy", "-max_interleave_delta", "0"]
    for k, (path, _, _) in enumerate(tracks):
        cmd += [f"-c:s:{k}", "ass" if path.suffix == ".ass" else "srt"]
    for k, s in enumerate(subs, len(tracks)):
        if s["codec_name"] == "mov_text":  # Matroska can't hold MP4's own
            cmd += [f"-c:s:{k}", "srt"]

    def label(spec, lang, title):
        return [f"-metadata:s:{spec}", f"language={lang}", f"-metadata:s:{spec}", f"title={title}"]

    for k, s in enumerate(auds):
        tags = s.get("tags") or {}
        lang = tags.get("language") if tags.get("language") not in (None, "und") else ISO3[src]
        if k == 0 and lang != ISO3[src]:
            print(f"  the audio was tagged {lang!r}: tagging it {ISO3[src]!r}")
            lang = ISO3[src]
        cmd += label(f"a:{k}", lang, name_of(s) or LANGUAGES[src].NATIVE)
    for k, (_, lang, title) in enumerate(tracks):
        cmd += label(f"s:{k}", lang, title) + [f"-disposition:s:{k}", "default" if k == 0 else "0"]
    for k, s in enumerate(subs, len(tracks)):
        cmd += [f"-disposition:s:{k}", "0"]
    cmd.append(str(tmp))
    dropped = len(info["streams"]) - len(keep)
    print(f"deliver subtitles into {source.name}" + (f" (replacing {dropped} earlier tracks)" if dropped else ""))
    subprocess.run(cmd, check=True)

    got = probe(tmp)["streams"]
    by_type = {t: [s for s in got if s["codec_type"] == t] for t in ("video", "audio", "subtitle")}
    checks = [(s, by_type["video"][k]) for k, s in enumerate(vids)]
    checks += [(s, by_type["audio"][k]) for k, s in enumerate(auds)]
    for s, o in checks:
        if md5(source, s["index"]) != md5(tmp, o["index"]):
            tmp.unlink(missing_ok=True)
            raise SystemExit(f"stream {s['index']} of {source.name} changed in the copy; the source is untouched")
    if len(by_type["subtitle"]) != len(tracks) + len(subs):
        tmp.unlink(missing_ok=True)
        raise SystemExit("subtitle tracks went missing; the source is untouched")
    verify_subtitle_packets(
        tmp, {s["index"] for s in by_type["video"]}, {s["index"] for s in by_type["subtitle"][: len(tracks)]}
    )
    tmp.replace(out)
    if out != source:
        source.unlink()
    beside = out.with_suffix(f".{tgt}.srt")
    shutil.copyfile(srt, beside)
    for s in got:
        print(
            f"  #{s['index']} {s['codec_type']:8s} {s['codec_name']:10s} {(s.get('tags') or {}).get('language', ''):4s}"
            f" {name_of(s)}"
        )
    print(f"  wrote {out} (every copied stream verified) and {beside.name}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source_video")
    ap.add_argument("dubs", nargs="*", metavar="voice=assembled.mp4")
    ap.add_argument("--default", help="the voice that plays first (default: actor if given, else the first)")
    ap.add_argument("--source", default="ja", help="language the source speaks (default ja)")
    ap.add_argument("--target", default="en", help="language of the dubs (default en)")
    ap.add_argument("--director-model", help="model ID used to direct the dub")
    ap.add_argument("--voice-models", help="speech models used in the assembled dubs")
    ap.add_argument(
        "--quicktime-audio",
        action="store_true",
        help="tag English original audio as und to prefer the dub in QuickTime",
    )
    ap.add_argument(
        "--subtitles",
        metavar="STEM.subtitled.mkv",
        help="deliver a subtitle job instead: the output of media.py assemble --subtitles with its sidecar files",
    )
    args = ap.parse_args()
    if args.subtitles:
        if args.dubs:
            raise SystemExit("--subtitles delivers subtitles alone: leave out the dubs")
        deliver_subtitles(args.source_video, pathlib.Path(args.subtitles), (args.source, args.target))
        return
    if not args.dubs:
        raise SystemExit("give the dubs: actor=FILE and/or american=FILE (or --subtitles)")
    if (args.source, args.target) not in PAIRS:
        raise SystemExit(f"{args.source} -> {args.target}: the scripts know {sorted(PAIRS)}")
    dubs = {}
    for d in args.dubs:
        voice, _, path = d.partition("=")
        if voice not in VOICE_LABEL or not path:
            raise SystemExit(f"{d}: expected actor=FILE or american=FILE")
        dubs[voice] = pathlib.Path(path)
    default = args.default or ("actor" if "actor" in dubs else next(iter(dubs)))
    pair = (args.source, args.target)
    deliver(
        args.source_video,
        dubs,
        default,
        pair,
        quicktime_audio=args.quicktime_audio,
        metadata=dub_metadata(args.director_model, args.voice_models, pair=pair, voices=dubs, default=default),
    )
