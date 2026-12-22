"""Whisper word alignment without CTranslate2's short-window native crash.

CTranslate2 before 4.8.1 divides by zero when an alignment window has fewer
than two mel frames. A trailing Whisper segment can reach this even in a long
recording. Keep the existing CUDA/cuDNN setup and discard only those timings.
See https://github.com/OpenNMT/CTranslate2/pull/2065.
"""

import logging
import os
import sys
from numbers import Integral
from pathlib import Path

from faster_whisper import WhisperModel as BaseWhisperModel

LOG = logging.getLogger(__name__)


def whisper_on_gpu():
    """Whether this CTranslate2 build sees a GPU for automatic device selection."""
    import ctranslate2

    return ctranslate2.get_cuda_device_count() > 0


def hold_gpu_for_whisper():
    """Wait for the GPU lock (gpulock.py) when Whisper will run on the GPU; on the
    CPU a re-listen needn't queue behind renders and preps."""
    from dubbing.runtime.gpulock import hold_gpu

    if whisper_on_gpu():
        hold_gpu()


def _cgroup_cpu_limit(root):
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


def whisper_cpu_threads():
    """Size the automatic CPU pool to the process and its container."""
    available = os.cpu_count() or 8
    if hasattr(os, "sched_getaffinity"):
        available = min(available, len(os.sched_getaffinity(0)))
    if sys.platform.startswith("linux"):
        quota = _cgroup_cpu_limit(Path("/sys/fs/cgroup"))
        if quota is not None:
            available = min(available, quota)
    # About one thread per physical core was faster on a full workstation.
    threads = min(available, max(4, available // 2))
    omp = os.environ.get("OMP_NUM_THREADS", "").split(",")[0].strip()
    limit = int(omp) if omp.isdecimal() else 0
    return min(threads, limit) if limit else threads


class WhisperModel(BaseWhisperModel):
    def __init__(self, *args, cpu_threads=0, **kwargs):
        device = args[1] if len(args) > 1 else kwargs.get("device", "auto")
        if not cpu_threads and (device == "cpu" or (device == "auto" and not whisper_on_gpu())):
            cpu_threads = whisper_cpu_threads()
        super().__init__(*args, cpu_threads=cpu_threads, **kwargs)

    def find_alignment(self, tokenizer, text_tokens, encoder_output, num_frames, median_filter_width=7):
        if not text_tokens:
            return []
        # faster-whisper uses a scalar for ordinary transcription and a list
        # for batched transcription. Preserve one result for each token list.
        frames = [num_frames] * len(text_tokens) if isinstance(num_frames, Integral) else list(num_frames)
        usable = [count >= 2 and bool(tokens) for count, tokens in zip(frames, text_tokens)]
        if len(frames) != len(text_tokens):
            raise ValueError("alignment frame counts must match the token batch")
        if not all(usable):
            LOG.warning("Skipping word alignment for %s empty or sub-two-frame window(s)", usable.count(False))
            if not any(usable):
                return [[] for _ in text_tokens]
            # Empty text produces no word timings in faster-whisper. Padding its
            # already padded encoder window to two frames also keeps older
            # CTranslate2 safe when other rows in the batch still need alignment.
            text_tokens = [tokens if valid else [] for tokens, valid in zip(text_tokens, usable)]
            num_frames = [max(2, count) for count in frames]
        return super().find_alignment(tokenizer, text_tokens, encoder_output, num_frames, median_filter_width)
