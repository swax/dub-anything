"""A part's script as rows of plain text: quicker to write, read and compare than JSON.

scripts/dub.py write <part> [<part> ...] [--force]   <part>/script.txt -> <part>/script.json
scripts/dub.py write <part> ... --draft              print the draft as rows to translate
scripts/dub.py write <part> ... --export             <part>/script.json -> <part>/script.txt

A row a line, its columns apart by |, times in seconds within the part:

  # a remark for yourself
  <start> <end> <voice> | <original> | <line> | key=value; key=value
  cap <start> <end> | <original> | <text> | ...               speech left in the original, subtitled
  sign <start> <end> <x0,y0,x1,y1> | <original> | <text> | ...   text in the picture (\\n breaks a line)
  free <start> <end> [<fade>]                                 a song under the dialogue (voice_free)
  layout <start> <end> | top=0.19; left=0.68; right=0.97      where subtitles go (subtitle_layout)
  render key=value                                            one render setting

A row with a single time takes the rest from the line the draft starts then, and only
says what the draft can't know or got wrong:

  4.5 anna | Welcome back! | listen=mumbled       its window and its original words
  4.5 4.4-6.2 anna | おかえり | Welcome back!       another window (-6.2 or 4.4- for one end), other words
  4.5+7.1 anna | Welcome back, I missed you.      the drafted lines from 4.5 to 7.1 as one
  4.5 cap | Hello                                 left in the original, subtitled
  4.5 -                                           left in the original
Beside such rows every drafted line needs one, or a whole row over at least half of it.

The last column is optional and takes the fields of docs/reference/script-format.md:
`take=2; line_ref=false; listen=mumbled`. A value is read as JSON when it is JSON (a
number, true, a list), else as text. A misspelt field stops the part, with its row.

Written for you: the render settings of a new actor part, each used voice's fallback
from the cast (cast.py voices add --fallback-of), a `take` for a line its voice says
again in the same words, and `say` for a line with a word from the job's say.txt
(say_list), which spells names the way the voices should say them. The part is not marked ready: qa.py check does that. When only
`sign` or `layout` rows changed, the dialogue stays as it is, with its ready mark.

What no row writes stays as script.json has it: a render setting without a row, signs
put there by media.py signs --set, room_tone and any other field. script.json keeps a
stamp of what the rows did write. One without it, or with those edited since (a window
moved by audio.py edges doesn't count), is only replaced with --force; --export turns
it into rows first. Rows changed or refused since the last write keep the part from
being marked ready (unwritten).

--draft puts what is known about a line in a remark under it: how much of the translation
fills the time the actor speaks, spaces and punctuation counted, and the most the line
has room for (lengths.budgets: OmniVoice's own rule, with the original as the reference),
the speaker the cast's embeddings suggest, what the second recognisers heard where they
differ (audio.py second), the stretches of speech around a pause inside it (two speakers
in one line, or a place to split it) and the shots it is seen in, by the time each
starts, as media.py frames --shots stamps them. Speech that no line holds gets a remark too.
"""

import itertools
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dubbing import core
from dubbing.casting import voices
from dubbing.casting.voicecast import character, load_voices
from dubbing.fileops import json_sha256
from dubbing.jobs import directed_script, job_state, say_list
from dubbing.languages import LANGUAGES, PAIRS
from dubbing.media import shots
from dubbing.rendering import lengths

REMARKS = set(core.REMARKS)
FIELDS = {
    "line": REMARKS
    | {"take", "line_ref", "fallback_voice", "ref_prefix", "actor_end", "speed", "text_us", "instruct"}
    | {"effect", "attenuate_db", "subtitle", "say"},
    "cap": REMARKS | {"subtitle", "voice"},
    "sign": REMARKS | {"place", "box_end", "seen", "size", "width", "boxed"},
    "layout": {"top", "left", "right"},
}
LISTS = {"line": "lines", "cap": "captions", "sign": "signs", "free": "voice_free", "layout": "subtitle_layout"}
PICTURE = {"signs", "subtitle_layout"}  # the lists that no voice speaks
EXTRA = re.compile(r";\s*(?=[a-z_]+=)")  # a remark may hold a semicolon of its own
FIELD = re.compile(r"[a-z_]+=")
NUMBER = re.compile(r"\d+(?:\.\d+)?")
START = re.compile(rf"({NUMBER.pattern})(?:\+({NUMBER.pattern}))?")  # 4.5, or 4.5+7.1 for all from one to the other
WINDOW = re.compile(rf"(?!-$)({NUMBER.pattern})?-({NUMBER.pattern})?")  # 4.4-6.2, or one end of it
UNSPACED = {"ja", "zh", "yue"}  # languages in which two lines made one take no space between them


