"""Detect and track on-screen text across frames, filtering dialogue and persistent logos."""

import collections
import difflib
import re

import numpy as np

from dubbing.subtitles import captions

W, H = captions.W, captions.H
PUNCT = re.compile(r"[\s、。,.!?！？…・「」『』（）()〈〉《》≪≫～~ー—-]")


def bare(text):
    return PUNCT.sub("", text).lower()


def spoken(text, t, dialogue):
    """True when the text is a line of dialogue near t: a caption, not a sign.
    A short label inside a line ("groundwater" in a sentence about it) is a
    diagram echoing the narration, not a caption: only a long piece counts."""
    b = bare(text)
    if len(b) < 2:
        return False
    for a, z, ja in dialogue:
        if a - 4 <= t <= z + 4 and (
            b in ja and len(b) >= max(6, len(ja) / 2) or difflib.SequenceMatcher(None, b, ja).ratio() >= 0.6
        ):
            return True
    return False


def caption(img, box):
    """Light text on a broadcaster's semi-transparent box. Not captions.caption_box,
    which takes any light text on a dark ground: a title card on black too."""
    xs, ys = [int(p[0]) for p in box], [int(p[1]) for p in box]
    crop = img[max(min(ys), 0) : max(ys) + 1, max(min(xs), 0) : max(xs) + 1].reshape(-1, 3).astype(np.float32)
    if len(crop) < 20:
        return False
    lum = crop @ np.array([0.299, 0.587, 0.114], np.float32)
    return np.percentile(lum, 97) >= 150 and captions.overlay_box(img, box)


def read_text(ocr, img):
    """Text pieces in a frame that aren't closed captions: [(text, score, x0, y0, x1, y1)] in W x H units."""
    r = ocr(np.ascontiguousarray(img[:, :, ::-1]))
    if r.boxes is None:
        return []
    u = img.shape[1] / W
    out = []
    for box, text, score in zip(r.boxes, r.txts, r.scores):
        text = text.strip()
        if not text or score < 0.4 or caption(img, box):
            continue
        xs, ys = [float(p[0]) / u for p in box], [float(p[1]) / u for p in box]
        out.append((text, float(score), min(xs), min(ys), max(xs), max(ys)))
    return out


def blocks(pieces, gap=12):
    """Pieces close together (lines of one sign) as one block: [(texts, x0, y0, x1, y1)]."""
    groups = [[p] for p in pieces]
    merged = True
    while merged:
        merged = False
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                a, b = rect(groups[i]), rect(groups[j])
                if a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]:
                    groups[i] += groups.pop(j)
                    merged = True
                    break
            if merged:
                break
    out = []
    for g in groups:
        # Reading order: vertical text right to left, else top to bottom.
        tall = sum((p[5] - p[3]) > 1.5 * (p[4] - p[2]) for p in g) > len(g) / 2
        g.sort(key=lambda p: -p[2] if tall else p[3])
        out.append((" ".join(p[0] for p in g),) + rect(g))
    return out


def rect(group):
    return (min(p[2] for p in group), min(p[3] for p in group), max(p[4] for p in group), max(p[5] for p in group))


def overlap(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return inter / small if small > 0 else 0.0


def track(readings, shot_cuts, step, t_end):
    """Per-frame blocks -> candidates: one per block, over the frames of one shot that show it."""

    def shot_of(t):
        return sum(c <= t + 1e-3 for c in shot_cuts)

    open_, done = [], []
    for t, found in readings:
        still = []
        for text, x0, y0, x1, y1 in found:
            box = (x0, y0, x1, y1)
            c = next(
                (
                    c
                    for c in open_
                    if c not in still
                    and c["shot"] == shot_of(t)
                    and (
                        overlap(c["last"], box) > 0.4
                        or difflib.SequenceMatcher(None, c["texts"][-1], text).ratio() >= 0.6
                        and abs(c["last"][0] - x0) < 120
                        and abs(c["last"][1] - y0) < 120
                    )
                ),
                None,
            )
            if c is None:
                c = {"first_t": t, "shot": shot_of(t), "texts": [], "first": box}
            c["texts"].append(text)
            c["last"], c["seen"] = box, t
            still.append(c)
        for c in open_:
            if c not in still:
                (still if t - c["seen"] <= step * 2.5 and c["shot"] == shot_of(t) else done).append(c)
        open_ = still
    done += open_
    bounds = [0.0] + list(shot_cuts) + [t_end]
    out = []
    for c in sorted(done, key=lambda c: (c["first_t"], c["first"][1])):
        if len(c["texts"]) < 2 and bounds[c["shot"] + 1] - bounds[c["shot"]] > 2 * step:
            continue  # a single glimpse in a longer shot: usually a misread piece of the scene
        a, z = bounds[c["shot"]], bounds[c["shot"] + 1]
        # Shown from cut to cut unless it appears or leaves well inside the shot.
        start = a if c["first_t"] - a <= step * 1.5 else c["first_t"] - step / 2
        end = z if z - c["seen"] <= step * 2.5 else c["seen"] + step
        text = collections.Counter(c["texts"]).most_common(1)[0][0]
        out.append(
            {
                "start": round(start, 2),
                "end": round(end, 2),
                "text": text,
                "frames": len(c["texts"]),
                "box": [round(v / d, 3) for v, d in zip(c["first"], (W, H, W, H))],
                "box_end": [round(v / d, 3) for v, d in zip(c["last"], (W, H, W, H))],
                "seen": [round(c["first_t"], 2), round(c["seen"], 2)],
            }
        )
    return out


def logos(cands):
    """Candidates that are a channel's logo: the same text in the same place, near
    an edge of the picture, in three shots or more."""

    def centre(c):
        b = c["box"]
        return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2

    out = set()
    for c in cands:
        x, y = centre(c)
        if 0.15 < x < 0.85 and 0.15 < y < 0.85:
            continue
        same = [
            d
            for d in cands
            if abs(centre(d)[0] - x) < 0.03
            and abs(centre(d)[1] - y) < 0.03
            and difflib.SequenceMatcher(None, bare(c["text"]), bare(d["text"])).ratio() >= 0.6
        ]
        if len({(d["start"], d["end"]) for d in same}) >= 3:
            out |= {id(d) for d in same}
    return out
