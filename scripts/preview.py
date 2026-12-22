"""Prepare paired clips. Serve only these clips on loopback or, explicitly, through ngrok.

    preview.py make film.mkv review --scene 12 32 "At the station" --scene 74 90 "On the bus"
    preview.py serve review --minutes 60 --ngrok

Start and end are seconds in the input. Track numbers count audio streams from zero.
For an unfinished dub use the rendered part and --original-video with the matching split.
"""

import argparse
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta
import hmac
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import secrets
import shutil
from string import Template
import subprocess
import threading
import time
from urllib.parse import parse_qs

import review_clip

login = b"""<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1">
<title>Private screening</title>
<style>*{box-sizing:border-box}body{background:#101916;color:#f3f2e9;margin:0;display:grid;min-height:95svh;place-items:center;font:16px/1.5 system-ui,sans-serif}main{width:min(90%,360px);padding:18px}h1{font:normal 38px/1.12 Georgia,serif;margin:.3em 0 .7em}small{letter-spacing:.16em;color:#d2debb}label{display:block;color:#cad5ce}input,button{width:100%;margin-top:.6em;padding:13px 15px;border-radius:6px;font:inherit}input{color:#fff;background:#20312a;border:1px solid #627768;font-size:20px;letter-spacing:.2em}button{background:#e1e8be;color:#142820;cursor:pointer;border:none;font-weight:600}p{color:#ffcc9e}</style>
<main><small>PRIVATE SCREENING</small><h1>Dub preview</h1>
<form method="post" action="/open"><label for="pin">Enter your eight-digit access code</label>
<input id="pin" name="pin" type="password" inputmode="numeric" pattern="[0-9]{8}" maxlength="8" autocomplete="one-time-code" required>
<button type="submit">Watch preview</button></form>MESSAGE</main></html>"""