class RowError(ValueError):
    pass


def value(text):
    """A setting as JSON when it is JSON, else as the text it is."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def extras(column, kind):
    """The fields of a row's last column."""
    found = {}
    for item in EXTRA.split(column) if column.strip() else []:
        key, eq, text = item.partition("=")
        key = key.strip()
        if not eq or key not in FIELDS[kind]:
            raise RowError(f"unknown field {key!r} (known: {', '.join(sorted(FIELDS[kind]))})")
        # A remark, or words to speak or show, stay text even when they look like a number.
        words = key in REMARKS or key in ("text_us", "subtitle", "say", "instruct")
        found[key] = text.strip() if words else value(text.strip())
    return found


def seconds(texts):
    try:
        return [float(t) for t in texts]
    except ValueError:
        raise RowError(f"expected times in seconds, got {' '.join(texts)!r}") from None


def short(columns):
    """Whether a row names a line of the draft by its start alone."""
    head = columns[0].split()
    return bool(head and START.fullmatch(head[0])) and not (len(head) > 1 and NUMBER.fullmatch(head[1]))


def spread(columns):
    """A short row's columns as its head, the original (empty: the draft's), the text and the fields."""
    head, *rest = columns
    if not 1 <= len(rest) <= 3:
        raise RowError(f"expected | text, with the original before it or fields after, got {len(columns)} columns")
    if len(rest) == 1 or (len(rest) == 2 and FIELD.match(rest[1])):
        rest = ["", *rest]
    return [head, *rest, *[""] * (3 - len(rest))]


class Drafted:
    """The draft's lines, for the rows that name one by its start."""

    def __init__(self, lines, source):
        self.lines, self.source, self.answered = lines, source, set()

    def at(self, start, last=False):
        near = [i for i, line in enumerate(self.lines) if abs(line["start"] - start) < 0.006]
        if not near:
            raise RowError(f"no line of the draft starts at {start:g}" if self.lines else "no draft to take it from")
        # Lines that start together are answered in turn.
        return near[-1] if last else next((i for i in near if i not in self.answered), near[0])

    def take(self, first, final):
        """The lines from one start to another, which no other row may name."""
        i = self.at(first)
        j = i if final is None else self.at(final, last=True)
        if j < i:
            raise RowError(f"{final:g} comes before {first:g}")
        named = set(range(i, j + 1))
        if named & self.answered:
            raise RowError("the draft's line has a row already")
        self.answered |= named
        return self.lines[i : j + 1]

    def entry(self, columns):
        """A short row as (kind, entry), the kind None for speech left in the original."""
        start, *rest = columns[0].split()
        kind, ends, names = "line", (None, None), []
        for word in rest:
            if window := WINDOW.fullmatch(word):
                ends = window.groups()
            elif word in ("cap", "-"):
                kind = word
            else:
                names.append(word)
        if len(names) != (kind == "line"):
            raise RowError("expected one voice" if kind == "line" else f"expected no voice beside {kind}")
        if kind == "-" and len(columns) > 1:
            raise RowError("a line left in the original has no text (cap subtitles it)")
        said = spread(columns) if kind != "-" else None
        took = self.take(*(None if t is None else float(t) for t in START.fullmatch(start).groups()))
        if kind == "-":
            return None, None
        window = [took[0]["start"], took[-1]["end"]]
        entry = dict(zip(("start", "end"), (own if new is None else float(new) for new, own in zip(ends, window))))
        if names:
            entry["voice"] = names[0]
        between = "" if self.source in UNSPACED else " "
        if original := said[1] or between.join(core.said(line, self.source) for line in took):
            entry[self.source] = original
        return kind, {**entry, "text": said[2], **extras(said[3], kind)}

    def forgotten(self, entries):
        """The drafted lines that have no row, when some have a short one."""

        def covered(line):
            shared = (min(e["end"], line["end"]) - max(e["start"], line["start"]) for e in entries)
            return sum(s for s in shared if s > 0) >= (line["end"] - line["start"]) / 2

        rest = [line for i, line in enumerate(self.lines) if self.answered and i not in self.answered]
        return [f"{r['start']:g} {r['end']:g} | {core.said(r, self.source)}" for r in rest if not covered(r)]


