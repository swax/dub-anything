"""Verified library publication and the lifecycle of regenerable job files.

The runner owns job.json and the per-job run lock. Publication also serializes
different jobs that might target the same file in the library.
"""

import os
import pathlib
import shutil
import stat
import time

from dubbing import core
from dubbing.fileops import exclusive_lock, file_sha256
from dubbing.media.deliver import SUFFIX, delivered_name


class PublicationConflict(Exception):
    """A library file or staged copy no longer matches the expected inputs."""


def publish(job, delivered, earlier):
    """Check every destination, stage and verify each copy, then retire the old name."""
    with exclusive_lock(core.WORK / "publish.lock"):
        return _publish(job, pathlib.Path(delivered), earlier)


def _publish(job, delivered, earlier):
    original = pathlib.Path(job["original"])
    folder = original.parent
    # Only new dub jobs have a fingerprint of the library input from intake.
    intake = job.get("original_sha256")
    video = delivered_name(original) if intake else folder / delivered.name
    sidecars = sorted(
        f
        for f in delivered.parent.iterdir()
        if f != delivered and f.name.startswith(delivered.stem + ".") and (not intake or f.suffix in {".srt", ".ass"})
    )
    before = {pathlib.Path(f["path"]): f["sha256"] for f in (earlier or {}).get("files", [])}
    if intake and earlier and earlier.get("path") and not original.exists():
        # Earlier versions kept the input stem, sometimes including a remaster
        # label. Only retire a prior name in this folder with a receipt for it.
        previous = pathlib.Path(earlier["path"])
        old_names = {original.with_suffix(".mkv"), original.with_name(original.stem + SUFFIX + ".mkv")}
        if previous != video and previous in old_names and previous in before:
            original = previous
            intake = before[previous]
    if intake:
        before.setdefault(original, intake)

    def already_published(target, digest):
        """Return whether this exact copy is present. Reject any unexpected version."""
        if target.is_symlink():
            raise PublicationConflict(f"refusing to replace a link at {target}")
        current = file_sha256(target) if target.exists() else None
        if current is not None and current not in (digest, before.get(target)):
            raise PublicationConflict(
                f"the library file at {target} differs from this job's input or previous delivery"
            )
        return current == digest

    # Find conflicts in every destination before publishing any file. A sidecar
    # conflict must not leave an unrecorded video that prevents the next attempt.
    planned = [(delivered, video, file_sha256(delivered))]
    planned += [(f, folder / (video.stem + f.name[len(delivered.stem) :]), file_sha256(f)) for f in sidecars]
    remove_original = intake and video != original
    if remove_original:
        already_published(original, intake)
    if intake and not original.exists() and not video.exists():
        raise PublicationConflict(f"library input is missing: {original}")
    for _, target, digest in planned:
        already_published(target, digest)
    files = []
    for f, target, digest in planned:
        if not already_published(target, digest):
            tmp = folder / f".{f.name}.{os.getpid()}.{time.time_ns()}.partial"
            try:
                shutil.copy2(f, tmp)
                if file_sha256(tmp) != digest:
                    raise PublicationConflict(f"the library copy of {f.name} doesn't match the delivery")
                # Copying a large video takes time. Check the destination again.
                if not already_published(target, digest):
                    os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
        files.append({"path": str(target), "sha256": digest, "size": target.stat().st_size})
    if remove_original and original.exists():
        # Both paths must still match before retiring the input, even for MKV to MKV.
        source_stat = original.stat()
        already_published(original, intake)
        if file_sha256(video) != files[0]["sha256"]:
            raise PublicationConflict(f"the published video changed during delivery: {video}")
        latest = original.stat()
        if not os.path.samestat(source_stat, latest) or (source_stat.st_mtime_ns, source_stat.st_size) != (
            latest.st_mtime_ns,
            latest.st_size,
        ):
            raise PublicationConflict(f"the library input changed during delivery: {original}")
        original.unlink()
    return {"path": files[0]["path"], "files": files, "at": time.strftime("%Y-%m-%d %H:%M")}


def bulk_folders(slug):
    """A job's own regenerable folders: its bulk/, or for a job made before bulk/
    (core.job_layout) what has gone there since: media/, logs/ and each part's
    references, takes and sign sheets (core.BULKY)."""
    home = core.job_dir(slug)
    if core.job_layout(slug) != "folder":
        return [core.bulk_dir(slug)]
    nested = [part / sub for part in sorted((home / "parts").glob("*")) for sub in core.BULKY]
    return [home / "media", home / "logs"] + nested


def tree_size(paths):
    """Bytes under the paths, a file hard-linked twice counted once."""
    seen, total = set(), 0
    for root in paths:
        root = pathlib.Path(root)
        files = [root] if root.is_file() else (pathlib.Path(d) / f for d, _, fs in os.walk(root) for f in fs)
        for f in files:
            try:
                st = os.stat(f, follow_symlinks=False)
            except OSError:
                continue
            if (st.st_dev, st.st_ino) not in seen:
                seen.add((st.st_dev, st.st_ino))
                total += st.st_size
    return total


