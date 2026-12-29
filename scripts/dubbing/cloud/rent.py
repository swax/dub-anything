"""Rent a box for a job, and see that it is fit for the work.

    scripts/cloud.py rent <slug> <offer> --max-price 0.40 [--disk 150] [--setup [<option> ...]]

<offer> is an ID from cloud.py offers. --max-price is the most the user agreed to pay an
hour. An offer that now costs more, one whose address isn't where its listing says, and a
second box for the same job are refused before anything is rented. When this command was
cut short, the same one again goes on with the box the job already has. In order:

1. The job gets an SSH key of its own, in work/cloud/<slug>/.
2. The box is rented under the label dub-anything/<slug>, with the watchdog started at
   every boot. When somebody else has just taken the GPU, Vast creates a box that never
   starts: that one is destroyed again.
3. work/cloud/<slug>/config is written, which the other cloud.py commands take as -F.
   `box` there is the host's own SSH port and `relay` is Vast's.
4. The box is tried out: its card, the cores and memory that are really its own, and how
   fast Hugging Face and SSH answer. Too slow a box ends this command with exit code 3.

--setup goes on to start scripts/cloud_setup.sh there, detached, with the options after it
(--eager-tts, --american). It sends the terms saved in work/cloud/model-terms.txt, and
this checkout's commits when GitHub doesn't have them. Follow /workspace/setup.log.

Vast's answer to a rental holds the box's own API key. It is never printed or kept.
Needs the `vastai` CLI, signed in (docs/cloud/provisioning.md).
"""

import argparse
import io
import json
import shlex
import subprocess
import sys
import tarfile
import time
from pathlib import Path

from dubbing import core
from dubbing.cloud import remote, sync
from dubbing.cloud.box import LABEL, boxes, row, vastai
from dubbing.cloud.cloud_offers import locate, verdict
from dubbing.cloud.transfer import Box, TransferError
from dubbing.fileops import save_text

IMAGE = "nvidia/cuda:12.8.1-runtime-ubuntu22.04"
REPO_URL = "https://github.com/swax/dub-anything.git"
SLOW_DOWNLOAD = 20e6  # bytes/s from Hugging Face: 26 GB of models take over 20 minutes below this
SLOW_SSH = 3.0  # s for a command that does nothing; a good box takes about one
CONFIG = """Host box
  HostName {host}
  Port {port}
Host relay
  HostName {relay}
  Port {relay_port}
Host *
  User root
  IdentityFile "{folder}/id_ed25519"
  IdentitiesOnly yes
  UserKnownHostsFile "{folder}/known_hosts"
  StrictHostKeyChecking accept-new
  ConnectTimeout 15
  ConnectionAttempts 4
  ServerAliveInterval 30
  LogLevel ERROR
"""
# One value a line. The cores are the container's quota ("max" without one), not the host's.
LOOK = r"""
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | head -1
cat /sys/fs/cgroup/cpu.max 2>/dev/null ||
  echo $(cat /sys/fs/cgroup/cpu/cpu.cfs_quota_us /sys/fs/cgroup/cpu/cpu.cfs_period_us)
nproc
awk '/^MemTotal/ {print $2 * 1024}' /proc/meminfo
cat /sys/fs/cgroup/memory.max 2>/dev/null || cat /sys/fs/cgroup/memory/memory.limit_in_bytes
curl -sL -o /dev/null -m 12 --range 0-314572799 -w '%{speed_download}\n' \
  https://huggingface.co/Systran/faster-whisper-large-v3/resolve/main/model.bin
"""


def folder_of(slug):
    return core.WORK / "cloud" / slug


def find(offer, disk):
    """The offer as it stands, priced with this much disk, or None once it has gone."""
    reply = vastai("search", "offers", f"ask_contract_id={offer}", "--storage", str(disk), "--raw")
    return next((found for found in json.loads(reply[reply.index("[") :]) if found["id"] == offer), None)


def refusal(slug, offer, max_price):
    """Why not to rent this offer for this job, or None."""
    if offer is None:
        return "the offer has gone: search again"
    if offer["dph_total"] > max_price:
        return f"it costs ${offer['dph_total']:.4f}/h with its disk, over the ${max_price:.2f} agreed"
    if problem := verdict(offer.get("geolocation"), locate(offer.get("public_ipaddr", "")).get("country")):
        return problem
    if there := boxes(slug):
        return "the job has a box already:\n" + "\n".join(map(row, there))
    return None


def own_key(folder):
    """The public half of the job's SSH key, made on first use."""
    folder.mkdir(parents=True, exist_ok=True)
    key = folder / "id_ed25519"
    if not key.exists():
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "dub-anything", "-f", str(key)], check=True
        )
    return key.with_name("id_ed25519.pub").read_text(encoding="utf-8").strip()


def create(slug, offer, disk):
    """Rent the offer and return the new box's ID."""
    label = LABEL + slug
    onstart = core.ROOT / "scripts" / "cloud_onstart.sh"
    reply = vastai(
        *("create", "instance", str(offer), "--image", IMAGE, "--disk", str(disk), "--ssh", "--direct"),
        *("--label", label, "--env", f"-e DUB_LABEL={label}", "--onstart", str(onstart), "--raw"),
    )
    try:
        made = json.loads(reply[reply.index("{") : reply.rindex("}") + 1]).get("new_contract")
    except ValueError:
        made = None
    if not made:  # say nothing of the reply itself: it may hold the key
        raise SystemExit("Vast's reply names no box: look at vastai show instances before renting again")
    return made


