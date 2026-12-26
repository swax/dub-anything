"""Every check a directed part needs before it renders, in one pass and one short report.

Usage: scripts/qa.py check <part> [<part> ...] [--ready] [--all] [--dry-run]

Run it after writing a part's script.json, instead of running audio.py edges --apply,
audio.py tails and qa.py fit (in each of the job's voices) one at a time. For each part:

  rows       script.json written from script.txt when its rows changed since (as `dub.py
             write` does); nothing else runs until every row can be read
  structure  what `dub_anything.py ready` would refuse; nothing else runs until it's fixed
  edges      audio.py edges --apply: the windows it moved (script.json is rewritten, so
             re-read the lines it names before editing them) and the edges it left alone;
             LEFT? is 100 ms or more of the original voice, still heard past a window
  echo       wet lines found by audio.py tails that have no "effect" yet
  <voice>    qa.py fit in each of the job's voices: flagged lines, each with the reason
             it falls back to the character's reference, and references whose pace or
             pitch is off

A part to subtitle gets its structure and reading speed only.

Lines marked "!" must be fixed before rendering: structural problems, OVER and
OVER?, "risk" on a window under 1 s (short English is stretched past what fill
can recover), and in subtitles FAST, LONG and SPLIT?. The rest are to review, not to
pad: SHORT?, LEFT?, risk, edges left alone, wet lines, fallbacks, reference reviews.
Only what needs a look is printed. --all also lists possible gaps in the
translation and strong disagreements between a draft voice match and the script.

--ready marks each part ready when nothing must be fixed (as `dub_anything.py
ready` does), so the run renders it: review the rest first. --dry-run leaves
the windows and script.json as they are. Exit 0 when nothing must be fixed, 2 otherwise.
"""

import argparse
import math
import sys

from dubbing import core
from dubbing.audio import edges, tails
from dubbing.casting import references
from dubbing.casting.voicecast import load_voices
from dubbing.core import base_part, load_json, part_dir
from dubbing.jobs import directed_script, script_rows
from dubbing.languages import LANGUAGES, pair_of
from dubbing.qa import fit
from dubbing.rendering.lengths import fit_rows, part_length

MUST_FIT = {"OVER", "OVER?"}
SHORT_WINDOW = 1.0  # s; "risk" on a window shorter than this is as good as OVER?
MUST_READ = {"FAST", "LONG", "SPLIT?"}  # docs/directing/subtitles.md: fix every one


def job_of(name):
    """The dub_anything job the part belongs to, or None for a part made by hand."""
    slug = core.job_of(base_part(name))
    return load_json(core.job_dir(slug) / "job.json") if slug else None


def fit_must(row):
    return row["flag"] in MUST_FIT or (row["flag"] == "risk" and row["window"] < SHORT_WINDOW)


def cast_disagreements(draft, script, cast):
    """Find a scored source phrase inside one directed turn that favors another known voice."""
    phrases = draft.get("lines", [])
    # A character may have been added after the draft was scored. Require evidence
    # that both candidates were in the original comparison.
    scored = {p.get(key) for p in phrases for key in ("voice", "alt")}
    for p in phrases:
        best, score, runner_up = p.get("voice"), p.get("score", 0), p.get("alt_score")
        if best not in cast or runner_up is None or score < 0.45 or score - runner_up < 0.15:
            continue
        start, end = p["start"], p["end"]
        if end - start < 0.75 or p.get("suspect") or p.get("song") or cast[best].get("register_of"):
            continue
        for i, line in enumerate(script["lines"]):
            actor = line["voice"]
            if line["start"] - 0.15 <= start and end <= line["end"] + 0.15:
                if actor in scored and best != actor and not cast[actor].get("register_of"):
                    yield i, start, end, actor, best, score, runner_up
                break


