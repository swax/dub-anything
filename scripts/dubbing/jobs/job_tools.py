"""Tool environments, subprocess logs, results and the background transcription queue."""

import os
import pathlib
import re
import subprocess
import sys
import time

from dubbing.core import RESULT_ENV, ROOT, load_json, logs_dir
from dubbing.runtime import backend, gpu

PY = backend.vs_python()
UV = ["uv", "run", "--no-project"]
ROCM_TORCH = gpu.uv_torch_args()  # AMD: VoiceStudio's ROCm build of torch, in the tools' environments too
SEPARATE = gpu.separate_command()
SECOND = UV + [
    "--python",
    "3.12",
    "--with",
    "sherpa-onnx",
    "--with",
    "soundfile",
    "--with",
    "scipy",
    "--with",
    "pykakasi",
    "--with",
    "huggingface_hub",
    "python",
    "scripts/audio.py",
    "second",
]
# Keep OCR on the same CUDA major as separation. Newer wheels can pull CUDA 13
# and silently run on CPU while holding the GPU lock on CUDA 12 hosts.
OCR_RUNTIME = "onnxruntime" if sys.platform == "darwin" or ROCM_TORCH else "onnxruntime-gpu[cuda,cudnn]==1.23.2"
OCR = UV + ["--python", "3.12", "--with", "rapidocr", "--with"]
SUBS = OCR + [OCR_RUNTIME, "python", "scripts/media.py", "subs"]
SIGNS = OCR + ["onnxruntime", "python", "scripts/media.py", "signs"]  # on the CPU: renders keep the GPU
# The tools whose libraries aren't in VoiceStudio's Python. dubbing.cli starts them there when run by hand.
OWN = {"audio.separate": SEPARATE, "audio.second": SECOND, "subtitles.subs": SUBS, "subtitles.signs": SIGNS}
ENV = {**backend.full_env(), "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
GPU_FULL = re.compile(r"out of memory|Generation failed", re.I)  # the backend's cache filled the card
BACKEND_RESTART = [PY, "scripts/backend.py", "restart"]


SECOND_RUN = {}
SIGNS_RUN = {}  # job -> its scan for signs while that runs, then None


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def pause_requested():
    marker = os.environ.get("DUB_PAUSE_FILE")
    return bool(marker) and pathlib.Path(marker).is_file()


def pause_checkpoint():
    """An optional supervisor can request a pause between completed tool steps."""
    if pause_requested():
        log("Pause requested; finishing background checks before stopping at this checkpoint")
        for process, *_ in SECOND_RUN.values():
            process.wait()
        raise SystemExit(75)


class ToolRun:
    """A step running as its own process, with its log and its report (core.report_result,
    kept beside the log as <logname>.result.json). An earlier try's log is kept."""

    def __init__(self, job, label, cmd, logname):
        pause_checkpoint()
        logs = logs_dir(job["slug"])
        logs.mkdir(parents=True, exist_ok=True)
        self.label, self.t0 = label, time.time()
        log(f"{label} ...")
        self.path = logs / f"{logname}.log"
        if self.path.exists():
            self.path.replace(self.path.with_name(f"{self.path.stem}.previous-{time.time_ns()}.log"))
        self.reported = logs / f"{logname}.result.json"
        self.reported.unlink(missing_ok=True)  # an earlier attempt's report says nothing about this one
        with open(self.path, "w", encoding="utf-8") as f:  # written as it runs, to follow a long render
            env = {**ENV, RESULT_ENV: str(self.reported)}
            self.process = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT)

    def running(self):
        return self.process.poll() is None

    def finish(self):
        """Wait for it; return success, its output and what it reported."""
        try:
            code = self.process.wait()
        except BaseException:  # the runner is stopping: don't leave the step behind
            self.stop()
            raise
        out = self.path.read_text(encoding="utf-8", errors="replace")
        try:
            result = load_json(self.reported, {})
        except ValueError:
            result = {}
        log(f"{self.label} {'ok' if code == 0 else 'FAILED'} ({time.time() - self.t0:.0f} s)")
        return code == 0, out, result if isinstance(result, dict) else {}

    def stop(self):
        if self.running():
            self.process.kill()
            self.process.wait()


def tool(job, label, cmd, logname):
    """Run a step to its end; return success, its output and what it reported.
    The runner decides from the report; the output is for messages and the log."""
    return ToolRun(job, label, cmd, logname).finish()


def last_error(out):
    lines = [l for l in out.strip().splitlines() if l.strip()]
    errs = [l for l in lines if re.search(r"error|failed|exception|exit", l, re.I)]
    return (errs or lines or ["no output"])[-1].strip()[:300]
