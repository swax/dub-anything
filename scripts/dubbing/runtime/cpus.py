"""How many CPU cores this process may use.

A rented container sees every core of its host and is allowed a share of them. Work
sized to the cores it sees is throttled, and can start more threads than the box permits.
Standard library only: the OCR environment uses it too.
"""

import os
import sys
from pathlib import Path


def available():
    """The cores this process may use: the machine's, its affinity's or its container's, whichever is fewest."""
    cores = os.cpu_count() or 8
    if hasattr(os, "sched_getaffinity"):
        cores = min(cores, len(os.sched_getaffinity(0)))
    if sys.platform.startswith("linux"):
        limit = container_limit(Path("/sys/fs/cgroup"))
        if limit is not None:
            cores = min(cores, limit)
    return cores


def container_limit(root):
    """Read the CPU budget at a container's cgroup mount root, in whole CPUs."""
    try:
        quota, period = (root / "cpu.max").read_text().split()
    except (OSError, ValueError):
        for controller in ("cpu", "cpu,cpuacct"):
            try:
                quota = (root / controller / "cpu.cfs_quota_us").read_text()
                period = (root / controller / "cpu.cfs_period_us").read_text()
                break
            except OSError:
                continue
        else:
            return None
    try:
        quota, period = int(quota), int(period)
    except ValueError:
        return None  # Includes cgroup v2's "max" (unlimited).
    if quota > 0 and period > 0:
        return max(1, quota // period)
    return None  # Includes cgroup v1's -1 (unlimited).
