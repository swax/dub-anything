"""Command-line entry point for dubbing.jobs.cli."""

import sys

from dubbing.jobs.cli import main

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