def row(text, source, drafted=None):
    """One row as (kind, entry): a kind of LISTS, "render" with its (key, value), or None for a
    line of the draft left in the original. Without the draft, a short row's entry only shows
    that it can be read."""
    columns = [c.strip() for c in text.split("|")]
    head = columns[0].split()
    if short(columns):
        times = sorted(float(t) for t in START.fullmatch(head[0]).groups() if t)
        return (drafted or Drafted([{"start": t, "end": t} for t in times], source)).entry(columns)
    kind = head[0] if head[0] in (*LISTS, "render") and head[0] != "line" else "line"
    if kind == "render":
        key, eq, setting = text.split(None, 1)[1].partition("=") if len(head) > 1 else ("", "", "")
        if not eq:
            raise RowError("expected render key=value")
        return kind, (key.strip(), value(setting.strip()))
    times = head[:2] if kind == "line" else head[1:3]
    rest = head[2:] if kind == "line" else head[3:]
    if len(times) < 2:
        raise RowError("expected a start and an end")
    start, end = seconds(times)
    entry = {"start": start, "end": end}
    if kind == "free":
        return kind, {**entry, **({"fade": seconds(rest)[0]} if rest else {})}
    if kind == "layout":
        return kind, {**entry, **extras(columns[1] if len(columns) > 1 else "", kind)}
    if not 3 <= len(columns) <= 4:
        raise RowError(f"expected | original | text | fields, got {len(columns)} columns")
    if len(rest) != (0 if kind == "cap" else 1):
        raise RowError({"line": "expected one voice", "cap": "expected only times", "sign": "expected one box"}[kind])
    if kind == "line":
        entry["voice"] = rest[0]
    if columns[1]:
        entry[source] = columns[1]
    entry["text"] = columns[2]
    if kind == "sign":
        entry["text"] = entry["text"].replace("\\n", "\n")
        entry["box"] = seconds(rest[0].split(","))
    return kind, {**entry, **extras(columns[3] if len(columns) > 3 else "", kind)}


def fallbacks(used, cast):
    """Each used voice's fallback reference in the cast, by voice: a conversation before
    any other register, the job's own before a borrowed one (load_voices lists its own first)."""
    found = {}
    for key in sorted(cast, key=lambda key: cast[key].get("register") != "conversation"):
        base = character(key, cast)
        if base != key and base in used:
            found.setdefault(base, key)
    return found


def spoken(line):
    """What tells one take from another: who speaks, and the words as sounded."""
    return line["voice"], re.sub(r"\W+", " ", line["text"].lower()).strip()


def number_takes(lines):
    """A voice's line said again in the same words gets the next free take number."""
    taken = {}
    for line in lines:
        taken.setdefault(spoken(line), set()).add(line.get("take"))
    seen = set()
    for line in lines:
        key = spoken(line)
        if key in seen and "take" not in line:
            line["take"] = next(n for n in range(2, len(lines) + 2) if n not in taken[key])
            taken[key].add(line["take"])
        seen.add(key)


def say_of(part):
    """What the job's say.txt lists: {as written: as said}."""
    slug = core.job_of(part)
    try:
        return say_list.read(core.read_text(core.job_dir(slug) / say_list.FILE) if slug else None)
    except ValueError as error:
        raise RowError(str(error)) from None


def add_say(lines, say):
    """Give a line with a listed word its spelling for the voice."""
    for line in lines:
        if "say" not in line and say_list.used(line["text"], say):
            line["say"] = say_list.respelled(line["text"], say)


def new_render(pair):
    """The render settings a new part in the actor's voice starts from (docs/directing/render.md)."""
    return {
        "line_ref": PAIRS[pair]["line_ref"],
        "ref_prefix": False,
        "fill": True,
        "dips": True,
        "cast_lines": True,
        "predict_speed": True,
    }