def make(video, folder, scenes, title="Dub preview", dub=0, original=None, original_video=None):
    if original is None:
        original = 0 if original_video else 1
    if (not original_video or original_video.resolve() == video.resolve()) and original == dub:
        raise ValueError("choose distinct tracks")
    if folder.exists():
        raise FileExistsError(f"choose a new preview directory: {folder}")
    folder.mkdir(parents=True)
    labels = []
    for i, (start, end, label) in enumerate(scenes):
        a, b = float(start), float(end)
        review_clip.review(video, a, b, folder / f"{i}-dub.mp4", dub)
        review_clip.review(original_video or video, a, b, folder / f"{i}-original.mp4", original)
        labels.append({"start": a, "end": b, "label": label})
    page = {"title": title, "scenes": labels}
    (folder / "preview.json").write_text(json.dumps(page, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "index.html").write_bytes(player(folder)[0])
    print(folder / "index.html")


def player(folder):
    manifest = json.loads((folder / "preview.json").read_text(encoding="utf-8"))
    files = {}
    buttons = []
    for i, scene in enumerate(manifest["scenes"]):
        for track in ("dub", "original"):
            name = f"{i}-{track}.mp4"
            path = folder / name
            if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                raise ValueError(f"invalid clip {name}")
            files["/" + name] = path
        start = int(scene["start"])
        stamp = f"{start // 3600:02}:{start // 60 % 60:02}:{start % 60:02}"
        buttons.append(
            f'<button aria-pressed="{str(i == 0).lower()}">{escape(scene["label"])}<span>{stamp}</span></button>'
        )
    if not buttons:
        raise ValueError("no scenes")
    # Only trusted player markup goes online, even if a local index has been edited.
    template = Template(Path(__file__).with_suffix(".html").read_text(encoding="utf-8"))
    return template.substitute(title=escape(manifest["title"]), scenes="".join(buttons)).encode(), files


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "Review", ""

    def log_message(self, *args):
        pass

    def begin(self, code, kind, size, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; media-src 'self'; img-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        for key, val in (extra or {}).items():
            self.send_header(key, val)
        self.end_headers()

    def page(self, code, body=b"", extra=None):
        self.begin(code, "text/html; charset=utf-8", len(body), extra)
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def do_POST(self):
        if self.path != "/open" or time.monotonic() >= self.server.end:
            return self.page(404)
        n = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,3}", n) or int(n) > 64:
            return self.page(400)
        raw = self.rfile.read(int(n)).decode("ascii", "ignore")
        val = parse_qs(raw).get("pin", [""])[0].encode()
        with self.server.lock:
            now = time.monotonic()
            while self.server.tries and self.server.tries[0] < now - 300:
                self.server.tries.popleft()
            if len(self.server.tries) >= 15:
                return self.page(429, login.replace(b"MESSAGE", b"<p>Try again in five minutes.</p>"))
            if not hmac.compare_digest(val, self.server.pin.encode()):
                self.server.tries.append(now)
                return self.page(403, login.replace(b"MESSAGE", b"<p>Check the eight digits and try again.</p>"))
        self.page(
            303,
            extra={
                "Location": "/",
                "Set-Cookie": self.server.cookie
                + "; Path=/; HttpOnly; SameSite=Lax;"
                + (" Secure;" if self.server.remote else "")
                + " Max-Age="
                + str(max(1, int(self.server.end - time.monotonic()))),
            },
        )

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if time.monotonic() >= self.server.end:
            return self.page(410)
        valid = any(
            hmac.compare_digest(x.strip().encode(), self.server.cookie.encode())
            for x in self.headers.get("Cookie", "").split(";")
        )
        if self.path == "/":
            return self.page(200, self.server.html if valid else login.replace(b"MESSAGE", b""))
        if not valid or self.path not in self.server.files:
            return self.page(404)
        kind, path = "video/mp4", self.server.files[self.path]
        if path.is_symlink() or not path.is_file():
            return self.page(404)
        size = path.stat().st_size
        lo, hi = 0, size - 1
        headers = {"Accept-Ranges": "bytes"}
        span = self.headers.get("Range")
        if span:
            m = re.fullmatch(r"bytes=(\d{0,12})-(\d{0,12})", span)
            if not m or not any(m.groups()):
                return self.page(416, extra={"Content-Range": f"bytes */{size}"})
            left, right = m.groups()
            if left:
                lo = int(left)
                if right:
                    hi = min(hi, int(right))
            else:
                lo = max(0, size - int(right))
            if lo > hi:
                return self.page(416, extra={"Content-Range": f"bytes */{size}"})
            headers["Content-Range"] = f"bytes {lo}-{hi}/{size}"
        count = hi - lo + 1
        self.begin(206 if span else 200, kind, count, headers)
        if self.command == "HEAD":
            return
        with path.open("rb") as stream:
            stream.seek(lo)
            while count and time.monotonic() < self.server.end:
                block = stream.read(min(count, 131072))
                if not block:
                    break
                try:
                    self.wfile.write(block)
                except (ConnectionError, TimeoutError):
                    # Mobile clients abandon outstanding requests when they seek or switch tracks.
                    break
                count -= len(block)


class Server(ThreadingHTTPServer):
    def __init__(self, folder, minutes, remote=False):
        if not math.isfinite(minutes) or not 0 < minutes <= 1440:
            raise ValueError("give a positive expiry of at most 1440 minutes")
        self.html, self.files = player(folder)
        self.pin = str(10000000 + secrets.randbelow(90000000))
        self.cookie = "screen=" + secrets.token_urlsafe(32)
        self.tries = deque()
        self.lock = threading.Lock()
        self.end = time.monotonic() + minutes * 60
        self.remote = remote
        super().__init__(("127.0.0.1", 0), Handler)

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(20)
        return sock, addr


@contextmanager
def address(server):
    local = f"http://127.0.0.1:{server.server_port}"
    if not server.remote:
        yield local, None
        return
    exe = shutil.which("ngrok")
    if not exe:
        raise ValueError("install and configure ngrok before using --ngrok")
    cmd = [exe, "http", local, "--inspect=false", "--log=stdout", "--log-format=json"]
    url = []
    errors = set()
    with subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as agent:

        def listen():
            for line in agent.stdout:
                errors.update(re.findall(r"ERR_NGROK_\d+", line))
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if (
                    isinstance(event, dict)
                    and "tunnel" in str(event.get("msg", ""))
                    and re.fullmatch(r"https://[a-zA-Z0-9.-]+", str(event.get("url", "")))
                ):
                    url.append(event["url"])

        try:
            threading.Thread(target=listen, daemon=True).start()
            until = min(server.end, time.monotonic() + 40)
            while not url and agent.poll() is None and time.monotonic() < until:
                time.sleep(0.2)
            if not url:
                raise ValueError("ngrok tunnel did not open " + ", ".join(sorted(errors)))
            yield url[0], agent
        finally:
            if agent.poll() is None:
                agent.terminate()
                try:
                    agent.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    agent.kill()


def serve(folder, minutes, ngrok):
    with Server(folder, minutes, ngrok) as server:
        expires = datetime.now() + timedelta(minutes=minutes)
        server.timeout = 0.5
        with address(server) as (url, agent):
            print(f"{url}   Code {server.pin}   Expires {expires.astimezone():%Y-%m-%d %H:%M %Z}", flush=True)
            while time.monotonic() < server.end:
                if agent and agent.poll() is not None:
                    raise ValueError("ngrok tunnel closed early")
                server.handle_request()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("make")
    build.add_argument("video", type=Path)
    build.add_argument("folder", type=Path, help="new directory for the review")
    build.add_argument(
        "--scene", dest="scenes", action="append", nargs=3, metavar=("START", "END", "LABEL"), required=True
    )
    build.add_argument("--dub", type=int, default=0)
    build.add_argument("--original", type=int)
    build.add_argument("--original-video", type=Path)
    build.add_argument("--title", default="Dub preview")
    watch = sub.add_parser("serve")
    watch.add_argument("folder", type=Path)
    watch.add_argument("--minutes", type=float, default=60)
    watch.add_argument("--ngrok", action="store_true", help="expose the gated preview through your ngrok account")
    args = vars(parser.parse_args())
    try:
        (make if args.pop("command") == "make" else serve)(**args)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
