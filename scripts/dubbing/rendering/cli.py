"""Drive VoiceStudio's dubbing backend (http://127.0.0.1:3900) headlessly.

<part>/ is a part's work folder (core.part_dir): work/jobs/<slug>/parts/NN for a
job's part <slug>-NN, work/<name> for a clip prepped by hand. Its VoiceStudio job
folder is named for it (core.new_vs_job_id).

prep <video> [--speakers N] [--source ja --target en]
                              upload (VoiceStudio extracts the audio, without
                              separating it), separate the voices with
                              audio.py separate (Roformer), attach those stems to the
                              job, transcribe + diarize; writes
                              <part>/segments.json (with the language pair,
                              Japanese -> English by default) and prints the
                              transcript
write <part> ...              build <part>/script.json from <part>/script.txt, a row a line
                              (jobs/script_rows.py); --draft prints the draft as rows
                              to translate, --export turns a script.json into rows
edit <slug> <list>            change rows in several parts' script.txt from one list
                              (jobs/row_edits.py)
fork <part>.us                another voice of a prepped part: a VoiceStudio job
                              over the same media (hard-linked, nothing uploaded
                              or separated again), with the part's transcript
                              and pair. prep of a <part>.us video does the same
prep <video> --subtitles-only [--source ja --target en]
                              for subtitles alone: no backend, no voices. Writes
                              the audio into a job folder of VoiceStudio's shape
                              (<part>-local/audio_hq.wav, no transcript) for
                              audio.py separate to separate and audio.py draft to transcribe
generate <name>               reads <part>/script.json (hand-directed lines:
                              start/end/voice/text, optional instruct/effect;
                              voices from the job's voices.json) or else <target>.json
                              ({segment_id: text}), synthesizes cloned speech in
                              the part's target language, exports MP4 + SRT. By
                              default (the script's "render" block) each line's
                              reference ends with the actor's own original of it,
                              and takes are re-timed to end where the actor stops.
"""

import argparse
import pathlib
import time

