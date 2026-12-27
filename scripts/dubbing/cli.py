"""Route workflow commands without loading the other tools' dependencies."""

import argparse
import os
import subprocess
import sys
from importlib import import_module

OWN = "DUB_OWN_ENVIRONMENT"  # set for a tool that runs in an environment of its own


def in_own_environment(module, argv):
    """Run a tool again where the libraries this Python lacks are, and return its exit code.
    None when it has no environment of its own, or is in it already."""
    from dubbing.jobs import job_tools

    command = job_tools.OWN.get(module)
    if command is None or os.environ.get(OWN):
        return None
    try:
        return subprocess.run([*command[:-2], *argv], env={**job_tools.ENV, OWN: "1"}).returncode
    except FileNotFoundError:
        raise SystemExit(f"{argv[0]} {argv[1]} needs {command[0]} on PATH (docs/setup/environments.md)") from None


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
    except ModuleNotFoundError as missing:
        code = in_own_environment(module, original)
        if code is None:
            raise missing
        return code
    finally:
        sys.argv = original
