"""Bring a finished dub home from a rented box: the film into the library, then the job's files.

    scripts/cloud.py home <slug> <library input> -F <ssh config> [--relay <host>]

<library input> is the file on this machine that the job was made from. In order:

1. The film and any sidecars come into the input's folder, named by the library rules for
   the input (docs/directing/package.md), whatever the box called them. The input must still
   have the hash recorded at intake, and each file the one in the box's receipt. A name
   that belongs to any other file stops everything before the first download. A film this
   job brought before, known by its receipt here, makes way for a new delivery.
2. The box packs the job (cloud.py archive pack) and it is installed in
   work/cloud/jobs/<slug>/. Its job.json keeps the box's receipt as
   delivered.remote_published and gets one for the files here, which the report links.

Run it again after a failure: what already arrived is checked, not copied again.
It removes nothing: retire the input (to the recycle bin) and destroy the box (cloud.py box
<slug> --destroy) once this has ended well. Only an input that already has the final name
and an earlier delivery are replaced.
"""

import argparse
import json
import os
import shlex
import sys
import time
from pathlib import Path, PurePosixPath

from dubbing import core
from dubbing.cloud import job_archive, remote, transfer
from dubbing.cloud.transfer import Box, TransferError
from dubbing.fileops import file_sha256, save_checkpoint, save_text
from dubbing.media.deliver import SUBTITLED, SUFFIX, delivered_name


def job_on(box, slug):
    """The box's job.json, once the dub is published there."""
    job = json.loads(box.run(f"cat {shlex.quote(f'{remote.REPO}/work/jobs/{slug}/job.json')}", check=True).stdout)
    if not ((job.get("delivered") or {}).get("published") or {}).get("files"):
        raise TransferError(f"{slug} isn't delivered on the box yet")
    return job


def plan(job, source):
    """(path on the box, SHA-256 in its receipt, path here) of each published file, the film first."""
    files = job["delivered"]["published"]["files"]
    film = delivered_name(source, SUFFIX if job.get("voices") else SUBTITLED)
    stem = PurePosixPath(files[0]["path"]).stem
    planned = []
    for entry in files:
        name = PurePosixPath(entry["path"]).name
        if not name.startswith(stem + "."):
            raise TransferError(f"{name} isn't named after the film, {stem}")
        planned.append((entry["path"], entry["sha256"], film.with_name(film.stem + name[len(stem) :])))
    return planned


def brought(slug):
    """Hashes of the files this job brought home before."""
    path = core.WORK / "cloud" / "jobs" / slug / "job.json"
    if not path.is_file():
        return set()
    done = (json.loads(path.read_text(encoding="utf-8")).get("delivered") or {}).get("published") or {}
    return {entry["sha256"] for entry in done.get("files", [])}


def check(planned, source, intake, ours=frozenset()):
    """Stop on a changed input, or on a name that a file has which isn't `ours`."""
    film = planned[0]
    if source.exists():
        known = {intake} | ({film[1]} if source == film[2] else set())
        if intake and file_sha256(source) not in known:
            raise TransferError(f"{source} changed since the job was made from it")
    elif not film[2].exists():
        raise TransferError(f"no {source}")
    for _, sha, here in planned:
        if here.exists() and here != source and file_sha256(here) not in {sha, *ours}:
            raise TransferError(f"{here} is another file: move it away, or ask whose it is")


def bring(box, planned):
    """Each file under its name here, which it gets only once its hash is right."""
    for there, sha, here in planned:
        if here.exists() and file_sha256(here) == sha:
            print(f"already here: {here}")
            continue
        incoming = here.with_name(f".{here.name}.incoming")
        if transfer.get(box, there, incoming) != sha:
            raise TransferError(f"{there} isn't the file its receipt names: it is in {incoming}")
        os.replace(incoming, here)
        print(f"{sha}  {here}")


def install(box, slug, planned):
    """The job's files in work/cloud/jobs/<slug>/, with a receipt for the film here."""
    home = core.WORK / "cloud" / "jobs" / slug
    packed = box.run(remote.in_repo(remote.python(["scripts/cloud.py", "archive", "pack", slug])), check=True)
    sha, there = packed.stdout.decode("utf-8").strip().splitlines()[-1].split(maxsplit=1)
    archive = home / "scratch" / PurePosixPath(there).name
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.unlink(missing_ok=True)  # from a run that stopped before installing it
    if transfer.get(box, there, archive) != sha:
        raise TransferError(f"{there} changed after it was packed")
    job_archive.install(slug, archive, sha)
    archive.unlink()

    job = json.loads((home / "job.json").read_text(encoding="utf-8"))
    done = job["delivered"]
    done["remote_published"] = done["published"]
    done["published"] = {
        "path": str(planned[0][2]),
        "files": [{"path": str(here), "sha256": sha, "size": here.stat().st_size} for _, sha, here in planned],
        "at": time.strftime("%Y-%m-%d %H:%M"),
    }
    save_checkpoint(home / "job.json", job)
    report = home / "report.md"
    if report.is_file():
        text = report.read_text(encoding="utf-8")
        save_text(report, text.replace(planned[0][0], str(planned[0][2])))
    return home


def bring_home(box, slug, source):
    job = job_on(box, slug)
    planned = plan(job, source)
    check(planned, source, job.get("original_sha256"), brought(slug))
    bring(box, planned)
    home = install(box, slug, planned)
    film = planned[0][2]
    print(f"\nthe film: {film}\nthe job: {home}")
    if source.exists() and source != film:
        print(f"still there, for you to retire: {source}")
    print(f"still running: scripts/cloud.py box {slug} --destroy")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("slug")
    parser.add_argument("source", metavar="library input", type=Path)
    parser.add_argument("-F", dest="config", required=True, metavar="SSH_CONFIG")
    parser.add_argument("--host", default="box")
    parser.add_argument("--relay")
    args = parser.parse_args()
    try:
        bring_home(Box(args.config, args.host, args.relay), args.slug, args.source.absolute())
    except (TransferError, OSError, ValueError) as error:
        sys.exit(f"not home yet: {error}")


if __name__ == "__main__":
    main()
