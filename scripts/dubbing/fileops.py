"""File operations shared by the runner, QA, and standalone tools.

Keep this module standard-library only. In particular, importing it must not
select a job, probe the GPU, or configure a model cache.
"""

import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path


def file_sha256(path, start=0, count=None):
    """SHA-256 of a file or one bounded piece, without buffering the whole file."""
    with open(path, "rb") as stream:
        if start:
            stream.seek(start)
        if count is None:
            return hashlib.file_digest(stream, "sha256").hexdigest()
        digest = hashlib.sha256()
        while count > 0 and (block := stream.read(min(1 << 20, count))):
            digest.update(block)
            count -= len(block)
        return digest.hexdigest()


def take_fingerprint(path):
    """Existing short key used in heard.json, converted.json and kept takes."""
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha1").hexdigest()[:16]


def json_sha256(value):
    """Stable evidence ID, independent of dictionary insertion order."""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def save_text(path, text, newline=None, *, retry_delays=(0.02, 0.05, 0.1, 0.25, 0.5)):
    """Write a file so a reader sees the old one or the new one, never part of one:
    the runner, the director and the tools read each other's files while they work,
    and a write cut short would otherwise leave a file that stops the next reader, or
    one whose being there says a step is done. `newline` is open()'s."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline=newline) as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows refuses the swap while a reader or a scanner has the file open.
        for pause in (*retry_delays, None):
            try:
                temporary.replace(path)
                return
            except PermissionError:
                if pause is None:
                    raise
                time.sleep(pause)
    finally:
        temporary.unlink(missing_ok=True)


def save_checkpoint(path, value):
    """Persist a generation or QA receipt with its existing on-disk format and retry budget."""
    save_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n", retry_delays=(0.02, 0.05, 0.1))


def try_lock(stream):
    """Take an exclusive lock until close. Report contention as BlockingIOError on both platforms."""
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except PermissionError as exc:
            # A held Windows byte-range lock reports EACCES.
            raise BlockingIOError(*exc.args) from exc
    else:
        import fcntl

        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def exclusive_lock(path, *, wait=True):
    """Serialize writers using a dedicated lock file. Closing it releases the lock even on failure."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        while True:
            try:
                try_lock(stream)
                break
            except BlockingIOError:
                if not wait:
                    raise
                time.sleep(0.2)
        yield
