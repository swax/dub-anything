"""Identify speakers and manage voice references."""

from dubbing.cli import dispatch

COMMANDS = {
    "cluster": ("casting.cluster", "Group lines across parts by speaker."),
    "voices": ("casting.voices", "Add, check and compare voice references."),
    "audition": ("casting.audition", "Try a fallback on selected translated lines."),
    "register": ("casting.register", "Compare the takes' delivery with the original's."),
}

if __name__ == "__main__":
    raise SystemExit(dispatch(__doc__, COMMANDS))
