"""Bring a delivered job home from a rented box: pack what it keeps, check it, install it.

    scripts/job_archive.py pack <slug> [--exclude PATTERN ...]      on the box
    scripts/job_archive.py install <slug> <archive.tar> <sha256>    on the directing machine

`pack` checks that the job is delivered and every part is final, then writes
bulk/<slug>-archive.tar and prints its SHA-256: the cast, each part's work, scratch/,
the logs, the report and the split manifest, without the media. --exclude leaves
out files by path or name (scratch/*.wav), for big probes not worth the download.

`install` checks the archive against that hash, refuses any entry that isn't a
plain file of a job, makes the same checks on what it holds, and only then puts
the files in work/cloud/jobs/<slug>/. Nothing in the archive is run. The box's
version replaces an older copy here, except in scratch/ and NOTES.md: those are
written on this machine too, so a different file already here stays, and is listed.
"""

import argparse
from collections import Counter
import fnmatch
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tarfile
import tempfile

import core
from fileops import file_sha256

FILES = ("job.json", "report.md", "voices.json", "profiles.json", "NOTES.md")
FOLDERS = ("voices", "parts", "scratch", "bulk/logs")
MANIFEST = "bulk/split/parts.json"
MAX_BYTES = 8 << 30  # unpacked: a job without its media is a few hundred MB
# What Windows can't have in a file name, wherever the archive was packed.
UNSAFE = re.compile(r'[:\\<>"|?*\x00-\x1f]|[ .]$|^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$', re.I)


def is_kept(name):
    return name in FILES or name == MANIFEST or name.startswith(tuple(f"{folder}/" for folder in FOLDERS))


def stays_local(name):
    return name == "NOTES.md" or name.startswith("scratch/")


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"missing {path.name} in {path.parent}") from None


def check(root, slug):
    """Whether a job's folder holds a delivered job with every part final. Returns what it counted."""
    job = read(root / "job.json")
    if job.get("slug") != slug:
        raise ValueError(f"this is {job.get('slug')!r}, not {slug!r}")
    if not job.get("delivered"):
        raise ValueError(f"{slug} isn't delivered yet")
    counts = Counter()
    for part in read(root / MANIFEST)["parts"]:
        m = core.PART_NAME.fullmatch(part["name"])
        if not m or m["slug"] != slug:
            raise ValueError(f"unexpected part {part['name']!r} in {MANIFEST}")
        script = read(root / "parts" / m["nn"] / "script.json")
        lines = script["lines"]
        if lines and not script.get("ready"):
            raise ValueError(f"{part['name']}: its script isn't marked ready")
        for voice in job["voices"] if lines else []:
            state = read(root / "parts" / (m["nn"] + core.VOICE_SUFFIX[voice]) / "state.json")
            if state.get("stage") != "final" or state.get("problem"):
                raise ValueError(f"{part['name']}: not final in the {voice} voice")
            # Parts rendered before QA kept receipts have none.
            if len(state.get("qa_take_hashes", lines)) != len(lines):
                raise ValueError(f"{part['name']}: its checked takes don't match its lines")
        counts.update(
            parts=1, lines=len(lines), captions=len(script.get("captions", [])), signs=len(script.get("signs", []))
        )
    return counts


def summary(counts):
    return ", ".join(f"{counts[k]} {k}" for k in ("parts", "lines", "captions", "signs"))


def kept_files(root, exclude=()):
    """(path, name in the archive) of everything a job keeps, in a stable order."""
    names = [n for n in (*FILES, MANIFEST) if (root / n).is_file()]
    for folder in FOLDERS:
        names += sorted(p.relative_to(root).as_posix() for p in (root / folder).rglob("*") if p.is_file())
    for name in names:
        path = root / name
        short = path.name
        if path.is_symlink() or "__pycache__" in name.split("/") or short.endswith(".tmp"):
            continue
        if not any(fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(short, pattern) for pattern in exclude):
            yield path, name


def anonymous(entry):
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = ""
    return entry


