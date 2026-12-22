"""Shared implementation of the Dub Anything commands.

Importing the package only resolves paths. Setup, transfers and GPU selection
also run outside the VoiceStudio environment.
"""

from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
SCRIPTS = PACKAGE.parent
ROOT = SCRIPTS.parent
