"""Copy one big file to or from a rented box over several SSH connections, resumably.

    scripts/cloud.py transfer send <local file> <absolute path on the box> -F <ssh config>
    scripts/cloud.py transfer get <absolute path on the box> <local file> -F <ssh config>

One scp stream often gets a fraction of the line, and a dropped one starts over.
This moves the file in pieces, each checked by SHA-256 and tried again on
its own, then joins them, checks the whole file's hash and only then gives it its
name. Run it again after a failure: pieces that arrived are kept (in
<destination>.pieces) and not sent again. A destination that already exists is
never replaced: the same file counts as done, another one is an error.

--host names the host in the config (box). --relay names another host entry for the
same box, such as Vast's relay: every third try of a piece uses it, and when --host stops
answering, everything after that goes to it first.
Runs with any Python 3.11 or later; the box needs only a shell and coreutils.
"""

import argparse
import concurrent.futures
import hashlib
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

from dubbing import core
from dubbing.fileops import file_sha256 as local_sha

PIECE = 48 << 20
TRIES = 6
BLOCK = 1 << 20
NO_ANSWER = 255  # ssh's own exit code: the connection failed, not the command


class TransferError(Exception):
    pass


class Box:
    def __init__(self, config, host="box", relay=None):
        self.config, self.host, self.relay = config, host, relay

    def command(self, script, attempt=0):
        host = self.relay if self.relay and attempt % 3 == 2 else self.host
        return ["ssh", "-F", str(self.config), host, script]

    def run(self, script, attempt=0, check=False, **kw):
        kw.setdefault("stdout", subprocess.PIPE)
        kw.setdefault("stderr", subprocess.PIPE)
        if "input" not in kw and "stdin" not in kw:
            kw["stdin"] = subprocess.DEVNULL
        command = self.command(script, attempt)
        done = subprocess.run(command, **kw)
        # Of several streams that lose this host together, only the first changes over.
        if done.returncode == NO_ANSWER and self.relay and command[3] == self.host:
            self.host, self.relay = self.relay, self.host
        if check and done.returncode:
            raise TransferError(done.stderr.decode(errors="replace").strip() or f"ssh exit {done.returncode}")
        return done

    def sha(self, path, attempt=0):
        """A file's SHA-256 on the box, or None when it isn't there."""
        q = shlex.quote(path)
        out = self.run(f"if [ -f {q} ]; then sha256sum < {q}; else echo none; fi", attempt, check=True).stdout.split()
        return None if out[0] == b"none" else out[0].decode()


def box_options(parser, required=False):
    """The options every command for a box takes. One that names its job finds the settings itself."""
    where = None if required else "default work/cloud/<slug>/config"
    parser.add_argument("-F", dest="config", required=required, metavar="SSH_CONFIG", help=where)
    parser.add_argument("--host", default="box")
    parser.add_argument("--relay")


def box_of(args):
    return Box(args.config or core.rental_dir(args.slug) / "config", args.host, args.relay)


def pieces(size):
    """(index, start, length) of each piece. An empty file is one empty piece."""
    return [(i, a, min(PIECE, size - a)) for i, a in enumerate(range(0, max(size, 1), PIECE))]


def move(work, todo, streams):
    """Run `work` on every piece, `streams` at a time, with a line of progress now and then."""
    began = time.monotonic()
    moved = 0
    pool = concurrent.futures.ThreadPoolExecutor(streams)
    try:
        waiting = [pool.submit(work, *piece) for piece in todo]
        for n, future in enumerate(concurrent.futures.as_completed(waiting), 1):
            moved += future.result()
            if n % 5 == 0 or n == len(todo):
                rate = moved / 1e6 / max(time.monotonic() - began, 0.001)
                print(f"{n}/{len(todo)} pieces, {rate:.1f} MB/s", flush=True)
    finally:
        # One piece failed for good: don't start the ones still queued.
        pool.shutdown(wait=True, cancel_futures=True)


def tries(step, label):
    """`step(attempt)` until it returns something other than None."""
    error = "no answer"
    for attempt in range(TRIES):
        if attempt:
            time.sleep(min(2**attempt, 15))
        try:
            result = step(attempt)
            if result is not None:
                return result
            error = "it arrived damaged"
        except (TransferError, OSError) as exc:
            error = str(exc)
    raise TransferError(f"{label} failed {TRIES} times: {error}")


def sha_there(box, remote):
    """The file's SHA-256 on the box (None: no such file), asked again while the connection fails."""
    return tries(lambda attempt: (box.sha(remote, attempt),), f"asking for {remote}")[0]


def answer(box, script, label):
    """A script's result, run again while the connection fails."""

    def step(attempt):
        done = box.run(script, attempt)
        if done.returncode == NO_ANSWER:
            raise TransferError(done.stderr.decode(errors="replace").strip() or "the connection failed")
        return done

    return tries(step, label)


