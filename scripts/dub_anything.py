"""Run a dub from source video to the delivered file: the machine work, around the director's.

Usage:
  scripts/dub_anything.py new <video> [--source ja --target en] [--voices actor|american|both|none] [--director-model MODEL] [--slug NAME] [--voices-from SLUG ...] [--minutes 3] [--whole A-B ...] [--captions|--subtitles|--auto-text] [--signs]
  scripts/dub_anything.py run <slug> [--watch]       do every step that can run now (see below)
  scripts/dub_anything.py status <slug>              where each part stands, and what blocks it
  scripts/dub_anything.py verify <slug>              audit QA, timing and exported audio before assembly
  scripts/dub_anything.py ready <slug> <NN> [...]    mark parts' scripts as directed (same as "ready": true)
  scripts/dub_anything.py report <slug>              write and print the report (work/jobs/<slug>/report.md)
  scripts/dub_anything.py hold <slug> [--reason TEXT | --release]
                                                     hold delivery for the director's final audits, or release it
  scripts/dub_anything.py cleanup <slug> [--delete]  what the job keeps and what it can delete; --delete deletes it

Everything a job makes is in work/jobs/<slug>/ (see core.py, "where a job's work lives"):
what is worth keeping at its top, what it can make again in its bulk/.

A job (work/jobs/<slug>/job.json) is one source video, the language pair (Japanese
-> English unless --source/--target say otherwise; the American voice is English
only) and the voices to dub it in ("both" plays the actor's voice by default),
optionally casting from earlier jobs' voices too (--voices-from). The source is
copied into bulk/media/source/ for packaging and hard-linked as bulk/media/<slug>.<ext>
for splitting. For new dub jobs, publication replaces the library source with
"<title> (dubbed).mkv" after checking both files by SHA-256. Trailing remaster
and format labels are omitted. With --voices none the job subtitles the video instead of
dubbing it: any two languages with a module (languages/), no VoiceStudio
backend, nothing to render. Its parts are prepped from their audio alone
(dub.py prep --subtitles-only), separated and drafted the same way; a part is
done when its script is ready, and delivery puts the subtitles into the source,
renamed "<name> (subtitled).mkv", with an .srt beside it (deliver.py).

run does, in order and only what isn't done yet: split; dub.py prep, then
separate.py, subs.py (with --captions, --subtitles or --auto-text) and draft.py, first over the first part to
dub (so the director can start on it) and then PREP_CHUNK parts at a time in film
order, so drafts keep coming; second.py over them in the background (CPU); with
--signs, signs.py over each part once every part is drafted. For
each part whose script the director has marked ready (or left with "lines": []),
in each voice: render, lineqa, and up to QA_ROUNDS rounds of fresh takes or
conversions for the flagged lines (a line that fails on a fresh take too is
settled and gets no more: lineqa.SETTLE_TAKES); what is still flagged goes to the
report (reroll-left.json). A ready part goes first: preparation only runs, one
step at a time (a part's prep, a chunk's separation or draft), while no ready
part needs rendering, so the first parts render while the rest still prepares. The American
voice renders in <part>.us, from a copy of the director's script (a line's
"text_us" replaces its text there) and the actor job's stems. When every part is
final in every voice: assemble.py per voice, deliver.py into the source (renamed
"<name> (dubbed)"), and the report. A part that overflows is blocked until its
script changes, and one whose render fails twice until run starts again; the
others carry on. A render unloads what a prep loaded into the backend first
(backend.release_prep, by dub.py generate while it holds the GPU), and the backend is
restarted when a render runs out of GPU memory, since its cache keeps what it loaded.
Jobs share the backend and the GPU: every step that uses or restarts them waits for
the GPU lock, and each job has one run at a time (only_run). --watch
keeps waiting for scripts until delivery. When a part is blocked it logs BLOCKED at
once, goes on with every other part that can render or prepare, and stops when the
part is still blocked and nothing else is left to do, so the agent can fix it or
tell the user. Exit codes: 0 done or idle, 2 needs the director,
1 error. Every GPU step waits for the GPU lock (gpulock.py); logs are in
work/jobs/<slug>/bulk/logs/.

hold puts a marker (work/jobs/<slug>/delivery-hold) that stops run short of
assembly and delivery: every part still renders and goes through QA, so the
director can audit current takes, handoffs and signs on the finished parts first.
run --watch keeps waiting while it is there; hold --release removes it, and the
next pass delivers. A marker file, not a job.json field, so a runner that is
already going sees it on its next pass.

Current take hashes are recorded after QA. A re-mix that changes checked audio
returns to ordinary QA; after two such rechecks for one unchanged script, another
changed re-mix blocks for the director instead of looping. Legacy final parts
without these receipts stay final until explicitly reopened or revised.

A part renders again when what its render is made from changes (script_sha: the
lines and render settings), not when the director writes a remark ("listen",
"note", "notes": core.REMARKS) or, in the actor's voice, the American voice's
"text_us". A delivery is made again when a render, a subtitle or a sign changes
(delivery_sha), not for a remark or a ready mark; the report is written either
way. Records from before these fingerprints were narrowed are recognised and
brought up to date when run starts (adopt_fingerprints). A part also renders
again when a voice its takes are made from is rebuilt in voices.json (cast_sha):
the lines of that voice get new takes, the rest are mixed in as they were.

A tool tells run what it decided in a report, not in its wording: run names a file
in DUB_RESULT_FILE, the tool leaves its facts there (core.report_result: a silent
part, the lines that overflow, the takes QA put back, the assembled file) and run
reads them back; the file stays beside the step's log as <log>.result.json. Job,
state and script files are replaced in one step (core.save_json), so a run stopped
mid-write leaves the earlier file. The director's script.json is theirs: run adds
its render defaults and the ready mark to the file as it is at that moment
(core.update_json), never over an edit made meanwhile, and a script that isn't
valid JSON (a slip in an edit, an editor caught mid-write) waits instead of stopping
the run: after UNREADABLE_GRACE it counts as a blocked part.

A job keeps the layout it was made in (core.job_layout): one made before bulk/
still finds its split, logs and references, and cleanup lists those. One made
before jobs had folders is only reported: its parts aren't where run would look.
"""

