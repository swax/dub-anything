"""On-screen text: find the signs, labels and title cards in a clip's picture.

Usage: scripts/media.py signs <clip> [--fps 2] [--from T0] [--to T1]   (after `dub.py prep`; the OCR environment, see docs/setup/environments.md)
       scripts/media.py signs <clip> --video <part.mp4> --source ja --target en   (without audio prep)
       scripts/media.py signs <clip> --preview [SIGN ...]
       scripts/media.py signs <clip> [--video <part.mp4> --source ja --target en] --none "<reason>"
       scripts/media.py signs <clip> --set <signs.json>   (VoiceStudio's Python will do: the picture isn't read)

Candidates for the director to translate into a part's "signs" (see
docs/directing/translate.md, "Translate the text in the picture"). Most text in a picture is clutter; the director
reads the sheets and keeps what the viewer needs.

1. Shot cuts come from ffmpeg's scene detection: a sign usually shows for
   exactly its shot.
2. Frames are sampled (2 a second) and text is detected and read anywhere in
   them with the same engine as media.py subs. Closed captions (light text on a broadcaster's
   semi-transparent box) and text that matches the dialogue in script.json or
   draft.json are left out; a title card on black stays in.
3. Text close together in a frame is one block; a block followed across the
   frames of its shot is one candidate, with the shot's times when it shows
   from cut to cut, its box at its first and last sighting (a pan moves it),
   and the reading seen most often.
4. The reader misreads stylised and vertical text: each candidate gets a sheet,
   <part>/signs/NN.jpg, with the frame (its box drawn) and the text
   enlarged. Read the sheets, not just the OCR.

Writes <part>/signs.json ({"cuts": [...], "candidates": [{id, start, end,
box, box_end, text, frames}]}; boxes are [x0, y0, x1, y1] as fractions of the
picture) and prints the candidates.

--preview draws the script's signs and dialogue (ass.py, as delivered) into a
frame from the middle of each sign, or of the signs given by number (1 is the
first), and tiles them in <part>/signs/preview-N.jpg: check that each
sits where it should and nothing collides. No GPU.

--set puts a file's signs into the part's script.json: a JSON list of signs, or
{"signs": [...], "subtitle_layout": [...]} (an empty list takes the field out).
Only those fields change, so the one placing the signs never overwrites lines
somebody else is still editing, and a sign that could not be drawn is refused.
"""

import argparse
import json
import pathlib
import re
import subprocess
import sys

import numpy as np

from dubbing.core import ROOT, bulk_of, load_json, part_dir, part_name, save_json, update_json
from dubbing.languages import LANGUAGES, pair_of
from dubbing.subtitles import ass, captions, sign_tracking
from dubbing.subtitles import reading as subtitles


def cuts(video, t0=None, t1=None, threshold=0.3):
    """Scene cut times in the clip."""
    cmd = ["ffmpeg", "-v", "error"]
    if t0:
        cmd += ["-ss", str(t0)]
    cmd += ["-i", str(video)]
    if t1:
        cmd += ["-t", str(t1 - (t0 or 0))]
    cmd += ["-vf", f"scale=320:-1,select='gt(scene,{threshold})',metadata=print:file=-", "-an", "-f", "null", "-"]
    out = subprocess.run(cmd, capture_output=True, encoding="utf-8").stdout
    return [round(float(m) + (t0 or 0), 3) for m in re.findall(r"pts_time:([\d.]+)", out)]


def context(work):
    """Video and languages from audio prep, or a previous standalone text scan."""
    for name in ("segments.json", "signs.json"):
        path = work / name
        if path.exists():
            return load_json(path)
    return {}


def pair(work):
    """(source, target) languages of a prepared or original-audio part."""
    return pair_of(context(work))


