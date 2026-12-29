"""Show a job's rented box, or destroy it once the job is home.

    scripts/cloud.py box <slug> [--destroy [--unfinished]]

The box is the instance labelled dub-anything/<slug> on the Vast account; no other is
looked at or touched. Shows its state, its price and what it has cost so far, and where SSH
finds it. The instance's own keys are in the same reply and are never printed.

--destroy ends the rental for good, so the job must be home first: archive install has run
(work/cloud/jobs/<slug>/job.json) and the film its receipt names is on this machine with the
recorded hash. --unfinished gives up a job that was never delivered. The label is read
again just before, and the account afterwards, to see that the box is gone. Then it prints
what the box was charged, for the job's notes.

Needs the `vastai` CLI, signed in (docs/cloud/provisioning.md).
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from dubbing import core
from dubbing.fileops import file_sha256

LABEL = "dub-anything/"
SHARES = {"gpu": "GPU", "disk": "disk", "bwd": "traffic", "bwu": "traffic"}  # Vast's names for a charge's items


def vastai(*args):
    """What the CLI printed, or an exit with its complaint."""
    tool = shutil.which("vastai") or shutil.which("vastai", path=str(Path.home() / ".local" / "bin"))
    if not tool:
        raise SystemExit("no vastai here: uv tool install vastai")
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    run = subprocess.run([tool, *args], capture_output=True, text=True, encoding="utf-8", env=env, check=False)
    if run.returncode:
        said = re.sub(r"[0-9a-f]{32,}", "<key>", (run.stderr or run.stdout).strip())
        raise SystemExit(f"vastai {args[0]} failed: {said[:300]}")
    return run.stdout


def boxes(slug):
    """The instances labelled for this job."""
    reply = vastai("show", "instances", "--raw")
    found = json.loads(reply[reply.index("[") :])
    return [box for box in found if box.get("label") == LABEL + slug]


def direct_port(box):
    """The host's own port for the box's SSH, or None when it has only Vast's relay."""
    return ((box.get("ports") or {}).get("22/tcp") or [{}])[0].get("HostPort")


def row(box, now=None):
    """One box in a line, without its keys."""
    hours = max(0.0, ((now or time.time()) - (box.get("start_date") or now or time.time())) / 3600)
    price = box.get("dph_total") or 0.0
    direct = direct_port(box)
    ssh = [f"{(box.get('public_ipaddr') or '').strip()}:{direct}"] if direct else []
    ssh += [f"{box['ssh_host']}:{box['ssh_port']} (relay)"] if box.get("ssh_host") else []
    return (
        f"{box['id']}  {box['label']}  {box.get('actual_status')}  {box.get('gpu_name')}  "
        f"${price:.4f}/h for {hours:.1f} h: about ${price * hours:.2f}  ssh {', '.join(ssh) or 'not up yet'}"
    )


def charge(box):
    """What the account has been charged for a box, in a line, or None while no charge lists it."""
    now = time.time()
    since, until = (
        time.strftime("%Y-%m-%d", time.gmtime(t)) for t in ((box.get("start_date") or now) - 86400, now + 86400)
    )
    query = ("show", "invoices-v1", "--charges", "-s", since, "-e", until, "--latest-first", "--limit", "100", "--raw")
    token = None
    for _ in range(20):  # pages; an account with other work on it can have hundreds of charges a day
        reply = vastai(*query, *(("--next-token", token) if token else ()))
        page = json.loads(reply[reply.index("{") :])
        for found in page["results"]:
            if found.get("source") != f"instance-{box['id']}":
                continue
            shares = {}
            for item in found.get("items") or []:
                name = SHARES.get(item.get("type"), item.get("type"))
                shares[name] = shares.get(name, 0) + (item.get("amount") or 0)
            parts = ", ".join(f"{name} ${amount:.2f}" for name, amount in shares.items())
            return f"${found['amount']:.2f}" + (f" ({parts})" if parts else "")
        token = page.get("next_token")
        if not token:
            break
    return None


def not_home(slug):
    """Why the job isn't safe here yet, or None when it is."""
    path = core.brought_dir(slug) / "job.json"
    if not path.is_file():
        return f"no {path}: cloud.py archive install hasn't run"
    delivered = json.loads(path.read_text(encoding="utf-8")).get("delivered") or {}
    films = (delivered.get("published") or {}).get("files") or []
    if not films:
        return f"{path} records no delivery"
    for film in films:
        if not Path(film["path"]).is_file():
            return f"{film['path']} isn't on this machine"
        if file_sha256(film["path"]) != film["sha256"]:
            return f"{film['path']} isn't the film that was delivered"
    return None


def destroy(slug, unfinished):
    found = boxes(slug)
    if len(found) != 1:
        raise SystemExit(
            f"{len(found)} boxes are labelled {LABEL}{slug}: destroy by ID, after checking each one's label"
        )
    if not unfinished and (why := not_home(slug)):
        raise SystemExit(f"not destroyed: {why}")
    print(row(found[0]))
    vastai("destroy", "instance", str(found[0]["id"]), "-y")
    for _ in range(6):
        if not any(box["id"] == found[0]["id"] for box in boxes(slug)):
            print(f"{found[0]['id']} is destroyed and gone from the account")
            try:
                cost = charge(found[0]) or "not listed yet"
            except (SystemExit, LookupError, ValueError) as e:  # the box is gone all the same
                cost = f"can't be read ({e})"
            print(f"charged so far: {cost}; the last minutes are billed a little later")
            return
        time.sleep(5)
    raise SystemExit(f"{found[0]['id']} is still on the account: look at vastai show instances")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("slug")
    parser.add_argument("--destroy", action="store_true")
    parser.add_argument("--unfinished", action="store_true", help="with --destroy: the job was never delivered")
    args = parser.parse_args()
    if args.unfinished and not args.destroy:
        parser.error("--unfinished goes with --destroy")
    if args.destroy:
        return destroy(args.slug, args.unfinished)
    found = boxes(args.slug)
    print("\n".join(row(box) for box in found) or f"no box is labelled {LABEL}{args.slug}")


if __name__ == "__main__":
    sys.exit(main())