def source_gap_words(segments, script):
    """Group plausible word timings clear of both spoken lines and original-audio captions."""
    words = []
    for segment in segments.get("segments", []):
        for word in segment.get("words") or []:
            start, end, text = word.get("start"), word.get("end"), word.get("text")
            if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or not isinstance(text, str):
                continue
            # Aligners sometimes stretch one syllable across a long silence.
            if 0 <= start < end <= start + 2.2 and text.strip():
                words.append((start, end, text.strip()))
    if not words:
        return
    words.sort()
    cues = sorted((cue["start"], cue["end"]) for key in ("lines", "captions") for cue in script.get(key, []))
    joiner = LANGUAGES[pair_of(segments)[0]].JOIN
    previous_end = 0.0
    # The final open interval includes words after the last cue.
    for next_start, next_end in [*cues, (math.inf, math.inf)]:
        if next_start - previous_end >= 0.8:
            found = [
                (a, b, text)
                for a, b, text in words
                if a >= previous_end - 0.12
                and b <= next_start + 0.12
                and previous_end + 0.1 < (a + b) / 2 < next_start - 0.1
            ]
            if found:
                phrase = joiner.join(word for _, _, word in found)
                if any(char.isalnum() for char in phrase):
                    yield found[0][0], max(end for _, end, _ in found), phrase
        previous_end = max(previous_end, next_end)


def show(rows, show_all):
    """Print (mark, text, notes) rows that need a look (all with show_all), "!" on the ones to fix."""
    for marked, text, extra in rows:
        if marked or extra or show_all:
            print(f"{'!' if marked == 'must' else ' '} {text}")
            for note in extra:
                print(f"      {note}")


CHECKED = {}  # part -> its script as it was checked, which is the one --ready marks


def check_edges_and_echo(name, work, apply, show_all):
    moved, ends, joins = edges.analyse(name, apply)
    CHECKED[name] = load_json(work / "script.json")  # with its edges moved: what the rest checks
    messages = edges.messages(moved, ends, joins)
    heard = edges.outside(CHECKED[name], edges.vocals(name))
    # It follows the voice further than a "skip" or a "note" of the same edge, which it replaces.
    told = {(f"L{i:02d}", edge) for i, edge, *_ in heard}
    messages = [(fix, text) for fix, text in messages if fix or tuple(text.split()[1:3]) not in told]
    fixed = [text for fix, text in messages if fix]
    left = [text for fix, text in messages if not fix]
    verb = "moved" if apply else "would move"
    print(
        f"edges: {len(fixed)} {verb}, {len(left)} left alone" + ("; script.json rewritten" if apply and fixed else "")
    )
    if fixed and not show_all:
        # The moves, compactly: "L03 start 12.40 -> 12.36".
        print("  " + "; ".join(" ".join(text.split()[1:6]) for text in fixed))
    for fix, text in messages:
        if not fix or show_all:
            print(text)
    for row in heard:
        print(f"  LEFT? {edges.outside_text(CHECKED[name], row)}")

    found = tails.rows(name)
    wet = [r for r in found if r[2] >= tails.WET_MS and not r[1].get("effect")]
    handled = sum(r[2] >= tails.WET_MS and bool(r[1].get("effect")) for r in found)
    print(f"echo: {len(wet)} wet without an effect" + (f" ({handled} with one)" if handled else ""))
    for row in found if show_all else wet:
        print(tails.row_text(*row))


def check_voice(name, voice, show_all):
    """Print fit and reference diagnostics for one voice and count blocking issues."""
    notes = {}
    rows = fit_rows(name, predict=True, short=True, voice=voice, notes=notes)
    to_fix = [r for r in rows if fit_must(r)]
    review = [r for r in rows if r["flag"] and not fit_must(r)]
    fallbacks = sum(any(n.startswith("line ref skipped") for n in notes.get(r["i"], [])) for r in rows)
    print(
        f"{voice}: {len(to_fix)} to fix, {len(review)} to review"
        + (f", {fallbacks} on the character's reference" if fallbacks else "")
    )
    if not fit.american(name, voice):
        for warning in fit.pace_warnings(name) + fit.pitch_warnings(name):
            print(f"  {warning}")
    show(
        [
            ("must" if fit_must(r) else "review" if r["flag"] else "", fit.row_text(r), notes.get(r["i"], []))
            for r in rows
        ],
        show_all,
    )
    return len(to_fix)


def from_rows(name, script, apply):
    """The part's script as its rows have it, written now when they changed since: the script,
    a line on what was written and what is wrong with the rows."""
    refused = script_rows.unwritten(name, script)
    if refused and apply:
        try:
            script = script_rows.write(name)
            return script, f"rows: script.json written, {script_rows.summary(script)}", []
        except script_rows.RowError as error:
            refused = str(error).splitlines()
    return script, "", refused