def send(box, local, remote, streams=6):
    local = Path(local)
    whole = local_sha(local)
    there = sha_there(box, remote)
    if there == whole:
        print(f"already there: {remote}")
        return whole
    if there:
        raise TransferError(f"{remote} is another file: remove it or choose another name")
    folder = shlex.quote(f"{remote}.pieces")
    if (made := answer(box, f"mkdir -p {folder}", "making its folder")).returncode:
        raise TransferError(made.stderr.decode(errors="replace").strip())

    def one(i, start, length):
        piece = f"{remote}.pieces/{i:05d}"
        want = local_sha(local, start, length)

        def step(attempt):
            if box.sha(piece, attempt) == want:
                return 0 if attempt == 0 else length  # 0: it was there from an earlier run
            with local.open("rb") as f:
                f.seek(start)
                data = f.read(length)
            box.run(f"cat > {shlex.quote(piece)}", attempt, check=True, input=data)
            return length if box.sha(piece, attempt) == want else None

        return tries(step, f"piece {i}")

    todo = pieces(local.stat().st_size)
    move(one, todo, streams)
    # Name each piece: a longer file sent here before may have left more of them.
    names = " ".join(f"{folder}/{i:05d}" for i, _, _ in todo)
    joined, final = shlex.quote(f"{remote}.joining"), shlex.quote(remote)
    done = answer(
        box,
        f"[ -d {folder} ] && cat {names} > {joined} && echo {shlex.quote(whole + '  ' + remote + '.joining')} | sha256sum -c - > /dev/null "
        f"&& [ ! -e {final} ] && mv {joined} {final} && rm -r {folder}",
        "joining the pieces",
    )
    # A join whose connection dropped may have finished there: the next try finds no pieces.
    if done.returncode and sha_there(box, remote) != whole:
        raise TransferError(f"could not join the pieces: {done.stderr.decode(errors='replace').strip()}")
    return whole


def get(box, remote, local, streams=6):
    local = Path(local)
    whole = sha_there(box, remote)
    if whole is None:
        raise TransferError(f"no file {remote} on the box")
    if local.exists():
        if local_sha(local) == whole:
            print(f"already here: {local}")
            return whole
        raise TransferError(f"{local} is another file: remove it or choose another name")
    size = int(answer(box, f"wc -c < {shlex.quote(remote)}", "asking its size").stdout)
    folder = local.with_name(local.name + ".pieces")
    folder.mkdir(parents=True, exist_ok=True)

    def one(i, start, length):
        piece = folder / f"{i:05d}"
        # PIECE is whole blocks, so dd can seek to it; the last piece simply ends early.
        read = f"dd if={shlex.quote(remote)} bs={BLOCK} skip={start // BLOCK} count={PIECE // BLOCK} 2>/dev/null"

        def step(attempt):
            want = box.run(f"{read} | sha256sum", attempt, check=True).stdout.split()[0].decode()
            if piece.exists() and piece.stat().st_size == length and local_sha(piece) == want:
                return 0
            with piece.open("wb") as f:
                box.run(read, attempt, check=True, stdout=f)
            return length if local_sha(piece) == want else None

        return tries(step, f"piece {i}")

    todo = pieces(size)
    move(one, todo, streams)
    joined = local.with_name(local.name + ".joining")
    digest = hashlib.sha256()
    with joined.open("wb") as out:
        for i, _, _ in todo:
            with (folder / f"{i:05d}").open("rb") as f:
                while block := f.read(BLOCK):
                    digest.update(block)
                    out.write(block)
        out.flush()
        os.fsync(out.fileno())
    if digest.hexdigest() != whole:
        joined.unlink()
        raise TransferError("the joined file's hash is wrong: did the file change on the box?")
    if local.exists():
        raise TransferError(f"{local} appeared meanwhile: the download is in {joined}")
    joined.rename(local)
    for i, _, _ in todo:
        (folder / f"{i:05d}").unlink()
    try:
        folder.rmdir()
    except OSError:
        pass  # pieces of a longer file that was here before: not this run's to delete
    return whole


def as_typed(path):
    """A path on the box as it was typed. Git Bash puts its own folder before one that starts with /
    when it runs a Windows program: C:/Program Files/Git/workspace/film.mp4 for /workspace/film.mp4."""
    if sys.platform != "win32" or not os.environ.get("MSYSTEM"):
        return path
    try:
        root = subprocess.run(["cygpath", "-m", "/"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return path
    return path[len(root) - 1 :] if root.endswith("/") and path.lower().startswith(root.lower()) else path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("direction", choices=("send", "get"))
    ap.add_argument("source")
    ap.add_argument("destination")
    box_options(ap, required=True)
    ap.add_argument("--streams", type=int, default=6)
    args = ap.parse_args()
    if args.streams < 1:
        ap.error("--streams must be at least 1")
    there = "destination" if args.direction == "send" else "source"
    setattr(args, there, as_typed(getattr(args, there)))
    if not getattr(args, there).startswith("/"):
        ap.error("give the path on the box in full, from /")
    began = time.monotonic()
    box = box_of(args)
    try:
        sha = (send if args.direction == "send" else get)(box, args.source, args.destination, args.streams)
    except (TransferError, OSError) as exc:
        sys.exit(f"{args.direction} failed: {exc}")
    print(f"{sha}  {args.destination}\nSHA-256 checked, {time.monotonic() - began:.0f} s")
