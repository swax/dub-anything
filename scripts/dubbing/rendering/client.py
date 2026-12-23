"""VoiceStudio API calls, event streams and terminal task outcomes."""

import json
import os
import time

import requests

API = os.environ.get("VOICESTUDIO_API", "http://127.0.0.1:3900")


class BackendTaskError(RuntimeError):
    """An explicit terminal backend event, unlike a lost HTTP/SSE connection."""

    def __init__(self, task_id, event):
        self.task_id, self.event = task_id, event
        super().__init__(f"task {task_id} {event['type']}: {json.dumps(event, ensure_ascii=False)}")


def flush_gpu():
    """Ask the backend to hand its cached GPU memory back (no model is unloaded).
    After many renders PyTorch's cache can hold almost all the VRAM; renders then
    crawl and long per-line references fail with "Generation failed", and tools
    run beside the backend (Whisper in qa.py fit, qa.py lines) have no room."""
    try:
        requests.post(f"{API}/system/flush-memory", timeout=120)
    except requests.RequestException:
        pass


def backend_get(path, timeout=30, tries=4, pause=5.0, **kwargs):
    """A status read from the backend, patient with a busy one.

    The backend answers these reads from the process that also renders and loads
    models, and every job on the machine shares it: under another tool's load a
    read can outlast its timeout though nothing is wrong. Reading again changes
    nothing, so a timeout or a dropped connection is tried again after a growing
    wait, and only the last failure is raised. Not for requests that start work."""
    for attempt in range(1, tries + 1):
        try:
            return requests.get(f"{API}{path}", timeout=timeout, **kwargs)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as error:
            if attempt == tries:
                raise
            wait = pause * attempt
            print(f"  backend slow to answer {path} ({type(error).__name__}); reading again in {wait:.0f} s")
            time.sleep(wait)


def sse(resp):
    """Yield (event, data) pairs from a server-sent-events response."""
    resp.encoding = "utf-8"
    event, data = None, []
    for line in resp.iter_lines(decode_unicode=True):
        if line is None:
            continue
        if line == "":
            if data:
                raw = "\n".join(data)
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    payload = raw
                yield event or "message", payload
            event, data = None, []
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())


def wait_task(task_id, terminal):
    """Follow /tasks/stream until a terminal event; raise on error/cancel."""
    t0 = time.time()
    with requests.get(f"{API}/tasks/stream/{task_id}", params={"after_seq": 0}, stream=True, timeout=(10, 3600)) as r:
        r.raise_for_status()
        for _, d in sse(r):
            kind = d.get("type") if isinstance(d, dict) else None
            if kind in terminal:
                print(f"  [{time.time() - t0:5.0f}s] {kind}")
                return d
            if kind in ("error", "cancelled"):
                raise BackendTaskError(task_id, d)
            if kind == "progress":
                print(f"  [{time.time() - t0:5.0f}s] {d.get('current')}/{d.get('total')} {d.get('text', '')[:60]}")
            elif kind in ("warning", "routing_notice"):
                print(f"  [{time.time() - t0:5.0f}s] {kind}: {json.dumps(d, ensure_ascii=False)[:300]}")
            elif kind and kind != "demucs_progress":
                print(f"  [{time.time() - t0:5.0f}s] {kind}")
    raise RuntimeError(f"task {task_id} stream closed without {terminal}")


def ensure_diarizer(prefer="pyannote"):
    """VoiceStudio can fall back to Sortformer after installs or restarts, which
    can't handle clips over 120 s; switch to pyannote when it is installed."""
    try:
        d = requests.get(f"{API}/engines/diarisation", timeout=30).json()
    except (requests.RequestException, ValueError):
        return
    opt = next((o for o in d.get("options", []) if o.get("id") == prefer), None)
    if d.get("active") != prefer and opt and opt.get("installed"):
        requests.post(f"{API}/engines/diarisation/select", json={"engine_id": prefer}, timeout=30)
        print(f"  diarisation engine: {d.get('active')} -> {prefer}")


def use_tts_engine(engine):
    """Select VoiceStudio's TTS engine (a global setting); returns the one it replaced."""
    prev = backend_get("/engines/tts").json().get("active")
    if engine and engine != prev:
        r = requests.post(f"{API}/engines/select", json={"family": "tts", "backend_id": engine}, timeout=120)
        if r.status_code >= 400:
            raise RuntimeError(f"select tts engine {engine}: {r.status_code} {r.text[:300]}")
        print(f"  tts engine: {prev} -> {engine}")
    return prev
