"""Run a dub from source video to the delivered file: the machine work, around the director's.

Usage: scripts/dub_anything.py new|run|status|ready|hold|verify|report|cleanup
(docs/reference/commands.md)

A job (work/jobs/<slug>/job.json) is one source video, a language pair and the voices to
dub it in. core.py says where its files are ("where a job's work lives"). With --voices
none it subtitles the video instead: any two languages with a module, no VoiceStudio
backend, nothing to render, and a part is done when its script is ready.

run does every step that can run now and skips completed work. It splits the source and
prepares the first part alone, so the director can start on it, then the rest in batches
of PREP_CHUNK in film order: dub.py prep, audio.py separate, media.py subs (with
--captions, --subtitles or --auto-text) and audio.py draft. audio.py second runs beside
it on the CPU, and with --signs, once all drafts are ready, media.py signs.

A part whose script is ready (or left with "lines": []) goes before the preparation: in
each voice render, qa.py lines, and up to QA_ROUNDS rounds of fresh takes for the flagged
lines (progress.py). What is still flagged goes to the report (reroll-left.json). The
American voice renders in <part>.us, from a copy of the director's script (a line's
"text_us" replaces its text there) and the actor job's stems. When every part is final in
every voice: media.py assemble per voice, media.py deliver, publication and the report.

A blocked part is logged as BLOCKED at once. Every other part goes on, and run stops when
nothing else is left to do. --watch keeps waiting for scripts until delivery. Exit codes:
0 done or idle, 2 needs the director, 1 error. A job has one run at a time (only_run), and
every step that uses or restarts the shared backend waits for the GPU lock (gpulock.py).

hold puts a marker, work/jobs/<slug>/delivery-hold, that stops run short of assembly:
parts still render and go through QA. A file, not a job.json field, so a runner that is
already going sees it on its next pass.

fingerprints.py decides what is made again: a part when its lines, render settings or
voices change (of a rebuilt voice only the lines get new takes), a delivery when a render,
a subtitle or a sign does. A remark changes neither.

A tool tells run what it decided in a report, not in its wording: run names a file in
DUB_RESULT_FILE, the tool leaves its facts there (core.report_result) and run reads them
back; it stays beside the step's log as <log>.result.json. Job, state and script files are
replaced in one step (core.save_json). The director's script.json is theirs: run adds its
render defaults and the ready mark to the file as it is at that moment (core.update_json),
never over an edit made meanwhile. A script that isn't valid JSON waits, and after
UNREADABLE_GRACE counts as a blocked part.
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
    a.add_argument("--captions", action="store_true", help="the picture carries captions: run media.py subs")
    a.add_argument("--auto-text", action="store_true", help="detect caption/subtitle styles and signs automatically")
    a.add_argument(
        "--subtitles",
        action="store_true",
        help="the film subtitles its foreign-language speech in the picture: run media.py subs --open",
    )
    a.add_argument(
        "--signs",
        action="store_true",
        help="text in the picture worth translating (signs, diagrams, title cards): run media.py signs",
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
