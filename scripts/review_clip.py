"""Make a short, subtitle-free viewing copy with one mix or two in sequence.

    review_clip.py source.mp4 15 22 work/jobs/sample/scratch/source.mp4
    review_clip.py film.mkv 15 22 work/jobs/sample/scratch/pair.mp4 --audio 1 --then 0

Times are seconds in the input. Audio numbers count audio streams from zero.
Check the stream order first, especially when there are multiple dubs.
"""

import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile


def probe(path):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries",
        "stream=codec_type,duration:stream_tags=language,title", "-of", "json", str(path)
    ]))["streams"]  # fmt: skip


def review(video, start, end, out, audio=0, then=None):
    """Use the same picture on both passes. Never overwrite a review or the source."""
    video, out = Path(video).resolve(), Path(out).resolve()
    if not (0 <= start < end and math.isfinite(end)):
        raise ValueError("give finite seconds with 0 <= start < end")
    if out.suffix.lower() != ".mp4" or out.exists():
        raise ValueError("choose a new .mp4 output path")
    tracks = [audio] if then is None else [audio, then]
    streams = [s for s in probe(video) if s["codec_type"] == "audio"]
    if len(set(tracks)) != len(tracks) or any(i < 0 or i >= len(streams) for i in tracks):
        raise ValueError(f"choose distinct audio tracks from {list(range(len(streams)))}")
    duration = end - start
    # Input seeking places the streams on one timeline. Avoid independently
    # resetting audio/video timestamps, which can erase a delayed entrance.
    filters = ["[0:v:0]scale='min(960,iw)':-2,format=yuv420p[v]"]
    for n, track in enumerate(tracks):
        filters.append(f"[0:a:{track}]aresample=48000:first_pts=0,aformat=channel_layouts=stereo[a{n}]")
    v, a = "[v]", "[a0]"
    if then is not None:
        filters.extend(["[v]split[left][right]", "[left][a0][right][a1]concat=n=2:v=1:a=1[pair][mix]"])
        v, a = "[pair]", "[mix]"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        clip = Path(tmp) / "review.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-t", str(duration),
                        "-i", str(video), "-filter_complex", ";".join(filters), "-map", v, "-map", a,
                        "-map_metadata", "-1", "-map_chapters", "-1", "-c:v", "libx264", "-threads", "2",
                        "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-b:a", "192k",
                        "-movflags", "+faststart", str(clip)], check=True)  # fmt: skip
        got = {s["codec_type"]: float(s.get("duration", 0)) for s in probe(clip)}
        if any(abs(got.get(k, 0) - len(tracks) * duration) > 0.15 for k in ("video", "audio")):
            raise ValueError(f"incomplete review window: {got}")
        with clip.open("rb") as src, out.open("xb") as dest:
            shutil.copyfileobj(src, dest)
    return [(t, streams[t].get("tags", {})) for t in tracks]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("video")
    parser.add_argument("start", type=float)
    parser.add_argument("end", type=float)
    parser.add_argument("out")
    parser.add_argument("--audio", type=int, default=0)
    parser.add_argument("--then", type=int, help="replay the same picture with this audio track")
    args = parser.parse_args()
    try:
        tracks = review(**vars(args))
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    for i, (track, tags) in enumerate(tracks, 1):
        print(f"Pass {i}: audio {track} {tags.get('language', '')} {tags.get('title', '')}".rstrip())
    print(f"{args.start:g}-{args.end:g}s in {args.video} -> {args.out}")


if __name__ == "__main__":
    main()
