"""Send a job's changed rows to a rented box, and check the parts they are in.

    scripts/cloud.py sync <slug> -F <ssh config> [--folder <folder>] [--code] [--no-check] [--force]

Directing a rental from another machine keeps the job's text here, where losing the box
can't take it: cast.txt, say.txt and parts/NN/script.txt in work/cloud/jobs/<slug>/ (--folder).
This sends the files the box has another version of. The box then writes and checks
each part whose rows changed, or that has a word say.txt now spells otherwise, and marks
it ready when nothing must be fixed (qa.py check --ready), and the report is printed here. A check may wait minutes for the GPU: stopping
this command, or losing the connection, leaves it running.

--code first brings the box's checkout to this one's commit. The runner keeps the code it
started with; every tool started after it uses the new. A file that changed on the box
since it was last sent is named and left alone, with everything else, until --force.
"""

import argparse
import io
import json
import os
import shlex
import subprocess
import sys
import tarfile
import time
from pathlib import Path

from dubbing.cloud import remote
from dubbing.cloud.transfer import Box, TransferError
from dubbing.fileops import file_sha256, save_text
from dubbing.jobs import say_list

SENT = ".sent.json"  # what the box had after the last sync, {file: its SHA-256}
CAST = "cast.txt"


def job_on_box(slug):
    return f"{remote.REPO}/work/jobs/{slug}"


def files_here(folder):
    """{name: SHA-256} of the job's text."""
    found = [folder / CAST, folder / say_list.FILE, *sorted(folder.glob("parts/*/script.txt"))]
    return {path.relative_to(folder).as_posix(): file_sha256(path) for path in found if path.is_file()}


def files_there(box, job):
    listed = box.run(
        f"cd {shlex.quote(job)} && for f in {CAST} {say_list.FILE} parts/*/script.txt; "
        "do [ -f $f ] && sha256sum $f; done; true",
        check=True,
    ).stdout.decode()
    return {name.lstrip("*"): sha for sha, name in (line.split() for line in listed.splitlines())}


def respelled(box, folder, job, here):
    """The parts here with a word that say.txt spells otherwise than the box's own copy does."""
    kept = box.run(f"cat {shlex.quote(f'{job}/{say_list.FILE}')} 2>/dev/null; true", check=True).stdout.decode()
    now = say_list.read((folder / say_list.FILE).read_text(encoding="utf-8"))
    changed = dict(now.items() ^ say_list.read(kept).items())
    rows = [name for name in here if name.startswith("parts/")]
    return [name for name in rows if say_list.used((folder / name).read_text(encoding="utf-8"), changed)]


def send(box, folder, job, names):
    """Copy files to the box, each in one step: a reader there sees the old one or the new one."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as tar:
        for name in names:
            tar.add(folder / name, name)
    moves = "".join(f' && mkdir -p "$(dirname {name})" && mv -f .incoming/{name} {name}' for name in names)
    box.run(
        f"cd {shlex.quote(job)} && rm -rf .incoming && mkdir .incoming && tar -xf - -C .incoming{moves} && rm -r .incoming",
        check=True,
        input=data.getvalue(),
    )


def push_code(box):
    """Fast-forward the box's checkout to this one's commit."""
    ssh = f"ssh -F {shlex.quote(Path(box.config).resolve().as_posix())}"
    subprocess.run(
        ["git", "push", "-q", f"{box.host}:{remote.REPO}", "HEAD:refs/heads/pc"],
        env={**os.environ, "GIT_SSH_COMMAND": ssh},
        check=True,
    )
    done = box.run(f"cd {remote.REPO} && git merge -q --ff-only pc && git log --oneline -1", check=True)
    print(f"code: {done.stdout.decode(errors='replace').strip()}")


def check(box, slug, parts, everything=False):
    """Write and check parts on the box, print its report and return its exit code."""
    log = f"{job_on_box(slug)}/bulk/logs/check-{time.strftime('%Y%m%d-%H%M%S')}.log"
    arguments = ["scripts/qa.py", "check", *(f"{slug}-{nn}" for nn in parts), "--ready"]
    command = remote.python(arguments + ["--all"] * everything)
    box.run(remote.in_repo(f"mkdir -p {Path(log).parent.as_posix()} && {remote.detached(command, log)}"), check=True)
    print(f"checking {' '.join(parts)} on the box ({log})", flush=True)
    q = shlex.quote(log)
    done = box.run(f"until tail -n 1 {q} | grep -q '^exit '; do sleep 1; done; cat {q}")
    if done.returncode:
        raise TransferError(f"the connection dropped; the check goes on in {log}")
    report, _, code = done.stdout.decode(errors="replace").rstrip().rpartition("exit ")
    print(report.rstrip())
    return int(code)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("-F", dest="config", required=True, metavar="SSH_CONFIG")
    ap.add_argument("--host", default="box")
    ap.add_argument("--folder", type=Path, help="the job's text here (default work/cloud/jobs/<slug>)")
    ap.add_argument("--code", action="store_true", help="bring the box's checkout to this one's commit first")
    ap.add_argument("--no-check", action="store_true", help="only send")
    ap.add_argument("--all", action="store_true", help="print every line of each check, not only the flags")
    ap.add_argument("--force", action="store_true", help="replace files that changed on the box too")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # the report quotes the original
    folder = args.folder or Path("work/cloud/jobs") / args.slug
    box, job = Box(args.config, args.host), job_on_box(args.slug)
    try:
        if args.code:
            push_code(box)
        here, there = files_here(folder), files_there(box, job)
        if not here:
            sys.exit(f"no cast.txt or parts/NN/script.txt in {folder}")
        kept = folder / SENT
        sent = json.loads(kept.read_text(encoding="utf-8")) if kept.exists() else {}
        changed = [name for name in here if there.get(name) != here[name]]
        theirs = [name for name in changed if name in there and there[name] != sent.get(name)]
        if theirs and not args.force:
            sys.exit(
                f"nothing sent: changed on the box since the last sync: {', '.join(theirs)} (--force replaces them)"
            )
        stale = respelled(box, folder, job, here) if say_list.FILE in changed else []
        if changed:
            send(box, folder, job, changed)
            if damaged := [name for name, sha in files_there(box, job).items() if here.get(name, sha) != sha]:
                raise TransferError(f"arrived damaged: {', '.join(damaged)}")
        save_text(kept, json.dumps(here, indent=1))
        print(f"sent {', '.join(changed) or 'nothing: the box has the same rows'}")
        if CAST in changed:
            print(
                "next: scripts/cast.py voices build <cast.txt> on the box (--replace for a voice whose row changed), "
                "before parts that use the changed voices"
            )
        parts = [name.split("/")[1] for name in here if name in stale or (name in changed and "/" in name)]
        sys.exit(check(box, args.slug, parts, args.all) if parts and not args.no_check else 0)
    except (TransferError, OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"sync failed: {error}")
