#!/usr/bin/env python3
"""Vast.ai offers that fit a dub, cheapest first, with where each host really is.

    python scripts/cloud_offers.py                 # the spec in docs/cloud.md
    python scripts/cloud_offers.py --max-price 0.40 --top 20

A listing's location is the host's word. One listed in the United States had
its address in mainland China and reached the internet through a proxy there:
uploads crawled, every SSH command took four seconds, and Hugging Face came at
a fifth of the advertised speed. So this looks up each offer's public address
(ipinfo.io, no account needed) and marks the offers whose address is in another
country than the listing, or in one where Hugging Face is blocked. Rent only
from the rest, and still time a download on the box before uploading to it
(docs/cloud.md, "Choose and rent").

Needs the `vastai` CLI (`uv tool install vastai`). Searching works without the
API key. Standard library only, so any Python 3.9 or later runs it.
"""

import argparse
import json
import os
import subprocess
import sys
import urllib.request

BLOCKED = {"CN", "HK"}  # Hugging Face is unreachable from these: the models won't download
QUERY = (
    "gpu_name in [{gpus}] num_gpus=1 verified=true rentable=true cuda_vers>=12.8 reliability>=0.98 "
    "cpu_cores_effective>=8 cpu_ram>=31 disk_space>={disk} inet_down>=300 inet_up>=200 "
    "geolocation notin [CN,HK]"
)


def listed_country(geolocation):
    """The country code a listing ends with: 'Alberta, CA' -> 'CA'; '' when it has none."""
    code = (geolocation or "").rsplit(",", 1)[-1].strip().upper()
    return code if len(code) == 2 and code.isalpha() else ""


def verdict(geolocation, ip_country):
    """Why not to rent an offer, from its listing and its address's country; '' when they agree."""
    listed, actual = listed_country(geolocation), (ip_country or "").strip().upper()
    if not actual:
        return "address not located"
    if actual in BLOCKED:
        return f"address is in {actual}: Hugging Face is blocked there"
    if listed and listed != actual:
        return f"listed in {listed}, address is in {actual}"
    return ""


def search(gpus, disk):
    query = QUERY.format(gpus=",".join(gpus), disk=disk)
    command = ["vastai", "search", "offers", query, "-o", "dph_total", "--storage", str(disk), "--raw"]
    # The CLI prints names the Windows console's code page lacks.
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    out = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=env, check=False)
    if out.returncode:
        sys.exit(f"vastai search failed: {out.stderr.strip() or out.stdout.strip()}")
    return json.loads(out.stdout)


def locate(ip):
    """ipinfo.io's record for an address, or {} when it can't be had."""
    try:
        with urllib.request.urlopen(f"https://ipinfo.io/{ip}/json", timeout=8) as reply:
            return json.load(reply)
    except (OSError, ValueError):
        return {}


def main():
    a = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    a.add_argument("--max-price", type=float, help="most to pay per hour, disk included")
    a.add_argument("--disk", type=int, default=150, help="GB of disk to price (default 150)")
    a.add_argument("--gpu", default="RTX_3090,RTX_4090", help="GPU names, comma-separated")
    a.add_argument("--top", type=int, default=12, help="how many of the cheapest to look up (default 12)")
    a.add_argument("--json", action="store_true", help="print the offers as JSON instead of a table")
    args = a.parse_args()

    offers = search(args.gpu.split(","), args.disk)
    if args.max_price is not None:
        offers = [o for o in offers if o["dph_total"] <= args.max_price]
    rows = []
    for o in offers[: args.top]:
        where = locate(o.get("public_ipaddr", ""))
        rows.append(
            {
                "id": o["id"],
                "gpu": o["gpu_name"],
                "listed": o.get("geolocation") or "?",
                "address": ", ".join(x for x in (where.get("city"), where.get("country")) if x) or "?",
                "network": where.get("org", "?"),
                "dph": round(o["dph_total"], 3),
                "down_per_tb": round(o.get("inet_down_cost", 0) * 1000, 2),
                "up_per_tb": round(o.get("inet_up_cost", 0) * 1000, 2),
                "vcpus": round(o.get("cpu_cores_effective", 0)),
                "ram_gb": round(o.get("cpu_ram", 0) / 1024),
                "mbps": f"{o.get('inet_down', 0):.0f}/{o.get('inet_up', 0):.0f}",
                "reliability": round(o.get("reliability2", 0), 3),
                "host": o.get("host_id"),
                "problem": verdict(o.get("geolocation"), where.get("country")),
            }
        )
    if args.json:
        print(json.dumps(rows, indent=1, ensure_ascii=False))
        return
    print(f"{len(offers)} offers fit; the {len(rows)} cheapest (price per hour with {args.disk} GB of disk):")
    for r in rows:
        print(
            f"{'!' if r['problem'] else ' '} {r['id']:>9} {r['gpu']:9} ${r['dph']:.3f}/h  "
            f"${r['down_per_tb']:.2f}/${r['up_per_tb']:.2f} per TB  {r['vcpus']:>2} vCPU {r['ram_gb']:>3} GB  "
            f"{r['mbps']:>9} Mbps  rel {r['reliability']:.3f}  {r['listed']} (host {r['host']})"
        )
        print(f"            address: {r['address']}, {r['network']}" + (f"   ! {r['problem']}" if r["problem"] else ""))
    if any(r["problem"] for r in rows):
        print("! = don't rent: the host isn't where its listing says, or can't reach Hugging Face.")


if __name__ == "__main__":
    main()
