"""Run one of the repo's scripts on a rented box, in its environment.

    scripts/cloud.py on -F <ssh config> [--detach] <script> [<argument> ...]

    scripts/cloud.py on -F <config> scripts/qa.py hearings sample-05 --levels
    scripts/cloud.py on -F <config> --detach scripts/qa.py watch sample --wait

The arguments reach the script as they were given here: quotes, spaces, Japanese and
paths need no second quoting for the box's shell. It runs in the box's checkout with
VoiceStudio's Python, prints as it goes and ends with the script's exit code.
--detach leaves it running after this command, and prints where its output goes.
"""

import argparse
import shlex
import sys
import time

from dubbing.cloud.transfer import Box

REPO = "/workspace/dub-anything"
PYTHON = "vendor/VoiceStudio/.venv/bin/python"


def in_repo(command):
    """A shell command, in the box's checkout and with the environment its setup made."""
    return f"cd {REPO} && source ~/.bashrc && {command}"


def python(arguments):
    return shlex.join([PYTHON, *arguments])


def detached(command, log):
    """A command that goes on without this connection, its output and then "exit <code>" in `log`."""
    script = shlex.quote(f"{command}; echo exit $?")
    return f"setsid -f nohup bash -c {script} > {shlex.quote(log)} 2>&1 < /dev/null"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-F", dest="config", required=True, metavar="SSH_CONFIG")
    ap.add_argument("--host", default="box")
    ap.add_argument("--detach", action="store_true", help="leave it running on the box")
    ap.add_argument("script", help="as on this machine, e.g. scripts/qa.py")
    ap.add_argument("arguments", nargs=argparse.REMAINDER)
    args = ap.parse_args()
    box, command = Box(args.config, args.host), python([args.script, *args.arguments])
    if not args.detach:
        sys.exit(box.run(in_repo(command), stdout=None, stderr=None).returncode)
    log = f"/workspace/{args.script.rpartition('/')[2].removesuffix('.py')}-{time.strftime('%H%M%S')}.log"
    done = box.run(in_repo(detached(command, log)))
    if done.returncode:
        sys.exit(done.stderr.decode(errors="replace").strip() or f"ssh exit {done.returncode}")
    print(f"running on the box; its output: {log}")
