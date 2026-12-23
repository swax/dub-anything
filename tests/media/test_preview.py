"""Watch a review safely through a loopback connection."""

import http.client
import io
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))
from dubbing.media import preview


class Screening(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "preview.json").write_text(
            json.dumps({"title": "<script>bad</script>", "scenes": [{"start": 74, "label": "The <bus>"}]})
        )
        for track in ("dub", "original"):
            (self.root / f"0-{track}.mp4").write_bytes(b"0123456789")
        (self.root / "index.html").write_text("untrusted")
        self.server = preview.Server(self.root, 1, True)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def call(self, path="/", cookie="", span=None, method="GET", pin=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            headers = {"Cookie": cookie}
            if span is not None:
                headers["Range"] = span
            conn.request(method, path, None if pin is None else "pin=" + pin, headers)
            resp = conn.getresponse()
            return resp.status, resp.read(), resp.headers
        finally:
            conn.close()

    def test_login_and_allowlist(self):
        self.assertIn(b"access code", self.call()[1])
        self.assertEqual(self.call("/0-dub.mp4")[0], 404)
        self.assertEqual(self.call("/open", method="POST", pin="00000000")[0], 403)
        status, _, headers = self.call("/open", method="POST", pin=self.server.pin)
        self.assertEqual(status, 303)
        self.assertIn("Secure", headers["Set-Cookie"])
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        cookie = headers["Set-Cookie"].split(";")[0]
        body = self.call(cookie=cookie)[1]
        self.assertNotIn(b"untrusted", body)
        self.assertIn(b"&lt;script&gt;", body)
        self.assertIn(b"00:01:14", body)
        for path in ("/preview.json", "/../notes", "/index.html", "/1-original.mp4"):
            self.assertEqual(self.call(path, cookie)[0], 404)
        self.server.end = time.monotonic() - 1
        self.assertEqual(self.call("/0-original.mp4", cookie)[0], 410)

    def test_seeking_in_both_tracks(self):
        for name in ("/0-dub.mp4", "/0-original.mp4"):
            self.assertEqual(self.call(name, self.server.cookie, method="HEAD")[1], b"")
            for span, expected in (("bytes=1-3", b"123"), ("bytes=-3", b"789"), ("bytes=5-", b"56789")):
                status, body, headers = self.call(name, self.server.cookie, span)
                self.assertEqual((status, body), (206, expected))
                self.assertEqual(int(headers["Content-Length"]), len(body))
            for span in ("bytes=99-", "bytes=-0", "bytes=-", "bytes=3-1"):
                self.assertEqual(self.call(name, self.server.cookie, span)[0], 416)

    def test_expiry_and_lockout(self):
        for minutes in (0, -1, 1441, float("nan")):
            with self.assertRaises(ValueError):
                preview.Server(self.root, minutes)
        self.server.tries.extend([time.monotonic()] * 15)
        self.assertEqual(self.call("/open", method="POST", pin="00000000")[0], 429)

    def test_no_tunnel_by_default(self):
        with preview.Server(self.root, 1) as srv, patch.object(preview.subprocess, "Popen") as popen:
            with preview.address(srv) as (url, process):
                self.assertTrue(url.startswith("http://127.0.0.1:"))
                self.assertIsNone(process)
            popen.assert_not_called()

    def test_remote_session_releases_only_its_agent_on_interrupt(self):
        with (
            patch.object(preview.shutil, "which", return_value="ngrok"),
            patch.object(preview.subprocess, "Popen") as start,
        ):
            agent = start.return_value.__enter__.return_value
            agent.poll.return_value = None
            agent.stdout = io.StringIO('{"msg":"started tunnel","url":"https://example.invalid"}\n')
            with self.assertRaises(KeyboardInterrupt):
                with preview.address(self.server) as (url, process):
                    self.assertIs(process, agent)
                    self.assertEqual(url, "https://example.invalid")
                    self.assertIn("--inspect=false", start.call_args.args[0])
                    self.assertNotIn(self.server.pin, str(start.call_args))
                    raise KeyboardInterrupt
            agent.terminate.assert_called_once()
            agent.wait.assert_called_once()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
    def test_two_track_roundtrip(self):
        movie = self.root / "movie.mkv"
        folder = self.root / "review"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=128x72:duration=2",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                        "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
                        "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:a", "pcm_s16le", str(movie)],
                       check=True)  # fmt: skip
        scenes = [(".2", "1.2", "Arrival")]
        preview.make(movie, folder, scenes)
        page, files = preview.player(folder)
        self.assertIn(b"Arrival", page)
        self.assertEqual(len(files), 2)
        self.assertNotEqual(files["/0-dub.mp4"].read_bytes(), files["/0-original.mp4"].read_bytes())
        with self.assertRaises(FileExistsError):
            preview.make(movie, folder, scenes)
        with self.assertRaises(ValueError):
            preview.make(movie, self.root / "duplicate", scenes, dub=1, original=1)
