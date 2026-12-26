"""Labelled grid of video frames, for casting: who is on screen at each line?

Usage: scripts/media.py frames <out.jpg> <video> <seconds>[:label] ... [--cols 5] [--width 400]
       scripts/media.py frames <out.jpg> <video> --shots [--cols 7] [--width 220]

One frame per time, stamped with the time and label, tiled into one image.
Close-ups, visible speech and on-screen name captions help identify speakers.
--crop x0,y0,x1,y1 (fractions of the picture, as a sign's box) shows only that
area: whose mouth moves in a wide shot.

--shots takes a frame from the middle of every shot, stamped with the time the shot
starts: a part at a glance. Read beside the draft, a line belongs to the shot
its time falls in, which often shows who speaks. Past 49 shots it writes
<out>-1.jpg, <out>-2.jpg...
"""

import argparse
import itertools
import os
import pathlib
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

from dubbing.media import shots
from dubbing.runtime import cpus

# Escaped twice: once for the drawtext option, once for the filtergraph.
if os.name == "nt":
    FONT = "C\\\\:/Windows/Fonts/arial.ttf"
elif os.path.exists("/System/Library/Fonts/Supplemental/Arial.ttf"):
    FONT = "/System/Library/Fonts/Supplemental/Arial.ttf"
elif os.path.exists("/System/Library/Fonts/Helvetica.ttc"):
    FONT = "/System/Library/Fonts/Helvetica.ttc"
else:
    FONT = None


def has_drawtext():
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-filters"], capture_output=True, text=True)
        return "drawtext" in r.stdout
    except Exception:
        return False


def stamp_pil(frame_path, text):
    try:
        from PIL import Image, ImageDraw, ImageFont

        with Image.open(frame_path) as img:
            draw = ImageDraw.Draw(img)
            font = None
            for p in (
                "/System/Library/Fonts/Supplemental/Arial.ttf",
                "/System/Library/Fonts/Helvetica.ttc",
                "/Library/Fonts/Arial.ttf",
            ):
                if os.path.exists(p):
                    try:
                        font = ImageFont.truetype(p, 17)
                        break
                    except Exception:
                        pass
            font = font or ImageFont.load_default()
            bbox = draw.textbbox((4, 4), text, font=font)
            draw.rectangle((bbox[0] - 2, bbox[1] - 2, bbox[2] + 2, bbox[3] + 2), fill="black")
            draw.text((4, 4), text, fill="yellow", font=font)
            img.save(frame_path)
    except Exception:
        pass


def cropped(box):
    """--crop as an ffmpeg filter: 'x0,y0,x1,y1', fractions of the picture."""
    x0, y0, x1, y1 = (float(v) for v in box.split(","))
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError(box)
    return f"crop=iw*{x1 - x0:.4f}:ih*{y1 - y0:.4f}:iw*{x0:.4f}:ih*{y0:.4f},"


def extract(video, t, text, out, width, drawtext_ok, crop=""):
    """One frame, scaled and stamped. False when the video has none at that time."""
    if drawtext_ok:
        esc_text = text.replace(":", "\\:").replace("'", "")
        draw = (
            f"drawtext={'fontfile=' + FONT + ':' if FONT else ''}text='{esc_text}':x=4:y=4:fontsize=17"
            f":fontcolor=yellow:box=1:boxcolor=black"
        )
        filters = f"{crop}scale={width}:-2,{draw}"
    else:
        filters = f"{crop}scale={width}:-2"
    result = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{t:g}", "-i", video, "-frames:v", "1",
                             "-vf", filters, str(out)], capture_output=True, text=True,
                            encoding="utf-8", errors="replace")  # fmt: skip
    if result.returncode:
        raise SystemExit(f"ffmpeg failed extracting the frame at {t:.1f} s:\n{result.stderr.strip()}")
    if not drawtext_ok and out.exists():
        stamp_pil(out, text)
    if not out.exists():  # ffmpeg writes nothing for a time past the end of the video
        print(f"no frame at {t:.1f} s (past the end?)")
    return out.exists()


def tile(frames, out, cols, width, tmp):
    """The frames as one image, row by row."""
    probe = ["ffprobe", "-v", "error", "-show_entries", "stream=height", "-of", "csv=p=0", str(frames[0])]
    height = int(subprocess.run(probe, capture_output=True, text=True).stdout.strip())
    frames = list(frames)
    while len(frames) % cols:  # blank tiles, so no time appears twice
        f = tmp / f"pad{len(frames):03d}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                        f"color=black:s={width}x{height}", "-frames:v", "1", "-pix_fmt", "yuvj420p", str(f)],
                       check=True)  # fmt: skip
        frames.append(f)
    layout = "|".join(f"{(i % cols) * width}_{(i // cols) * height}" for i in range(len(frames)))
    inputs = [a for f in frames for a in ("-i", str(f))]
    grid_filter = ["-filter_complex", f"xstack=inputs={len(frames)}:layout={layout}"] if len(frames) > 1 else []
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *inputs, *grid_filter, "-frames:v", "1", str(out)],
                   check=True)  # fmt: skip
    print(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("video")
    ap.add_argument("times", nargs="*", help="seconds, optionally with :label")
    ap.add_argument("--shots", action="store_true", help="a frame of every shot instead of the given times")
    ap.add_argument("--cols", type=int, help="frames in a row (default 5, or 7 with --shots)")
    ap.add_argument("--width", type=int, help="a frame's width in pixels (default 400, or 220 with --shots)")
    ap.add_argument("--crop", type=cropped, metavar="X0,Y0,X1,Y1", help="show only this area (0-1)")
    args = ap.parse_args()
    if args.shots == bool(args.times):
        ap.error("give the times to picture, or --shots")
    cols, width = args.cols or (7 if args.shots else 5), args.width or (220 if args.shots else 400)
    if cols < 1:
        ap.error("--cols must be at least 1")
    out, most = pathlib.Path(args.out), cols * 7
    if args.shots:
        bounds = [0.0, *shots.changes(args.video), shots.length(args.video)]
        wanted = [((a + b) / 2, f"{a:.1f}") for a, b in itertools.pairwise(bounds) if b > a]
    else:
        split = [spec.partition(":") for spec in args.times]
        wanted = [(float(t), f"{float(t):.1f} {label}".strip()) for t, _, label in split]
        most = len(wanted)

    drawtext_ok = has_drawtext()
    with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(min(8, cpus.available())) as pool:
        tmp = pathlib.Path(folder)
        files = [tmp / f"{k:03d}.jpg" for k in range(len(wanted))]
        there = pool.map(lambda w, f: extract(args.video, *w, f, width, drawtext_ok, args.crop or ""), wanted, files)
        frames = [f for f, ok in zip(files, list(there)) if ok]
        if not frames:
            raise SystemExit("no frames")
        for n, k in enumerate(range(0, len(frames), most), 1):
            sheet = out if len(frames) <= most else out.with_name(f"{out.stem}-{n}{out.suffix}")
            tile(frames[k : k + most], sheet, cols, width, tmp)
