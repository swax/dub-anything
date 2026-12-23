"""Burned-in captions: read a clip's on-screen closed captions into timed text.

Usage: scripts/subs.py <clip> [--open|--auto] [--fps 4] [--from T0] [--to T1]   (after `dub.py prep`; own environment, see docs/setup/environments.md)

--auto checks closed-caption and outlined-bottom-subtitle appearances together,
with one OCR inference per changed frame. Events keep their appearance kind so
the director can distinguish evidence from an assumed spoken transcript.

Some recordings carry the broadcaster's closed captions burned into the picture:
the exact dialogue, often the speaker's name in brackets, "≪" for a voice off
screen, and a colour of its own for each main character. This reads them with
PaddleOCR's PP-OCRv5 models (RapidOCR on onnxruntime, GPU when available), the
recogniser the part's source language names (OCR in languages/<code>.py: the
Chinese one, which reads kana and Latin letters too, or the Korean one):

1. Frames are sampled over the whole picture (4 a second). A frame that barely
   differs from the last one read reuses its reading.
2. Text is detected and read. Only light text on a dark box, or on a
   semi-transparent one over a bright scene (found by its edges), counts as a
   caption, so signs and other text in the scene are left out. Pieces of one
   row (captions space phrases apart) are joined.
3. Readings of one caption across frames become one event, with its start,
   end, position and colour, and the reading seen most often.
4. Song lyrics (captions with ♪) become bare music markers without their text,
   one per song: songs stay in the original audio. A song can run on past
   its last ♪ (under the credits, say): find its end by ear or VAD.

--open reads a film's own subtitles instead: the translation of speech in a
third language (Finnish in a film set in Finland), drawn as white text with a
dark outline over the bottom of the picture, without a box. Only that band is
read, 2 frames a second.

Writes <part>/subs.json ({"events": [{start, end, text, color, x, y,
name, off}]}; x/y are the caption's centre as fractions of the picture) and
prints the events. `name` is a bracketed speaker label, `off` marks "≪".
draft.py shows the captions beside each phrase when subs.json exists.
Caption times follow the broadcaster's display, not the speech: take windows
from the VAD as usual.
"""

import argparse
import pathlib
import sys

from dubbing.core import ROOT, load_json, part_dir, save_json
from dubbing.languages import pair_of
from dubbing.subtitles import captions


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clip")
    ap.add_argument("--fps", type=float, help="frames read a second (default 4, or 2 with --open)")
    ap.add_argument("--from", dest="t0", type=float)
    ap.add_argument("--to", dest="t1", type=float)
    ap.add_argument("--auto", action="store_true", help="detect both closed captions and outlined bottom subtitles")
    ap.add_argument(
        "--open",
        action="store_true",
        help="the film's own subtitles for foreign-language speech (white, outlined, at the "
        "bottom) instead of closed captions on a dark box",
    )
    args = ap.parse_args()
    if args.auto and args.open:
        ap.error("choose --auto or --open")
    args.fps = args.fps or (2 if args.open else 4)
    sys.stdout.reconfigure(encoding="utf-8")
    work = part_dir(args.clip)
    seg = load_json(work / "segments.json")
    video = seg["video"]
    video = pathlib.Path(video) if pathlib.Path(video).is_absolute() else ROOT / video
    w, h = captions.size(video)
    # Open subtitles sit in the bottom of the picture: reading only that band is
    # faster, and keeps signs and other text in the scene out.
    top = int(h * 0.68) // 2 * 2 if args.open else 0
    test = captions.subtitle_text if args.open else captions.caption_box
    ocr, cuda = captions.engine(pair_of(seg)[0])
    print(
        f"reading {'subtitles' if args.open else 'captions'} in {video.name} ({'GPU' if cuda else 'CPU'}, "
        f"{args.fps:g} frames/s)",
        file=sys.stderr,
    )
    readings, last, rows, n = [], None, [], 0
    subtitle_readings, subtitle_rows = [], []
    for t, img in captions.frames(video, args.fps, args.t0, args.t1, w, h, top):
        if captions.changed(img, last):
            if args.auto:
                rows, subtitle_rows = captions.read_auto_frame(ocr, img)
            else:
                rows = captions.read_frame(ocr, img, top, test)
            last, n = img, n + 1
        readings.append((t, rows))
        if args.auto:
            subtitle_readings.append((t, subtitle_rows))
    events = (
        captions.automatic_events(readings, subtitle_readings, 1 / args.fps)
        if args.auto
        else captions.track(readings, 1 / args.fps, anywhere=args.open)
    )
    print(f"{len(readings)} frames, {n} read, {len(events)} captions", file=sys.stderr)
    # In one step: the runner takes the file's being there for a part whose captions are read.
    save_json(
        work / "subs.json",
        {
            "video": str(video),
            "fps": args.fps,
            "mode": "auto" if args.auto else "open" if args.open else "closed",
            "events": events,
        },
    )
    for e in events:
        who = ("≪" if e["off"] else "") + (f"({e['name']})" if e["name"] else "")
        print(f"{e['start']:7.2f}-{e['end']:7.2f}  {e['color']:7s} x{e['x']:.2f} y{e['y']:.2f}  {who}{e['text']}")


if __name__ == "__main__":
    main()
