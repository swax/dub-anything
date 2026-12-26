"""Styled subtitles (ASS): the dialogue at the bottom, and the translations of
on-screen text (a part's "signs") placed by the text they translate.

media.py assemble writes, when any part has signs or subtitle_layout, <out>.en.ass
(dialogue and signs, the English track; .ja.ass for a dub into Japanese).
With signs, <out>.signs.ass holds them alone, for watching the dub without
dialogue subtitles. media.py deliver then delivers Matroska: MP4's subtitles can't
be placed. Each language uses a font that has its letters (FONT in
languages/<code>.py), and full-width
characters (kana, kanji) are measured as such.

A sign, in the part's "signs" (times in the part, like its lines):
  {"start", "end", "text", "box": [x0, y0, x1, y1]}
the box as fractions of the picture (candidates from media.py signs carry it), and
optionally
  "box_end": the box at the end, when the camera pans: the text moves with it,
           between the times in "seen" ([t0, t1], from the candidate) if
           given, else over the whole sign
  "place": where the translation goes: "over" the original (default), "above",
           "below", "left" or "right" of it, or "page": from the box's top
           left corner, left-aligned and wrapped in the box, for a page of text
  "size": font size relative to the usual (1.0); "\\n" in the text breaks a line
  "width": the width the text wraps in, as a fraction of the picture (default:
           the picture's), for a long text over a page or a panel
  "boxed": true puts the text on a dark box, for text over busy writing
A line of dialogue that would cover a sign shown with it moves to the top,
if the top is clear. Captions burned into the picture (subs.json from media.py subs) count
too: when they fill the usual place under most lines, the subtitles live at the
top and leave it where a caption or a sign is, so they don't jump from line to
line. Explicit subtitle_layout entries {start, end, top} override
that choice: top is the top-centre anchor as a fraction of the picture's height.
Optional left and right picture-width fractions centre and wrap the cue between them.
"""

import math
import re
import unicodedata

from dubbing.languages import LANGUAGES

DIALOGUE_SIZE = 0.054  # of the picture's height
SIGN_SIZE = 0.042
BURNED_LINE = 0.05  # half the height of a burned-in caption's line, with its box
BURNED_SLOTS = (0.17, 0.6, 0.45, 0.3)  # tops to try when captions or signs fill the top and the bottom
PLACES = {"over": 5, "above": 2, "below": 8, "left": 6, "right": 4, "page": 7}


def finite(value):
    """A finite number, and not true or false."""
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def span_problems(entry, label):
    """Check the time window shared by lines, captions, signs and layout entries."""
    problems = [f"{label}.{key} must be a finite number" for key in ("start", "end") if not finite(entry.get(key))]
    if not problems and (entry["start"] < 0 or entry["end"] <= entry["start"]):
        problems.append(f"{label} needs 0 <= start < end")
    return problems


def sign_problems(signs):
    """What stops a part's "signs" from being drawn, a remark each: [] when all can be.
    A sign that cannot be laid out otherwise fails in assembly, after every render."""
    if not isinstance(signs, list):
        return ["signs must be a list"]

    def boxed(box):
        return (
            isinstance(box, list)
            and len(box) == 4
            and all(finite(v) for v in box)
            and 0 <= box[0] < box[2] <= 1
            and 0 <= box[1] < box[3] <= 1
        )

    problems = []
    for i, sign in enumerate(signs):
        label = f"signs[{i}]"
        if not isinstance(sign, dict):
            problems.append(f"{label} must be an object")
            continue
        problems += span_problems(sign, label)
        if not isinstance(sign.get("text"), str) or not sign["text"].strip():
            problems.append(f"{label}.text must be nonblank text")
        for key in ("box", "box_end"):
            if (key == "box" or sign.get(key) is not None) and not boxed(sign.get(key)):
                problems.append(f"{label}.{key} must be [x0, y0, x1, y1], picture fractions with x0 < x1 and y0 < y1")
        place = sign.get("place", "over")
        if not isinstance(place, str) or place not in PLACES:
            problems.append(f"{label}.place must be one of {', '.join(PLACES)}")
        seen = sign.get("seen")
        if seen is not None and not (
            isinstance(seen, list) and len(seen) == 2 and all(finite(t) for t in seen) and seen[0] <= seen[1]
        ):
            problems.append(f"{label}.seen must be [t0, t1], the times of its two boxes")
        for key in ("size", "width"):
            if sign.get(key) is not None and not (finite(sign[key]) and sign[key] > 0):
                problems.append(f"{label}.{key} must be a number above 0")
    return problems