from dubbing.core import save_json
from dubbing.jobs import row_edits, script_rows
from dubbing.rendering import client, options, part_setup, renderer
from dubbing.rendering.lengths import FILL_SPEED, FILL_TOL
from dubbing.runtime import backend
from dubbing.runtime.gpulock import hold_gpu


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("prep")
    a.add_argument("video")
    a.add_argument("--speakers", type=int)
    a.add_argument("--source", default="ja", help="language the video speaks (default ja)")
    a.add_argument("--target", default="en", help="language to dub it into (default en)")
    a.add_argument(
        "--subtitles-only",
        action="store_true",
        help="prepare the part to be subtitled, not dubbed: the audio alone, without the backend",
    )
    a.add_argument(
        "--segment-refs",
        action="store_true",
        help="have VoiceStudio cut and transcribe a reference per segment, for undirected renders "
        "(a script's lines bring their own: references.line_refs)",
    )
    a.set_defaults(fn=part_setup.cmd_prep)
    w = sub.add_parser("write", help="build script.json from script.txt, a row a line")
    w.add_argument("parts", nargs="+", metavar="part")
    w.add_argument("--draft", action="store_true", help="print the draft as rows to translate")
    w.add_argument("--export", action="store_true", help="write script.txt from script.json")
    w.add_argument("--force", action="store_true", help="replace a file these rows didn't write")
    w.set_defaults(fn=script_rows.cmd_write)
    e = sub.add_parser("edit", help="change rows in several parts' script.txt from one list of edits")
    e.add_argument("slug")
    e.add_argument("edits", type=pathlib.Path, help="the list (its format: jobs/row_edits.py)")
    e.add_argument("--folder", type=pathlib.Path, help="where parts/NN/script.txt are, if not the job's own folder")
    e.set_defaults(fn=row_edits.cmd_edit)
    f = sub.add_parser("fork")
    f.add_argument("name", help="the voice's copy of a prepped part, <part>.us")
    f.set_defaults(fn=lambda args: part_setup.fork(args.name))
    b = sub.add_parser("generate")
    b.add_argument("name")
    b.add_argument("--timing", default="concise", choices=["concise", "stretch_video", "strict_slot", "smart_fit"])
    b.add_argument("--voice-match", default="consistent", choices=["per_line", "consistent"])
    b.add_argument(
        "--steps",
        type=int,
        default=32,
        help="OmniVoice diffusion steps (32 = its quality preset; VoiceStudio's default is 16)",
    )
    b.add_argument(
        "--effect",
        default="broadcast",
        choices=options.EFFECTS,
        help="VoiceStudio voice processing per line; 'raw' skips compression/EQ/normalizing",
    )
    b.add_argument("--tag", default="")
    b.add_argument("--full", action="store_true", help="re-synthesize every line")
    b.add_argument(
        "--only", help="synthesize only these zero-based comma-separated line indices; needs a full baseline"
    )
    b.add_argument(
        "--seed", type=int, help="opt-in fixed seed for --only actor/OmniVoice lines, via private clone profiles"
    )
    b.add_argument("--no-export", action="store_true", help="keep takes and backend mix but skip MP4/SRT download")
    b.add_argument("--metrics", type=pathlib.Path, help="optional JSON costs: lock wait, held wall time, backend tasks")
    b.add_argument("--task-outcome", type=pathlib.Path, help="prepared selected-only child outcome receipt")
    b.add_argument(
        "--match-level", action="store_true", help="set each line's gain to the original actor's speech level"
    )
    b.add_argument("--overflow", type=float, default=0.3, help="seconds a concise-mode line may run past its window")
    b.add_argument(
        "--engine",
        default=None,
        help="VoiceStudio TTS engine for this render (default: omnivoice, or indextts2 for the "
        "american voice); the previous one is restored after",
    )
    b.add_argument(
        "--emo-alpha",
        type=float,
        default=None,
        help="engines with emotion control: follow each line's original delivery at this "
        "strength (0-1; a line's own emo_alpha overrides; 0 = off; default 0.9 for the "
        "american voice, else 0)",
    )
    b.add_argument(
        "--voice",
        choices=options.VOICES,
        default=None,
        help="override the script's render voice for this run: 'actor' clones the actor (their "
        "accent too); 'american' speaks native English (IndexTTS) and converts each take to "
        "the actor's timbre (audio.py convert; English dubs only)",
    )
    b.add_argument(
        "--line-ref",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="override the script's render mode for this run: give each line a reference of its "
        "voice's clips plus its own original, so the take follows the actor's delivery on that "
        'line ("line_ref": false opts a line out)',
    )
    b.add_argument(
        "--fill",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=f"override the script's render mode for this run: re-render takes that end more than "
        f"{FILL_TOL} s from the actor's last sound, at the speed ({FILL_SPEED[0]}-{FILL_SPEED[1]}) "
        f"that lands them on it",
    )
    b.add_argument(
        "--predict-speed",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="override the script's render mode for this run: with fill, render new lines at the "
        "speed their predicted length asks for, instead of at natural pace first",
    )
    b.set_defaults(fn=renderer.cmd_generate)
    args = p.parse_args()
    if (args.fn is part_setup.cmd_prep and args.subtitles_only) or args.cmd in ("fork", "write", "edit"):
        return args.fn(args)  # ffmpeg, links or text: no model, so no GPU lock
    started = time.perf_counter()
    hold_gpu()  # both ask the backend to run models: transcription, or synthesis
    if args.fn is not renderer.cmd_generate:
        return args.fn(args)
    args._metrics = (
        {
            "gpu_lock_wait_s": time.perf_counter() - started,
            "backend_tasks": [],
            "active_gpu_s": None,
            "scope": "Backend tasks include generation/fill/remix; active GPU compute is not isolated.",
        }
        if args.metrics
        else None
    )
    held = time.perf_counter()
    # With the GPU held, so no prep, of this job or another, loads its models back in between.
    if not backend.release_prep():
        raise SystemExit("the backend won't restart (scripts/backend.py status)")
    client.flush_gpu()
    try:
        args.fn(args)
        if args._metrics is not None:
            args._metrics["completed"] = True
    finally:
        client.flush_gpu()
        if args._metrics is not None:
            args._metrics["held_wall_s"] = time.perf_counter() - held
            save_json(args.metrics, args._metrics, indent=2)