def past_end(name, lines):
    """What to say of windows that end after their part does."""
    length = part_length((core.segments_of(name) or {}).get("job_id") or "")
    return [
        f"L{i:02d} ends at {line['end']:.2f}, after the part does ({length:.2f}): the mix is cut there"
        for i, line in enumerate(lines)
        if line["end"] > length
    ]


def check(name, apply=True, show_all=False):
    """Print one part's report; return how many things must be fixed, or None if it can't be checked."""
    work = part_dir(name)
    if base_part(name) != name:
        print(f"== {name}: a voice's copy, made from {base_part(name)}'s script: check that part")
        return None
    seg, script = load_json(work / "segments.json"), load_json(work / "script.json")
    script, written, refused = from_rows(name, script, apply)
    if refused:
        print(f"== {name}\nrows: {len(refused)} to fix")
        for problem in refused:
            print(f"! {problem}")
        return len(refused)
    original = isinstance(script, dict) and script.get("lines") == []
    if script is None or (seg is None and not original):
        print(f"== {name}: {'not prepped' if seg is None else 'no script.json yet'}")
        return None
    CHECKED[name] = script
    job = job_of(name)
    subs = bool((seg or {}).get("subtitles_only") or (job and directed_script.subtitles_only(job)))
    render = script.get("render") if isinstance(script, dict) else None
    voice = render.get("voice", "actor") if isinstance(render, dict) else "actor"
    voices = [] if subs else job["voices"] if job else [voice]
    cast = None if subs else load_voices()
    problems = directed_script.ready_problems(script, cast, american="american" in voices, actor="actor" in voices)
    if problems:
        print(f"== {name}\nstructure: {len(problems)} to fix")
        for problem in problems:
            print(f"! {problem}")
        return len(problems)
    lines = script["lines"]
    print(f"== {name}: {len(lines)} lines; " + ("subtitles" if subs else ", ".join(voices)))
    if written:
        print(written)
    if original:
        print("  original audio: script structure checked")
        return 0
    must = 0

    if subs:
        rows = fit.reading_rows(name)
        flagged = [r for r in rows if r["flag"]]
        to_fix = [r for r in flagged if MUST_READ & set(r["flag"].split())]
        must += len(to_fix)
        print(f"reading: {len(to_fix)} to fix, {len(flagged) - len(to_fix)} to review")
        show(
            [("must" if r in to_fix else "review" if r["flag"] else "", fit.reading_text(r), []) for r in rows],
            show_all,
        )
    else:
        check_edges_and_echo(name, work, apply, show_all)
        for problem in past_end(name, lines):
            print(f"! {problem}")
            must += 1
        for voice in voices:
            must += check_voice(name, voice, show_all)
    if show_all and not subs:
        draft = load_json(work / "draft.json", {})
        for i, start, end, actor, best, score, runner_up in cast_disagreements(draft, CHECKED[name], cast):
            print(
                f"  cast review L{i:02d} {start:.2f}-{end:.2f}: directed {actor}, "
                f"draft favored {best} ({score:.2f}, next {runner_up:.2f})"
            )
        for start, end, phrase in source_gap_words(seg, CHECKED[name]):
            print(f"  source gap {start:.2f}-{end:.2f}: {phrase}")
    return must


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("parts", nargs="+")
    ap.add_argument("--ready", action="store_true", help="mark each part ready when nothing must be fixed")
    ap.add_argument("--all", action="store_true", help="print every line of each check, not only the flags")
    ap.add_argument("--dry-run", action="store_true", help="report edge moves without writing them")
    args = ap.parse_args()
    blocked = 0
    with references.keep_models():
        for name in args.parts:
            sys.stdout.flush()  # a check of many parts goes to a log its reader follows
            must = check(name, apply=not args.dry_run, show_all=args.all)
            blocked += must != 0
            if must is None:
                continue
            script = CHECKED.get(name)
            if must:
                print(
                    f"next: fix the {must} marked !, then scripts/qa.py check {name}"
                    + (" --ready" if args.ready else "")
                )
            elif args.ready and script is not None and script["lines"]:
                directed_script.mark_ready(name, script)  # not a script saved again while this ran
                print("ready: it renders when dub_anything.py run gets to it")
            elif script is not None and script["lines"] and not script.get("ready"):
                print(f"next: nothing to fix; review the rest, then scripts/qa.py check {name} --ready")
    sys.exit(2 if blocked else 0)