def build(text, pair, cast, say=None, draft=()):
    """script.json's content from the rows, `say` being the job's list of words to respell
    for the voice and `draft` the drafted lines short rows name. RowError lists every row
    that can't be read."""
    out = {name: [] for name in LISTS.values()}
    settings, wrong, drafted = {}, [], Drafted(draft, pair[0])
    for number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        try:
            kind, entry = row(raw.strip(), pair[0], drafted)
            if kind is None:
                continue
            if kind == "line" and entry["voice"] not in cast:
                raise RowError(f"no voice {entry['voice']!r} in the cast")
            if kind in ("line", "cap", "sign") and not entry["text"]:
                raise RowError("no translation yet")
        except RowError as error:
            wrong.append(f"row {number}: {error}: {raw.strip()}")
            continue
        if kind == "render":
            settings[entry[0]] = entry[1]
        else:
            out[LISTS[kind]].append(entry)
    wrong += [f"no row for the draft's {line}" for line in drafted.forgotten(out["lines"] + out["captions"])]
    if wrong:
        raise RowError("\n".join(wrong))
    for entries in out.values():
        entries.sort(key=lambda e: e["start"])
    number_takes(out["lines"])
    add_say(out["lines"], say or {})
    script = {name: entries for name, entries in out.items() if entries or name == "lines"}
    if out["lines"]:
        script["render"] = new_render(pair)
        if found := fallbacks({line["voice"] for line in out["lines"]}, cast):
            script["render"]["fallback_voices"] = found
        script["render"].update(settings)
    elif settings:
        raise RowError("render settings need spoken lines")
    return script


def written(script, text):
    """The lists and render settings that rows write into the script built from them. A
    default is no row's: it gives way to what script.json has."""
    settings = set(re.findall(r"^\s*render\s+(\w+)\s*=", text, re.M)) | {"fallback_voices"}
    return {name for name in LISTS.values() if name in script} | settings & set(script.get("render", {}))


def stamp(script, names):
    """A fingerprint of the lists among `names`, window times aside: audio.py edges moves those."""
    content = {
        name: [{k: v for k, v in e.items() if name != "lines" or k not in ("start", "end")} for e in script[name]]
        for name in LISTS.values()
        if name in names and script.get(name)
    }
    return json_sha256(content)[:12]


def drafted_lines(part):
    """What the part's draft holds, for its short rows."""
    return core.load_json(core.part_dir(part) / "draft.json", {}).get("lines", [])


def text_stamp(text, say=None, draft=()):
    """A fingerprint of rows as they are written, remarks and spacing aside, of how the
    listed words in them are said and, when a row is short, of the draft's own."""
    rows = [" ".join(row.split()) for row in text.splitlines()]
    kept = [row for row in rows if row and not row.startswith("#")]
    taken = [[v for k, v in line.items() if k in ("start", "end", *LANGUAGES)] for line in draft]
    taken = taken if any(short(row.split("|")) for row in kept) else []
    return json_sha256(kept + sorted(map(list, say_list.used("\n".join(kept), say or {}).items())) + taken)[:12]


def stamps(script, text, say=None, draft=()):
    """What script.json remembers of the rows it was built from: their stamp, one of all
    but the text in the picture, with the window times as written, the rows' own, and
    what they write."""
    heard, names = {k: v for k, v in script.items() if k not in PICTURE}, written(script, text)
    return f"{stamp(script, names)} {json_sha256(heard)[:12]} {text_stamp(text, say, draft)} {','.join(sorted(names))}"


def unwritten(part, script):
    """What to fix when script.txt no longer says what script.json (None: there is none) was
    written from: the rows, or how say.txt spells a word in them, were changed and not
    written, or refused. Nothing otherwise, or without such rows."""
    text = core.read_text(core.part_dir(part) / "script.txt")
    kept = ("" if script is None else script.get("rows", "")).split(" ")
    if text is None or (script is not None and len(kept) < 3):
        return []
    try:
        if script is not None and kept[2] == text_stamp(text, say_of(part), drafted_lines(part)):
            return []
    except RowError as error:
        return [str(error)]
    return [f"script.txt has changed since script.json was written from it: scripts/dub.py write {part}"]