def layout_problems(entries):
    """What is wrong with a part's "subtitle_layout": [] when it can be used."""
    if not isinstance(entries, list):
        return ["subtitle_layout must be a list"]
    problems = []
    for i, entry in enumerate(entries):
        label = f"subtitle_layout[{i}]"
        if not isinstance(entry, dict):
            problems.append(f"{label} must be an object")
            continue
        problems += span_problems(entry, label)
        if not finite(entry.get("top")) or not 0 <= entry["top"] <= 1:
            problems.append(f"{label}.top must be a finite picture-height fraction from 0 to 1")
        left, right = entry.get("left", 0), entry.get("right", 1)
        if not (finite(left) and finite(right) and 0 <= left < right <= 1):
            problems.append(f"{label} needs finite picture-width fractions with 0 <= left < right <= 1")
    return problems


def ems(line, latin):
    """A line's width in ems: a full-width character (kana, kanji) is one em, others `latin`."""
    return sum(1.0 if unicodedata.east_asian_width(c) in "WF" else latin for c in line)


def ass_time(t):
    cs = round(max(t, 0) * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def escape(text):
    """Plain text for an event: braces would start override tags. An empty line stays, one at a time."""
    text = text.replace("{", "(").replace("}", ")").replace("\\n", "\n")
    text = re.sub(r"[^\S\n]*\n[^\S\n]*", "\n", text.strip())
    return re.sub(r"\n{2,}", "\n\n", text).replace("\n", r"\N")


def header(w, h, lang="en"):
    m, d, s = round(h * 0.03), round(h * DIALOGUE_SIZE), round(h * SIGN_SIZE)
    out = max(2, round(h / 360))
    font = LANGUAGES[lang].FONT
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Dialogue,{font},{d},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,{out},1,2,{m * 2},{m * 2},{round(h * 0.045)},1
Style: Sign,{font},{s},&H00FFFFFF,&H000000FF,&H00301A0A,&H80000000,-1,0,0,0,100,100,0,0,1,{out},1,5,{m},{m},{m},1
Style: SignBoxed,{font},{s},&H00FFFFFF,&H000000FF,&H30141414,&H00000000,0,0,0,0,100,100,0,0,3,{out * 3},0,5,{m},{m},{m},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def extent(lines, size, w, h, room=None):
    """An estimate of the text's (width, height): Arial bold averages about half
    an em a character (a Japanese character takes a whole em), and the renderer
    wraps a line wider than its room (the picture's width unless given)."""
    widths = [ems(l, 0.55) * size for l in lines]
    room = room or w - 2 * h * 0.03
    return min(max(widths), room), sum(-(-wd // room) or 1 for wd in widths) * size * 1.2


def anchor(box, place, size, lines, w, h, room=None):
    """(alignment, x, y) for text placed by a box, kept on screen."""
    x0, y0, x1, y1 = box[0] * w, box[1] * h, box[2] * w, box[3] * h
    gap = size * 0.3
    an = PLACES[place]
    x, y = {
        5: ((x0 + x1) / 2, (y0 + y1) / 2),
        2: ((x0 + x1) / 2, y0 - gap),
        8: ((x0 + x1) / 2, y1 + gap),
        6: (x0 - gap, (y0 + y1) / 2),
        4: (x1 + gap, (y0 + y1) / 2),
        7: (x0, y0),
    }[an]
    m = h * 0.03
    tw, th = extent(lines, size, w, h, room)
    left = {4: x, 7: x, 6: x - tw}.get(an, x - tw / 2)
    top = {2: y - th, 7: y, 8: y}.get(an, y - th / 2)
    x += min(max(left, m), max(w - m - tw, m)) - left
    y += min(max(top, m), max(h - m - th, m)) - top
    return an, x, y


def room(sign, w):
    """The width a sign's text wraps in, if not the picture's."""
    if sign.get("width"):
        return sign["width"] * w
    return (sign["box"][2] - sign["box"][0]) * w if sign.get("place") == "page" else None


def layout(sign, w, h):
    """(size, text, lines, alignment, x, y) of a sign."""
    size = h * SIGN_SIZE * sign.get("size", 1.0)
    text = escape(sign["text"])
    lines = text.split("\\N")
    place = sign.get("place", "over")
    if place not in PLACES:
        raise ValueError(f"sign at {sign['start']:.2f}: place {place!r} is not one of {', '.join(PLACES)}")
    return (size, text, lines) + anchor(sign["box"], place, size, lines, w, h, room(sign, w))


def margins(an, x, width, w):
    """MarginL and MarginR that make a positioned text wrap within `width` around x."""
    left = {4: x, 7: x, 6: x - width}.get(an, x - width / 2)
    return max(0, round(left)), max(0, round(w - left - width))


def sign_rects(sign, w, h):
    """Where a sign's English is, and its original: [(x0, y0, x1, y1)] in
    pixels, at its start and its end."""
    size, _, lines, an, x, y = layout(sign, w, h)
    tw, th = extent(lines, size, w, h, room(sign, w))
    out = []
    for box in [sign["box"]] + ([sign["box_end"]] if sign.get("box_end") else []):
        _, x, y = anchor(box, sign.get("place", "over"), size, lines, w, h, room(sign, w))
        left = {4: x, 7: x, 6: x - tw}.get(an, x - tw / 2)
        top = {2: y - th, 7: y, 8: y}.get(an, y - th / 2)
        out.append((left, top, left + tw, top + th))
        out.append((box[0] * w, box[1] * h, box[2] * w, box[3] * h))
    return out


def dialogue_rect(text, w, h, top=False):
    """Where a line of dialogue shows, bottom centre (or top centre)."""
    size, m = h * DIALOGUE_SIZE, h * 0.045
    lines = escape(text).split("\\N")
    widths = [ems(l, 0.5) * size for l in lines]
    room = w - 4 * h * 0.03
    tw, th = min(max(widths), room), sum(-(-wd // room) or 1 for wd in widths) * size * 1.2
    y0 = m if top else h - m - th
    return (w - tw) / 2, y0, (w + tw) / 2, y0 + th


def meets(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def sign_event(sign, w, h):
    size, text, lines, an, x, y = layout(sign, w, h)
    tags = f"\\an{an}"
    end_box = sign.get("box_end")
    x2, y2 = x, y
    if end_box:
        _, x2, y2 = anchor(end_box, sign.get("place", "over"), size, lines, w, h, room(sign, w))
    if (round(x), round(y)) != (round(x2), round(y2)):
        when = ""
        if sign.get("seen"):
            t1, t2 = (max(0, round((t - sign["start"]) * 1000)) for t in sign["seen"])
            when = f",{t1},{t2}"
        tags += f"\\move({x:.0f},{y:.0f},{x2:.0f},{y2:.0f}{when})"
    else:
        tags += f"\\pos({x:.0f},{y:.0f})"
    if sign.get("size", 1.0) != 1.0:
        tags += f"\\fs{size:.0f}"
    ml, mr = margins(an, x, room(sign, w), w) if room(sign, w) else (0, 0)
    style = "SignBoxed" if sign.get("boxed") else "Sign"
    return f"Dialogue: 1,{ass_time(sign['start'])},{ass_time(sign['end'])},{style},,{ml},{mr},0,,{{{tags}}}{text}"


def burned_rects(events, w, h):
    """[(start, end, [rect])] of subs.json's caption events: a band across the
    picture, since only a caption's centre is recorded."""
    return [
        (e["start"], e["end"], [(0, (e["y"] - BURNED_LINE) * h, w, (e["y"] + BURNED_LINE) * h)])
        for e in events
        if finite(e.get("y"))
    ]


def placements(dialogue, w, h, signs, burned):
    """The tag that places each line of dialogue clear of the signs and burned-in
    captions shown with it, or where it covers them for the shortest time."""
    near = [
        [(min(b, z) - max(a, y), r) for y, z, rs in signs + burned if min(b, z) - max(a, y) > 0.05 for r in rs]
        for a, b, _ in dialogue
    ]
    captioned = [any(min(b, z) - max(a, y) > 0.05 for y, z, _ in burned) for a, b, _ in dialogue]

    def covered(rect, rects):
        return sum(shown for shown, r in rects if meets(rect, r))

    def places(text, slots):
        """{tag: rect}: the bottom, the top and, beside a burned-in caption, the places between."""
        x0, y0, x1, y1 = top = dialogue_rect(text, w, h, top=True)
        out = {"": dialogue_rect(text, w, h), "{\\an8}": top}
        for y in slots:
            out[f"{{\\an8\\pos({w / 2:.0f},{y * h:.0f})}}"] = (x0, y * h, x1, y * h + y1 - y0)
        return out

    under = sum(
        c and covered(dialogue_rect(t, w, h), rects) > 0 for c, (_, _, t), rects in zip(captioned, dialogue, near)
    )
    home = "{\\an8}" if under * 2 > len(dialogue) else ""
    tags = []
    for (_, _, text), rects, captions in zip(dialogue, near, captioned):
        cost = {tag: covered(rect, rects) for tag, rect in places(text, BURNED_SLOTS if captions else ()).items()}
        # The first of the best, in this order: the usual place, the other one, those between.
        tags.append(min(cost, key=lambda tag: (cost[tag], tag != home)))
    return tags


def write(path, w, h, dialogue=(), signs=(), lang="en", subtitle_layout=(), burned=()):
    """dialogue: [(start, end, text)]; signs: sign dicts in the file's time; lang:
    the language they're in; burned: subs.json events in the file's time. A line of
    dialogue that would cover a sign or a burned-in caption shown with it moves
    where it is clear (placements). Timed subtitle_layout entries
    override that placement for intersecting cues; the last matching entry wins.
    Apply these to the cues after their reading time has been extended."""
    dialogue = list(dialogue)
    rects = [(s["start"], s["end"], sign_rects(s, w, h)) for s in signs]
    events = []
    for (a, b, t), tags in zip(dialogue, placements(dialogue, w, h, rects, burned_rects(burned, w, h))):
        ml, mr = 0, 0
        explicit = next((s for s in reversed(subtitle_layout) if min(b, s["end"]) > max(a, s["start"])), None)
        if explicit is not None:
            left, right = explicit.get("left", 0), explicit.get("right", 1)
            ml, mr = round(w * left), round(w * (1 - right))
            x = w * (left + right) / 2
            tags = f"{{\\an8\\pos({x:.0f},{h * explicit['top']:.0f})}}"
        events.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Dialogue,,{ml},{mr},0,," + tags + escape(t))
    events += [sign_event(s, w, h) for s in sorted(signs, key=lambda s: s["start"])]
    with open(path, "w", encoding="utf-8-sig", newline="\n") as f:
        f.write(header(w, h, lang) + "\n".join(events) + "\n")
