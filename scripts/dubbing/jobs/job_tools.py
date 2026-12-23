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
OCR = UV + ["--python", "3.12", "--with", "rapidocr", "--with", OCR_RUNTIME, "python", "scripts/media.py"]
SUBS = OCR + ["subs"]
SIGNS = OCR + ["signs"]
ENV = {**backend.full_env(), "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
GPU_FULL = re.compile(r"out of memory|Generation failed", re.I)  # the backend's cache filled the card
BACKEND_RESTART = [PY, "scripts/backend.py", "restart"]


SECOND_RUN = {}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def pause_checkpoint():
    """An optional supervisor can request a pause between completed tool steps."""
    marker = os.environ.get("DUB_PAUSE_FILE")
    if marker and pathlib.Path(marker).is_file():
        log("Pause requested; finishing background checks before stopping at this checkpoint")
        for process, *_ in SECOND_RUN.values():
            process.wait()
        raise SystemExit(75)


def tool(job, label, cmd, logname):
    """Run a step, retaining earlier retry logs; return success, its output and what
    it reported (core.report_result, kept beside the log as <logname>.result.json).
    The runner decides from the report; the output is for messages and the log."""
    pause_checkpoint()
    logs = logs_dir(job["slug"])
    logs.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    log(f"{label} ...")
    path = logs / f"{logname}.log"
    if path.exists():
        path.replace(path.with_name(f"{path.stem}.previous-{time.time_ns()}.log"))
    reported = logs / f"{logname}.result.json"
    reported.unlink(missing_ok=True)  # an earlier attempt's report says nothing about this one
    with open(path, "w", encoding="utf-8") as f:  # written as it runs, to follow a long render
        env = {**ENV, RESULT_ENV: str(reported)}
        r = subprocess.run(cmd, cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT)
    out = path.read_text(encoding="utf-8", errors="replace")
    try:
        result = load_json(reported, {})
    except ValueError:
        result = {}
    log(f"{label} {'ok' if r.returncode == 0 else 'FAILED'} ({time.time() - t0:.0f} s)")
    return r.returncode == 0, out, result if isinstance(result, dict) else {}


def last_error(out):
    lines = [l for l in out.strip().splitlines() if l.strip()]
    errs = [l for l in lines if re.search(r"error|failed|exception|exit", l, re.I)]
    return (errs or lines or ["no output"])[-1].strip()[:300]