def write(part, force=False):
    """Build a part's script.json from its rows. Returns it, or raises RowError and writes nothing."""
    folder = core.part_dir(part)
    rows, target = folder / "script.txt", folder / "script.json"
    old, cast = core.load_json(target), load_voices()
    if not rows.exists():
        raise RowError(f"no {rows}")
    text = rows.read_text(encoding="utf-8")
    say, draft = say_of(part), drafted_lines(part)
    script = build(text, pair_of(part), cast, say, draft)
    now, was = stamps(script, text, say, draft).split(" "), (old or {}).get("rows", "").split(" ")
    names = written(script, text)
    # A stamp from before it named what the rows wrote speaks for every list.
    before = set(was[3].split(",")) if len(was) > 3 else names.union(LISTS.values())
    ours = before | names
    if old is not None and was[0] != stamp(old, ours):
        if not force:
            raise RowError(
                "script.json was edited by hand: --export turns it into rows, --force replaces it with these"
            )
        was, ours = [], names.union(LISTS.values())
    if was[1:2] == now[1:2] and names <= before | PICTURE:
        # Only the text in the picture changed: the dialogue stays as it was checked.
        script = {**old, **{name: script.get(name) for name in PICTURE & ours}}
        script = {name: value for name, value in script.items() if value is not None}
    elif old is not None:
        if "render" in script:
            script["render"].update((k, v) for k, v in old.get("render", {}).items() if k not in ours)
        script |= {name: v for name, v in old.items() if name not in ours | {"render", "ready"}}
    if problems := directed_script.ready_problems(script, cast):
        raise RowError("\n".join(problems))
    script["rows"] = " ".join(now)
    core.save_json(target, script)
    return script


def summary(script):
    """What a script holds, in a line, and the voices it speaks in without a fallback in another."""
    made = ", ".join(f"{len(script[name])} {name}" for name in LISTS.values() if script.get(name))
    said = f"{made or 'original audio'}{' (still ready)' if script.get('ready') else ''}"
    backed = script.get("render", {}).get("fallback_voices", {})
    if bare := sorted({line["voice"] for line in script["lines"]} - set(backed)):
        said += f"\n  no fallback voice in the cast for {', '.join(bare)}"
    return said


def rows_of(script, pair, cast, say=None):
    """What rows can hold of script.json, as rows that build() turns back into it."""
    source = pair[0]

    def shown(v):
        return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)

    def fields(entry, known):
        return "; ".join(f"{k}={shown(v)}" for k, v in entry.items() if k not in known)

    def columns(head, entry, known):
        text = entry["text"].replace("\n", "\\n")
        more = fields(entry, {"start", "end", "text", source, *known})
        return f"{head} | {entry.get(source, '')} | {text}" + (f" | {more}" if more else "")

    def span(entry):
        return f"{entry['start']:g} {entry['end']:g}"

    rows = []
    unnumbered = [{k: v for k, v in line.items() if k != "take"} for line in script["lines"]]
    number_takes(unnumbered)
    for line, plain in zip(script["lines"], unnumbered):
        automatic = {"take"} if line.get("take") == plain.get("take") else set()
        if "say" in line and line["say"] == say_list.respelled(line["text"], say):
            automatic.add("say")
        rows.append((line["start"], columns(f"{span(line)} {line['voice']}", line, {"voice", *automatic})))
    rows += [(c["start"], columns(f"cap {span(c)}", c, ())) for c in script.get("captions", [])]
    rows = [text for _, text in sorted(rows, key=lambda r: r[0])]
    for s in script.get("signs", []):
        rows.append(columns(f"sign {span(s)} {','.join(f'{v:g}' for v in s['box'])}", s, ("box",)))
    rows += [f"free {span(v)}" + (f" {v['fade']:g}" if "fade" in v else "") for v in script.get("voice_free", [])]
    rows += [f"layout {span(v)} | {fields(v, ('start', 'end'))}" for v in script.get("subtitle_layout", [])]
    if script["lines"]:
        usual = new_render(pair)
        if found := fallbacks({line["voice"] for line in script["lines"]}, cast):
            usual["fallback_voices"] = found
        for key, setting in script.get("render", {}).items():
            if key not in usual or usual[key] != setting:
                rows.append(f"render {key}={shown(setting)}")
    return "\n".join(rows) + "\n"


def phrases(spans, start, end, pause=0.25):
    """The speech inside a window, as the stretches its pauses leave."""
    found = []
    for a, b in spans:
        a, b = max(a, start - 0.1), min(b, end + 0.1)
        if b - a < 0.1:
            continue
        if found and a - found[-1][1] < pause:
            found[-1][1] = b
        else:
            found.append([a, b])
    return found


def shots_of(cuts, start, end):
    """The shots a window is seen in, by the time each starts (as media.py frames --shots stamps them)."""
    before = [t for t in cuts if t <= start + 0.1]
    return ", ".join(f"{t:.1f}" for t in [*before[-1:], *(t for t in cuts if start + 0.1 < t < end - 0.1)])