def wait(slug, made, new=True, minutes=10):
    """The box once it runs and SSH has a port, or an exit when it can't. Only a new box is
    destroyed for being stopped: an earlier one may hold the job."""
    until = time.monotonic() + minutes * 60
    while time.monotonic() < until:
        box = next((found for found in boxes(slug) if found["id"] == made), None)
        if box and box.get("intended_status") == "stopped":
            if not new:
                raise SystemExit(f"{made} is stopped: docs/cloud/recovery.md says how to start it again")
            vastai("destroy", "instance", str(made), "-y")
            raise SystemExit(f"somebody else took that GPU first: {made} never started and is destroyed. Rent another")
        if box and box.get("actual_status") == "running" and box.get("ssh_host"):
            return box
        time.sleep(5)
    raise SystemExit(f"{made} isn't up after {minutes} minutes and is billing: run this again to go on waiting")


def write_config(folder, box):
    """The SSH settings for the box; without a port of its own, `box` is Vast's relay too."""
    direct = ((box.get("ports") or {}).get("22/tcp") or [{}])[0].get("HostPort")
    relay = box["ssh_host"], box["ssh_port"]
    host, port = ((box.get("public_ipaddr") or "").strip(), direct) if direct else relay
    config = folder / "config"
    (folder / "known_hosts").unlink(missing_ok=True)  # an earlier box may have had this address
    where = folder.resolve().as_posix()
    save_text(
        config, CONFIG.format(host=host, port=port, relay=relay[0], relay_port=relay[1], folder=where), newline="\n"
    )
    return config


def try_out(box):
    """What the box really has: (a line that says so, whether it is quick enough)."""
    for attempt in range(12):  # the key reaches a new box some seconds after it starts
        if box.run("true").returncode == 0:
            break
        time.sleep(5)
    began = time.monotonic()
    box.run("true", check=True)
    answer = time.monotonic() - began
    card, quota, host_cores, memory, limit, speed = box.run(LOOK, check=True).stdout.decode().split("\n")[:6]
    share, period = quota.split()
    cores = float(host_cores) if share in ("max", "-1") else float(share) / float(period)
    memory = min(float(memory), float(limit)) if limit.isdigit() else float(memory)
    speed = float(speed)
    said = (
        f"{card}; {cores:.1f} cores, {memory / 2**30:.0f} GB of memory; "
        f"Hugging Face at {speed / 1e6:.0f} MB/s; an SSH command in {answer:.1f} s"
    )
    return said, speed >= SLOW_DOWNLOAD and answer <= SLOW_SSH


def ahead():
    """How many of this checkout's commits GitHub doesn't have, as far as the last fetch knows."""
    count = ["git", "rev-list", "--count", "origin/main..HEAD"]
    return int(subprocess.run(count, cwd=core.ROOT, capture_output=True, text=True, check=True).stdout)


def start_setup(box, options):
    """Send the setup script with the saved terms, and leave it running there."""
    if box.run("pgrep -f '[c]loud_setup.sh'").returncode == 0:
        return print("setup is running on the box already; its output: /workspace/setup.log")
    if ahead():
        # setup only pulls what fast-forwards, so it keeps commits that are already there
        box.run(
            "apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git > /dev/null && "
            f"([ -d {remote.REPO}/.git ] || git clone -q {REPO_URL} {remote.REPO})",
            check=True,
        )
        sync.push_code(box)
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as tar:
        for path in (core.ROOT / "scripts" / "cloud_setup.sh", core.WORK / "cloud" / "model-terms.txt"):
            if path.is_file():
                tar.add(path, path.name)
    box.run("mkdir -p /workspace && tar -xf - -C /workspace", check=True, input=data.getvalue())
    command = shlex.join(["bash", "/workspace/cloud_setup.sh", *options])
    box.run(remote.detached(command, "/workspace/setup.log"), check=True)
    print("setup runs on the box; its output: /workspace/setup.log")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("slug")
    parser.add_argument("offer", type=int, help="an ID from cloud.py offers")
    parser.add_argument("--max-price", type=float, required=True, help="most the user agreed to pay per hour")
    parser.add_argument("--disk", type=int, default=150, help="GB of disk (default 150)")
    parser.add_argument("--setup", nargs=argparse.REMAINDER, metavar="OPTION", help="start cloud_setup.sh with these")
    args = parser.parse_args()
    folder = folder_of(args.slug)
    there = boxes(args.slug)
    new = len(there) != 1
    if new and (why := refusal(args.slug, find(args.offer, args.disk), args.max_price)):
        sys.exit(f"not rented: {why}")
    if not new and there[0]["dph_total"] > args.max_price:
        sys.exit(f"the job has a box that costs more than the ${args.max_price:.2f} agreed:\n{row(there[0])}")
    key = own_key(folder)
    made = create(args.slug, args.offer, args.disk) if new else there[0]["id"]
    done = "rented" if new else "the job has a box already, going on with"
    print(f"{done} {made} at {time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime())} UTC", flush=True)
    try:
        vastai("attach", "ssh", str(made), key)
    except SystemExit as error:
        if new:
            raise SystemExit(f"{made} is rented and billing, but: {error}") from error
        print(error)  # it may have the key already: the try-out below needs it
    rented = wait(args.slug, made, new)
    print(row(rented), flush=True)
    box = Box(write_config(folder, rented))
    try:
        said, quick = try_out(box)
        print(said, flush=True)
        if not quick:
            print(f"too slow to be worth its price: cloud.py box {args.slug} --destroy --unfinished, and rent another")
            sys.exit(3)
        if args.setup is not None:
            start_setup(box, args.setup)
    except (TransferError, OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"{made} is rented and billing, but: {error}")
    print(f"its SSH settings: -F {Path(box.config).as_posix()}")


if __name__ == "__main__":
    sys.exit(main())
