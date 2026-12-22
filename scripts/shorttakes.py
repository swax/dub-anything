"""Opt-in actor/OmniVoice short-take trial; normal dubbing never invokes this.

Usage: shorttakes.py PART --lines 0,3,8 --candidates 3 [--apply]
       shorttakes.py PART --lines 0,3,8 --candidates 3 --restore-baseline

Run only on a directed, unready part with a complete normal first render. The
baseline counts as candidate zero. Generate all further candidates before loading
Whisper, so its GPU lock cannot deadlock generation. Measurement restores the
baseline; --apply is a separate explicit installation of the measured choice.

Eligibility is first-to-last source VAD speech, not the container/window length.
Selection is transcription validity first, then endpoint error; equal results
prefer the baseline, otherwise the lower candidate ordinal. A timing-only change
must improve endpoint error by at least 100 ms. This is no claim about acting.
VAD speech end drives endpoint quality and underfill; an effect or noise tail
cannot fill missing speech. Padded duration must fit the normal concise room,
and all audible activity must stop before the protected speaker boundary.
Profiles have identical reference bytes/text and private persisted seeds. Their
fixed seeds disable native multi-row batching; report that cost, not a speedup.
"""

import argparse
from pathlib import Path

from dubbing import core
from dubbing.qa import trials


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    parser.add_argument("--lines", required=True, help="Prospectively chosen zero-based comma-separated indices")
    parser.add_argument("--candidates", type=int, choices=(2, 3), default=3)
    parser.add_argument("--seed", type=int, default=1729, help="Stable experiment seed base")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true", help="Install only a measured choice; no candidate generation")
    action.add_argument("--restore-baseline", action="store_true")
    action.add_argument(
        "--archive-baseline",
        action="store_true",
        help="Archive common first take before normal QA repairs; no generation",
    )
    action.add_argument(
        "--capture-control", action="store_true", help="Archive completed normal repair result; no generation"
    )
    action.add_argument("--apply-control", action="store_true", help="Install the archived normal repair result")
    parser.add_argument("--control-cost", type=Path, help="JSON manifest of normal-policy generation/QA cost receipts")
    args = parser.parse_args()
    script = core.load_json(core.part_dir(args.name) / "script.json")
    if not script:
        parser.error("missing directed script")
    indices = core.selected_indices(args.lines, len(script["lines"]))
    result = trials.trial(
        args.name,
        indices,
        args.candidates,
        args.seed,
        args.apply,
        args.restore_baseline,
        args.archive_baseline,
        args.capture_control,
        args.apply_control,
        args.control_cost,
    )
    if result["unresolved"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