def draft_rows(draft, second, source, spans=(), cuts=(), budgets=()):
    """draft.json as rows with the translation left empty, and what else is known as remarks: how
    long a translation to write, other hearings, the pauses inside a line, the shots it is seen in
    and speech no line holds."""
    opinions = {(o["start"], o["end"]): o for o in (second or {}).get("lines", [])}
    rows, reached = [], 0.0

    def unheard(until):
        """Remarks for the speech between the lines so far and the next one."""
        for a, b in phrases(spans, reached + 0.1, until - 0.1):
            if b - a >= 0.3:
                shot = f"  shot {seen}" if (seen := shots_of(cuts, a, b)) else ""
                rows.append(f"#   speech {a:.2f}-{b:.2f} is in no line{shot}")

    for line, budget in itertools.zip_longest(draft["lines"], budgets):
        unheard(line["start"])
        reached = max(reached, line["end"])
        heard = line.get(source, "").replace("|", "/")
        rows.append(f"{line['start']:g} {line['end']:g} {line.get('voice') or '?'} | {heard} | ")
        about = [f"fits {budget[0]} letters, at most {budget[1]}"] if budget else []
        if "score" in line:
            rival = f", {line['alt']} {line['alt_score']:.2f}" if line.get("alt") else ""
            about.append(f"voice {line['score']:.2f}{rival}")
        for tag in ("recovered", "suspect", "lang", "maybe", "song"):
            if line.get(tag):
                about.append(tag if line[tag] is True else f"{tag} {line[tag]}")
        other = opinions.get((line["start"], line["end"]))
        if other and other[source] == line.get(source, ""):
            about += [f"{name}: {text}" for name, (text, apart) in other["heard"].items() if apart >= 0.15]
        if len(parted := phrases(spans, line["start"], line["end"])) > 1:
            about.append("speech " + ", ".join(f"{a:.2f}-{b:.2f}" for a, b in parted))
        if seen := shots_of(cuts, line["start"], line["end"]):
            about.append(f"shot {seen}")
        if about:
            rows.append("#   " + "  ".join(about))
    unheard(float("inf"))
    return "\n".join(rows)


def evidence(part, lines, pair):
    """A part's speech spans, the times its shots start and how much text each of the draft's
    lines has time for, as far as they can be had."""
    video = Path((core.segments_of(part) or {}).get("video", ""))
    vocals = core.vocals_wav(part)

    def heard(find, *args):
        try:
            return find(*args) if vocals.exists() else []
        except ImportError:  # no faster-whisper or OmniVoice in this Python
            return []

    with ThreadPoolExecutor(1) as side:
        looking = side.submit(shots.changes, video) if video.is_file() else None
        spans = heard(voices.speech, part)
        fits = heard(lengths.budgets, vocals, lines, spans, *pair)
        return spans, [0.0, *looking.result()] if looking else [], fits


def pair_of(part):
    """The part's language pair: its own once prepped, else its job's."""
    slug = core.job_of(part)
    if core.segments_of(part) or not slug:
        return core.langs(part)
    return job_state.job_langs(job_state.load_job(slug))


def cmd_write(args):
    failed = False
    for part in args.parts:
        folder = core.part_dir(part)
        pair = pair_of(part)
        rows, target = folder / "script.txt", folder / "script.json"
        try:
            if args.draft:
                draft = core.load_json(folder / "draft.json")
                if draft is None:
                    raise RowError("no draft yet")
                print(f"## {part}: {len(draft['lines'])} lines drafted")
                known = evidence(part, draft["lines"], pair)
                print(draft_rows(draft, core.load_json(folder / "second.json"), pair[0], *known))
                continue
            if args.export:
                old = core.load_json(target)
                if old is None:
                    raise RowError("no script.json")
                if rows.exists() and not args.force:
                    raise RowError("script.txt exists: --force replaces it")
                core.save_text(rows, rows_of(old, pair, load_voices(), say_of(part)))
                print(f"{part}: wrote {rows}")
                continue
            print(f"{part}: {summary(write(part, args.force))}")
        except RowError as error:
            failed = True
            print(f"{part}: not written\n  " + str(error).replace("\n", "\n  "))
    raise SystemExit(1 if failed else 0)
