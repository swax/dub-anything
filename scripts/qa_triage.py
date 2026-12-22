"""Observe normal QA and audit a frozen sample without changing production takes.

Enable capture with lineqa.py --observations DIR (or DUB_QA_OBSERVATIONS).
Then: qa_triage.py enroll DIR --freeze [--allow-incomplete]
      qa_triage.py hear DIR --reader sensevoice|parakeet|whisper
      qa_triage.py report DIR

The first normal hearing and pre-repair audio of every occurrence are retained.
Secondary checks are unprompted, bounded and separately cached. Recommendations
never clear QA, restore audio, queue synthesis or approve delivery. All evidence
and media belong in ignored work/. See docs/plans/qa-triage-pilot.md.
"""

import argparse
import json
from pathlib import Path

from dubbing.qa import decisions, sampling


def main():
    """Small command surface for frozen enrollment and non-mutating checks."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("enroll", "hear", "report"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--allow-incomplete", action="store_true")
    parser.add_argument("--reader", choices=("whisper", "sensevoice", "parakeet"), default="sensevoice")
    args = parser.parse_args()
    if args.action == "enroll":
        result = sampling.enroll(args.folder, args.freeze, args.allow_incomplete)
    elif args.action == "hear":
        result = sampling.hear_sample(args.folder, sampling.Reader, args.reader)
    else:
        value = decisions.report(args.folder)
        result = {"cases": len(value["cases"]), "path": str(args.folder / "triage-report.json")}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