def pack(slug, exclude=()):
    root = core.job_dir(slug)
    if core.job_layout(slug) != "bulk":
        raise ValueError(f"{slug} was made by an older version, with another layout: copy its folder by hand")
    print(summary(check(root, slug)))
    out = core.bulk_dir(slug) / f"{slug}-archive.tar"
    working = out.with_name(out.name + ".working")
    count = 0
    with tarfile.open(working, "w") as tar:
        for path, name in kept_files(root, exclude):
            check_name(name)  # say so here, while the box still exists to rename it
            tar.add(path, arcname=name, recursive=False, filter=anonymous)
            count += 1
    os.replace(working, out)
    print(f"{count} files, {out.stat().st_size / 1e6:.0f} MB\n{file_sha256(out)}  {out}")
    return out


def check_name(name):
    if not is_kept(name) or any(not p or p in (".", "..") or UNSAFE.search(p) for p in name.split("/")):
        raise ValueError(f"unexpected file {name!r}")


def unpack(archive, sha, folder):
    """Extract a checked archive into an empty folder."""
    if file_sha256(archive) != sha.lower():
        raise ValueError("the archive doesn't match that SHA-256")
    with tarfile.open(archive, "r:") as tar:
        entries = tar.getmembers()
        seen = set()
        for entry in entries:
            check_name(entry.name)
            if not entry.isfile():
                raise ValueError(f"{entry.name!r} isn't a plain file")
            # Windows would write the second over the first.
            if entry.name.casefold() in seen:
                raise ValueError(f"two entries named {entry.name!r}")
            seen.add(entry.name.casefold())
        if sum(entry.size for entry in entries) > MAX_BYTES:
            raise ValueError(f"it unpacks to more than {MAX_BYTES >> 30} GiB")
        tar.extractall(folder, members=entries, filter="data")


def install(slug, archive, sha, dest=None):
    dest = Path(dest or core.WORK / "cloud" / "jobs" / slug)
    dest.mkdir(parents=True, exist_ok=True)
    home = dest.resolve()
    stage = Path(tempfile.mkdtemp(prefix=".incoming-", dir=home))
    try:
        unpack(archive, sha, stage)
        counts = check(stage, slug)
        moves, results, stayed = [], Counter(), []
        for path in sorted(p for p in stage.rglob("*") if p.is_file()):
            name = path.relative_to(stage).as_posix()
            target = home / name
            if target.is_symlink() or not target.resolve().is_relative_to(home):
                raise ValueError(f"{target} is a link out of the job's folder")
            if not target.exists():
                results["new"] += 1
            elif not target.is_file():
                raise ValueError(f"{target} isn't a file")
            elif file_sha256(target) == file_sha256(path):
                results["unchanged"] += 1
                continue
            elif stays_local(name):
                stayed.append(name)
                continue
            else:
                results["replaced"] += 1
            moves.append((path, target))
        # Every entry is checked before the first one moves.
        for path, target in moves:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(path, target)
    finally:
        shutil.rmtree(stage)
    print(summary(counts))
    print(f"{results['new']} new files, {results['replaced']} replaced, {results['unchanged']} unchanged in {dest}")
    for name in stayed:
        print(f"  kept this machine's {name}: the box's is only in the archive")
    for film in read(home / "job.json")["delivered"].get("published", {}).get("files", []):
        print(f"published on the box: {film['sha256']}  {film['path']}")
    return results, stayed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    a = sub.add_parser("pack", help="on the box: write the archive and print its SHA-256")
    a.add_argument("slug")
    a.add_argument("--exclude", action="append", default=[], metavar="PATTERN")
    b = sub.add_parser("install", help="on the directing machine: check the archive and install it")
    b.add_argument("slug")
    b.add_argument("archive", type=Path)
    b.add_argument("sha256")
    args = ap.parse_args()
    try:
        if args.command == "pack":
            pack(args.slug, args.exclude)
        else:
            install(args.slug, args.archive, args.sha256)
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError) as exc:
        sys.exit(f"{args.command} stopped: {exc}")


if __name__ == "__main__":
    main()
