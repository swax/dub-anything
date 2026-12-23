"""Route workflow commands without loading the other tools' dependencies."""

import argparse
import sys
from importlib import import_module


def dispatch(description, commands):
    parser = argparse.ArgumentParser(description=description, epilog="Use COMMAND --help for arguments and options.")
    actions = parser.add_subparsers(dest="command", required=True, title="commands", metavar="COMMAND")
    for name, (_, summary) in commands.items():
        actions.add_parser(name, help=summary, add_help=False)

    # Leave all flags, including --help, to the selected tool's own parser.
    command = parser.parse_args(sys.argv[1:2]).command
    module, _ = commands[command]
    original = sys.argv
    try:
        sys.argv = [f"{original[0]} {command}", *original[2:]]
        return import_module(f"dubbing.{module}").main()
    finally:
        sys.argv = original
