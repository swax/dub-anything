"""Change rows in several parts' script.txt from one list of edits.

scripts/dub.py edit <slug> <list> [--folder <folder>]

The list names a part on a line of its own, then gives an edit a line: the start of
the row as it stands, =>, and what becomes of it.

  05
  12.4 => ~ Where have you been?              other words in the same window
  31.08 => @ 31.3 33.1                        another window for the same words
  33.4 => @ 33.5 34.9 ~ Come in.              both
  40.2 => + listen=mumbled; line_ref=false    fields set in the last column (listen= clears one)
  44.2 => 44.2 45 anna | ねえ | Say! // 45.1 47 ben | 何? | What is it?
                                              other rows in its place, // between them
  50.1 =>                                     no row
  cap 61 => ~ Hello                           a row that isn't spoken goes by its first word too

# starts a remark. Either every edit is made or none is: a row that isn't there, that two
rows start with, or that scripts/dub.py write couldn't read leaves all the files alone.
--folder is where parts/NN/script.txt are when it isn't the job's own folder.
"""

import re

from dubbing import core
from dubbing.jobs.script_rows import EXTRA, WINDOW, RowError, row, short, spread

PART = re.compile(r"\d{1,3}")


def name(text):
    """What a row goes by: its first word unless it is spoken, and its start. None for a row without one."""
    words = text.split("|")[0].split()
    kind = words.pop(0) if words and not words[0][0].isdigit() else ""
    try:
        return kind, float(words[0].partition("+")[0])
    except (IndexError, ValueError):
        return None


def changed(old, piece):
    """One row of an edit: the old one with other words (~), window (@) or fields (+), or a new one as it is."""
    sign, rest = piece[0], piece[1:].strip()
    if sign not in "~@+":
        return piece
    columns = [c.strip() for c in old.split("|")]
    if taken := short(columns) and len(columns) > 1:  # from the draft: only its first column holds a window
        columns = spread(columns)
    if sign == "+":
        columns += [""] * (4 - len(columns))
        fields = dict(item.partition("=")[::2] for item in EXTRA.split(columns[3]) if item.strip())
        for item in EXTRA.split(rest):
            field, _, setting = (x.strip() for x in item.partition("="))
            fields[field] = setting
        columns[3] = "; ".join(f"{field}={setting}" for field, setting in fields.items() if setting)
        return " | ".join(columns if columns[3] else columns[:3])
    if sign == "@":
        times, words, rest = rest.partition("~")
        head, first = columns[0].split(), 1 if name(old)[0] else 0
        if len(times.split()) != 2:
            raise RowError(f"expected @ and two times: {piece}")
        if taken:
            head = [head[0], "-".join(times.split()), *(word for word in head[1:] if not WINDOW.fullmatch(word))]
        else:
            head[first : first + 2] = times.split()
        columns[0], rest = " ".join(head), rest.strip()
        if not words:
            return " | ".join(columns if columns[-1] else columns[:3])
    if not rest or len(columns) < 3:
        raise RowError(f"no words to change: {piece}")
    columns[2] = rest
    return " | ".join(columns if columns[-1] else columns[:3])


def edited(text, edits):
    """A script's rows after its edits, (row, what becomes of it) in order."""
    rows = text.splitlines()
    for at, new in edits:
        wanted = name(at)
        found = [i for i, r in enumerate(rows) if wanted and name(r) == wanted]
        if len(found) != 1:
            raise RowError(f"{len(found) or 'no'} rows start at {at}")
        old = rows[found[0]]
        fresh = [changed(old, piece.strip()) for piece in new.split(" // ")] if new else []
        for r in fresh:
            try:
                row(r, "original")
            except RowError as error:
                raise RowError(f"{at}: {error}: {r}") from None
        rows[found[0] : found[0] + 1] = fresh
    return "\n".join(rows) + "\n"


def read(text):
    """{part: its edits} from a list."""
    parts, edits = {}, None
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if PART.fullmatch(line):
            edits = parts.setdefault(f"{int(line):02d}", [])
            continue
        at, arrow, new = line.partition("=>")
        if not arrow or edits is None:
            raise RowError(f"line {number}: expected a part's number or <start> => <change>: {line}")
        edits.append((at.strip(), new.strip()))
    return parts


def cmd_edit(args):
    folder = args.folder or core.job_dir(args.slug)
    done, wrong = {}, []
    try:
        parts = read(args.edits.read_text(encoding="utf-8"))
    except RowError as error:
        raise SystemExit(f"{error}\nnothing changed") from None
    for nn, edits in parts.items():
        path = folder / "parts" / nn / "script.txt"
        text = core.read_text(path)
        try:
            if text is None:
                raise RowError(f"no {path}")
            done[path] = edited(text, edits)
        except RowError as error:
            wrong.append(f"part {nn}: {error}")
    if wrong:
        raise SystemExit("\n".join([*wrong, "nothing changed"]))
    for path, text in done.items():
        core.save_text(path, text, newline="\n")
    print(f"{sum(map(len, parts.values()))} edits made in part{'s' * (len(parts) != 1)} {' '.join(parts)}")
    if folder == core.job_dir(args.slug):
        print(f"next: scripts/qa.py check {' '.join(f'{args.slug}-{nn}' for nn in parts)}")