import argparse
import sys

from dubbing.jobs import commands, scheduler


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("new")
    a.add_argument("video")
    a.add_argument("--director-model", help="model ID used to direct the dub (written into the delivered video)")
    a.add_argument("--source", default="ja", help="language the video speaks (default ja)")
    a.add_argument("--target", default="en", help="language to dub it into (default en)")
    a.add_argument(
        "--voices",
        choices=["actor", "american", "both", "none"],
        default="actor",
        help="the dub's voices; none subtitles the video instead of dubbing it",
    )
    a.add_argument(
        "--quicktime-audio",
        action="store_true",
        help="tag English original audio as und to prefer the dub in QuickTime",
    )
    a.add_argument("--slug")
    a.add_argument(
        "--voices-from",
        action="append",
        default=[],
        metavar="SLUG",
        help="also cast from another job's voices (an earlier episode); repeatable",
    )
    a.add_argument("--minutes", type=float, default=3)
    a.add_argument("--whole", action="append", default=[], metavar="A-B")
    a.add_argument("--captions", action="store_true", help="the picture carries captions: run subs.py")
    a.add_argument("--auto-text", action="store_true", help="detect caption/subtitle styles and signs automatically")
    a.add_argument(
        "--subtitles",
        action="store_true",
        help="the film subtitles its foreign-language speech in the picture: run subs.py --open",
    )
    a.add_argument(
        "--signs",
        action="store_true",
        help="text in the picture worth translating (signs, diagrams, title cards): run signs.py",
    )
    a.set_defaults(fn=commands.cmd_new)
    for name, fn in (
        ("run", scheduler.cmd_run),
        ("status", commands.cmd_status),
        ("report", commands.cmd_report),
        ("verify", commands.cmd_verify),
        ("cleanup", commands.cmd_cleanup),
    ):
        b = sub.add_parser(name)
        b.add_argument("slug")
        b.set_defaults(fn=fn)
        if name == "run":
            b.add_argument("--watch", action="store_true", help="keep waiting for scripts until delivered")
        if name == "cleanup":
            b.add_argument("--delete", action="store_true", help="delete what it lists (it only lists without)")
            b.add_argument("--force", action="store_true", help="delete even when the dub isn't safely published")
    h = sub.add_parser("hold", help="hold delivery for the director's audits, or --release it")
    h.add_argument("slug")
    h.add_argument("--reason", help="why delivery waits (shown by status and run)")
    h.add_argument("--release", action="store_true", help="remove the hold: the next run delivers")
    h.set_defaults(fn=commands.cmd_hold)
    c = sub.add_parser("ready")
    c.add_argument("slug")
    c.add_argument("parts", type=int, nargs="+")
    c.set_defaults(fn=commands.cmd_ready)
    args = ap.parse_args()
    sys.exit(args.fn(args) or 0)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