def shot_sheets(thumbs, bounds, out, per=24, cols=4):
    """One thumbnail per shot, labelled with its number and times, `per` to a sheet:
    for spotting text the reader missed (vertical brush lettering, handwriting)."""
    import cv2

    paths = []
    for s in range(0, len(thumbs), per):
        batch = thumbs[s : s + per]
        tw, th = batch[0][1].shape[1], batch[0][1].shape[0]
        rows = (len(batch) + cols - 1) // cols
        canvas = np.full((rows * th, cols * tw, 3), 32, np.uint8)
        for k, (shot, img) in enumerate(batch):
            y, x = k // cols * th, k % cols * tw
            canvas[y : y + th, x : x + tw] = img
            label = f"S{shot:02d} {bounds[shot]:.1f}-{bounds[shot + 1]:.1f}"
            cv2.rectangle(canvas, (x, y), (x + 12 * len(label) + 8, y + 24), (0, 0, 0), -1)
            cv2.putText(canvas, label, (x + 4, y + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
            cv2.rectangle(canvas, (x, y), (x + tw - 1, y + th - 1), (32, 32, 32), 2)
        path = out / f"shots-{s // per + 1}.jpg"
        cv2.imwrite(str(path), canvas, [cv2.IMWRITE_JPEG_QUALITY, 85])
        paths.append(path)
    return paths


def sheet(video, cand, path, w, h):
    """The frame with the candidate's box drawn, and the text enlarged beside it."""
    import cv2

    t = (cand["seen"][0] + cand["seen"][1]) / 2
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True).stdout  # fmt: skip
    if len(raw) < w * h * 3:
        return
    img = np.frombuffer(raw[: w * h * 3], np.uint8).reshape(h, w, 3).copy()
    bx = [cand["box"][0] * w, cand["box"][1] * h, cand["box"][2] * w, cand["box"][3] * h]
    pad = 12
    x0, y0 = max(int(bx[0]) - pad, 0), max(int(bx[1]) - pad, 0)
    x1, y1 = min(int(bx[2]) + pad, w), min(int(bx[3]) + pad, h)
    crop = img[y0:y1, x0:x1]
    scale = min(3.0, 500 / max(crop.shape[0], 1), 900 / max(crop.shape[1], 1))
    crop = cv2.resize(crop, None, fx=max(scale, 1.0), fy=max(scale, 1.0), interpolation=cv2.INTER_CUBIC)
    frame = img.copy()
    cv2.rectangle(frame, (x0, y0), (x1, y1), (0, 0, 255), 4)
    frame = cv2.resize(frame, (960, 960 * h // w))
    canvas = np.full((frame.shape[0] + crop.shape[0] + 10, max(960, crop.shape[1]), 3), 32, np.uint8)
    canvas[: frame.shape[0], :960] = frame
    canvas[frame.shape[0] + 10 :, : crop.shape[1]] = crop
    cv2.imwrite(str(path), canvas, [cv2.IMWRITE_JPEG_QUALITY, 85])


def preview(work, video, w, h, which=None, target=None):
    """The script's signs drawn into their frames, as delivered: preview-N.jpg sheets."""
    import cv2

    script = load_json(work / "script.json")
    signs = sorted(script.get("signs", []), key=lambda s: s["start"])
    if not signs:
        raise SystemExit(f"{part_name(work)}: no signs in script.json")
    pick = [(k, s) for k, s in enumerate(signs, 1) if not which or k in which]
    tgt = target or pair(work)[1]
    dialogue = [
        (l["start"], l["end"], subtitles.cue_text(l, tgt)) for l in script["lines"] + script.get("captions", [])
    ]
    out = bulk_of(work) / "signs"
    out.mkdir(parents=True, exist_ok=True)
    ass.write(
        out / "preview.ass",
        w,
        h,
        dialogue,
        signs,
        lang=tgt,
        subtitle_layout=script.get("subtitle_layout", []),
        burned=load_json(work / "subs.json", {}).get("events", []),
    )
    tiles = []
    for k, s in pick:
        t = (s["start"] + s["end"]) / 2
        # -copyts keeps the frame's own time, so the subtitles line up after the seek;
        # the filter takes a bare file name, run from its folder.
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-copyts", "-i", str(video),
                              "-vf", "ass=preview.ass,scale=960:-2", "-frames:v", "1", "-f", "rawvideo",
                              "-pix_fmt", "bgr24", "-"], capture_output=True, cwd=out).stdout  # fmt: skip
        th = len(raw) // (960 * 3)
        if not th:
            continue
        img = np.frombuffer(raw[: 960 * th * 3], np.uint8).reshape(th, 960, 3).copy()
        label = f"#{k} {t:.1f}s {s['text'][:40]}"
        cv2.rectangle(img, (0, 0), (min(960, 11 * len(label) + 10), 24), (0, 0, 0), -1)
        cv2.putText(img, label, (5, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1, cv2.LINE_AA)
        tiles.append(img)
    for old in out.glob("preview-*.jpg"):
        old.unlink()
    for n in range(0, len(tiles), 6):
        batch = tiles[n : n + 6]
        rows = [
            np.hstack(batch[r : r + 2] + [np.zeros_like(batch[0])] * (2 - len(batch[r : r + 2])))
            for r in range(0, len(batch), 2)
        ]
        path = out / f"preview-{n // 6 + 1}.jpg"
        cv2.imwrite(str(path), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 85])
        print(path)


def set_signs(work, new):
    """Put new signs (a list, or an object with "signs" and perhaps "subtitle_layout")
    into the part's script and leave the rest of it as it is, also when a director is
    saving its lines at the same moment. An empty list takes the field out. Returns
    {field: (count before, count now)}."""
    if isinstance(new, list):
        new = {"signs": new}
    if not isinstance(new, dict) or not any(key in new for key in ("signs", "subtitle_layout")):
        raise ValueError('expected a list of signs, or an object with "signs" or "subtitle_layout"')
    problems = ass.sign_problems(new["signs"]) if "signs" in new else []
    problems += ass.layout_problems(new["subtitle_layout"]) if "subtitle_layout" in new else []
    if problems:
        raise ValueError("\n".join(problems))
    counts = {}

    def change(script):
        if not isinstance(script, dict):
            raise ValueError(
                'no script.json to put them in: write the part\'s script first ("lines": [] keeps its audio)'
            )
        for key in ("signs", "subtitle_layout"):
            if key in new:
                counts[key] = (len(script.get(key) or []), len(new[key]))
                if new[key]:
                    script[key] = new[key]
                else:
                    script.pop(key, None)
        return script

    update_json(work / "script.json", change, indent=2)
    return counts


def dialogue_of(work, source=None):
    """(start, end, bare original) of every line, from the script, else the draft."""
    src = source or pair(work)[0]
    for name in ("script.json", "draft.json"):
        p = work / name
        if p.exists():
            doc = load_json(p)
            lines = doc.get("lines") or []
            return [(l["start"], l["end"], sign_tracking.bare(l.get(src) or "")) for l in lines if l.get(src)]
    return []


def scan(work, video, src, tgt, w, h, fps, t0, t1):
    """Scan for signs and publish the candidates only after every sheet is ready."""
    duration = float(
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
            capture_output=True,
            text=True,
        ).stdout.strip()
    )
    shot_cuts = cuts(video, t0, t1)
    dialogue = dialogue_of(work, source=src)
    ocr, cuda = captions.engine(src)
    print(
        f"reading text in {video.name} ({'GPU' if cuda else 'CPU'}, {fps:g} frames/s, {len(shot_cuts)} cuts)",
        file=sys.stderr,
    )
    import cv2

    t_end = t1 or duration
    bounds = [t0 or 0.0] + shot_cuts + [t_end]
    mids = [(a + b) / 2 for a, b in zip(bounds, bounds[1:])]
    readings, thumbs, last, found, n, dropped = [], [], None, [], 0, 0
    for t, img in captions.frames(video, fps, t0, t1, w, h):
        if captions.changed(img, last):
            pieces = sign_tracking.read_text(ocr, img)
            keep = [p for p in pieces if not sign_tracking.spoken(p[0], t, dialogue)]
            dropped += len(pieces) - len(keep)
            found, last, n = sign_tracking.blocks(keep), img, n + 1
        readings.append((t, found))
        shot = sum(c <= t + 1e-3 for c in shot_cuts)
        if (not thumbs or thumbs[-1][0] != shot) and t + 0.5 / fps >= mids[shot]:
            thumbs.append((shot, cv2.resize(np.ascontiguousarray(img[:, :, ::-1]), (480, 480 * h // w))))
    cands = sign_tracking.track(readings, shot_cuts, 1 / fps, t_end)
    logo = sign_tracking.logos(cands)
    cands = [c for c in cands if id(c) not in logo]
    out = bulk_of(work) / "signs"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.jpg"):
        old.unlink()
    for k, c in enumerate(cands, 1):
        c["id"] = k
        sheet(video, c, out / f"{k:02d}.jpg", w, h)
    sheets = shot_sheets(thumbs, bounds, out) if thumbs else []
    print(
        f"{len(readings)} frames, {n} read, {dropped} pieces of dialogue and {len(logo)} of a logo left out, "
        f"{len(cands)} candidates; {len(bounds) - 1} shots on {len(sheets)} sheet(s) in {out}",
        file=sys.stderr,
    )
    # In one step: the runner takes the file's being there for a part whose signs are read.
    save_json(
        work / "signs.json",
        {"video": str(video), "source_lang": src, "target_lang": tgt, "cuts": shot_cuts, "candidates": cands},
    )
    for c in cands:
        b = c["box"]
        print(
            f"#{c['id']:02d} {c['start']:7.2f}-{c['end']:7.2f}  x{(b[0] + b[2]) / 2:.2f} y{(b[1] + b[3]) / 2:.2f}"
            f"  ({c['frames']} frames)  {c['text']}"
        )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clip")
    ap.add_argument("--video", help="source video for a part that keeps its original audio and has no prep")
    ap.add_argument("--source", choices=sorted(LANGUAGES), help="source language when audio has not been prepped")
    ap.add_argument("--target", choices=sorted(LANGUAGES), help="subtitle language when audio has not been prepped")
    ap.add_argument("--fps", type=float, default=2.0, help="frames read a second (default 2)")
    ap.add_argument("--from", dest="t0", type=float)
    ap.add_argument("--to", dest="t1", type=float)
    ap.add_argument(
        "--preview",
        nargs="*",
        type=int,
        metavar="SIGN",
        help="draw the script's signs into their frames (all, or these by number)",
    )
    ap.add_argument(
        "--none",
        metavar="REASON",
        help="record that the director looked at this part's picture and it has nothing to translate "
        "(promos for other shows, a credits roll), with why: no scan is made",
    )
    ap.add_argument(
        "--set",
        dest="set_from",
        metavar="FILE",
        help="put this file's signs (a JSON list, or an object with signs and subtitle_layout) into the "
        "part's script.json, leaving its lines and everything else as they are",
    )
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    work = part_dir(args.clip)
    if args.set_from is not None:
        try:
            counts = set_signs(work, json.loads(pathlib.Path(args.set_from).read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            raise SystemExit(f"{args.clip}: nothing changed: {error}")
        print(f"{args.clip}: " + ", ".join(f"{key} {was} -> {now}" for key, (was, now) in counts.items()))
        return
    doc = context(work)
    video = args.video or doc.get("video")
    if not video:
        ap.error("no prepared video; provide --video, --source and --target for an original-audio part")
    if not (work / "segments.json").exists() and any(
        not explicit and not doc.get(field)
        for explicit, field in ((args.source, "source_lang"), (args.target, "target_lang"))
    ):
        ap.error("provide --source and --target when no prepared language metadata is available")
    src, tgt = pair_of(doc)
    src, tgt = args.source or src, args.target or tgt
    video = pathlib.Path(video) if pathlib.Path(video).is_absolute() else ROOT / video
    work.mkdir(parents=True, exist_ok=True)
    if args.none is not None:
        if not args.none.strip():
            ap.error("--none needs the reason: what the picture shows and why none of it is translated")
        # The same file a scan writes, so the runner and assembly find the part's video and
        # languages, and delivery doesn't wait for a scan nobody will read.
        save_json(
            work / "signs.json",
            {
                "video": str(video),
                "source_lang": src,
                "target_lang": tgt,
                "cuts": [],
                "candidates": [],
                "skipped": args.none.strip(),
            },
        )
        print(f"{args.clip}: no scan; recorded as reviewed with nothing to translate ({args.none.strip()})")
        return
    w, h = captions.size(video)
    if args.preview is not None:
        return preview(work, video, w, h, set(args.preview), target=tgt)
    scan(work, video, src, tgt, w, h, args.fps, args.t0, args.t1)