def gib(n):
    return f"{n / 2**30:.2f} GiB"


def verified_publication(done):
    """Require a receipt for the published video itself as well as every sidecar."""
    published = done.get("published") or {}
    files = published.get("files") or []
    if not files or not published.get("path") or files[0].get("path") != published["path"]:
        if published:
            print("  missing publication receipt for the library video")
        return False
    safe = True
    for entry in files:
        path = pathlib.Path(entry["path"])
        ok = path.is_file() and file_sha256(path) == entry.get("sha256")
        safe &= ok
        print(f"  {path}: " + ("published, SHA-256 matches" if ok else "MISSING OR CHANGED since publishing"))
    return safe


def cleanup(job, *, delete=False, force=False):
    """List what a delivered job keeps and what it can delete; with --delete, delete it.
    Kept: everything at the top of work/jobs/<slug>/ (scripts, states, the cast, notes,
    scratch, the report) and the dub published in the library. Deleted: the job's
    bulk/ (the source copy, split parts and renders, per-line references, kept takes,
    sign sheets, logs) and VoiceStudio's folders for its parts. Before deleting, the
    published files are checked against the hashes recorded when they were published:
    a dub that exists only in bulk/ is deleted only with --force."""
    slug = job["slug"]
    home = core.job_dir(slug)
    own = bulk_folders(slug)
    keep = sorted(p for p in home.iterdir() if p not in own)
    # An earlier layout keeps a part's regenerable folders inside the part's own.
    nested = [d for d in own if d.parent != home and d.exists()]
    print(f"{slug}: keep {gib(tree_size(keep) - tree_size(nested))} in {home}:")
    print("  " + "  ".join(p.name + ("/" if p.is_dir() else "") for p in keep))
    done = job.get("delivered") or {}
    safe = verified_publication(done)
    if not done:
        print("  not delivered yet")
    elif not done.get("published"):
        print(f"  the dub was not published in the library: {done['path']} is the only copy")
    # Slugs have no hyphens, so this includes re-preps and excludes other jobs.
    drop = [d for d in own if d.exists()] + sorted(core.JOBS.glob(f"{slug}-*"))
    sizes = {d: tree_size([d]) for d in drop}
    print(f"delete {gib(sum(sizes.values()))}:")
    backend = [d for d in drop if d.parent == core.JOBS]
    for d in drop:
        if d not in backend and d not in nested:
            print(f"  {d}  {gib(sizes[d])}")
    if nested:
        names = ", ".join(f"{sub}/" for sub in core.BULKY)
        print(f"  {home / 'parts'}: {len(nested)} folders ({names})  {gib(sum(sizes[d] for d in nested))}")
    if backend:
        names = f"{backend[0].name}" + (f" ... {backend[-1].name}" if len(backend) > 1 else "")
        n = sum(sizes[d] for d in backend)
        print(f"  {core.JOBS}: {len(backend)} VoiceStudio folders, {names}  {gib(n)}")
    if not delete:
        print("nothing deleted: --delete deletes these" + ("" if safe else " (with --force, see above)"))
        return 0
    if not safe and not force:
        raise SystemExit("not deleting: the dub isn't verified in the library (--force deletes anyway)")
    return delete_bulk(job, drop, own, sizes)


def path_crosses_link(path):
    """Reject redirected ancestors, while allowing Windows short names and case aliases."""
    path = pathlib.Path(path).absolute()
    try:
        for current in (path, *path.parents):
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                return True  # FILE_ATTRIBUTE_REPARSE_POINT includes Windows junctions.
    except OSError:
        return True  # A path we cannot verify is never a deletion target.
    return False


def delete_bulk(job, drop, own, sizes):
    slug = job["slug"]
    own_targets = {d.resolve() for d in own if not path_crosses_link(d)}
    backend_root = None if path_crosses_link(core.JOBS) else core.JOBS.resolve()

    def writable(func, path, _):
        os.chmod(path, 0o666)  # Windows refuses to delete a read-only file
        func(path)

    failed = []
    for d in drop:
        # Only the job's own folders, never through a link to somewhere else.
        target = None if path_crosses_link(d) else d.resolve()
        mine = target in own_targets or (
            target is not None and target.parent == backend_root and target.name.startswith(f"{slug}-")
        )
        if not mine:
            failed.append(f"{d}: not one of the job's own folders")
            continue
        try:
            shutil.rmtree(target, onerror=writable)
        except OSError as error:
            failed.append(f"{d}: {error}")
    freed = sum(n for d, n in sizes.items() if not d.exists())
    job["cleaned"] = {"at": time.strftime("%Y-%m-%d %H:%M"), "freed": freed}
    print(f"deleted {gib(freed)}")
    for line in failed:
        print(f"  not deleted: {line}")
    return 1 if failed else 0
