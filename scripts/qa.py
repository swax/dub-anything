"""Check scripts, rendered lines and finished mixes."""

import sys
import warnings

from dubbing.cli import dispatch

COMMANDS = {
    "check": ("qa.check", "Check a directed script and optionally mark it ready."),
    "fit": ("qa.fit", "Check line lengths or subtitle reading speed."),
    "lines": ("qa.lineqa", "Transcribe individual takes and flag errors."),
    "transcribe": ("qa.mix", "Transcribe the finished mix against the script."),
    "watch": ("qa.mix_watch", "Transcribe each mix as it becomes final."),
    "hearings": ("qa.hearings", "Compare what was heard in takes and mixes."),
    "starts": ("qa.take_starts", "Find quiet openings to review by ear."),
    "mix": ("qa.mix_review", "Compare dialogue levels in synchronized mixes."),
    "film": ("qa.film", "Check a delivered film's sync, joins, gaps and clipping."),
    "shorttakes": ("qa.shorttakes", "Compare alternative takes for short lines."),
    "triage": ("qa.qa_triage", "Review QA decisions on a frozen sample."),
}

if __name__ == "__main__":
    with warnings.catch_warnings():
        if sys.argv[1:2] == ["check"]:
            # Keep library deprecation notices out of the short pre-render report.
            warnings.filterwarnings("ignore")
        raise SystemExit(dispatch(__doc__, COMMANDS))
