"""Local web board: every Claude desktop session grouped by state, plus running jobs.

Serves http://127.0.0.1:17851 only. POST endpoints require an X-Runwatch header,
which a page on another site can't send without a CORS preflight we never answer.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from .scan import Job, Scanner, stop
from .sessions import dismiss, load_sessions, open_session, pin

PORT = 17851
URL = f"http://127.0.0.1:{PORT}/"
PAGE = Path(__file__).with_name("board.html")


class JobFeed:
    """Latest jobs, either pushed by the tray or scanned by our own thread."""

    def __init__(self) -> None:
        self.jobs: list[Job] = []
        self.lock = threading.Lock()

    def set(self, jobs: list[Job]) -> None:
        with self.lock:
            self.jobs = list(jobs)

    def get(self) -> list[Job]:
        with self.lock:
            return list(self.jobs)

    def run_scanner(self, min_age: float, every: float = 5) -> None:
        def loop():
            scanner = Scanner()
            while True:
                try:
                    self.set(scanner.scan(min_age))
                except Exception:
                    pass
                time.sleep(every)
        threading.Thread(target=loop, daemon=True).start()


def _job_json(j: Job) -> dict:
    return {"key": j.key, "label": j.label, "project": j.project, "kind": j.kind,
            "title": j.title, "command": j.command, "why": j.why,
            "started": j.started, "cpu": round(j.cpu, 1), "mem_mb": round(j.mem_mb)}


def make_handler(feed: JobFeed, on_change: Callable[[], None] | None = None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj).encode(), "application/json")

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self._json({
                    "now": time.time(),
                    "sessions": [s.to_json() for s in load_sessions()],
                    "jobs": [_job_json(j) for j in feed.get()],
                })
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self):
            if self.headers.get("X-Runwatch") != "1":
                return self._json({"error": "forbidden"}, 403)
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._json({"error": "bad json"}, 400)
            if self.path == "/api/open":
                ok = open_session(str(body.get("id", "")))
                return self._json({"ok": ok}, 200 if ok else 400)
            if self.path == "/api/dismiss":
                ok = dismiss(str(body.get("id", "")))
                return self._json({"ok": ok}, 200 if ok else 400)
            if self.path == "/api/pin":
                ok = pin(str(body.get("id", "")), bool(body.get("on", True)))
                return self._json({"ok": ok}, 200 if ok else 400)
            if self.path == "/api/stop":
                job = next((j for j in feed.get() if j.key == body.get("key")), None)
                if not job:
                    return self._json({"ok": False, "error": "job gone"}, 404)
                stop(job)
                if on_change:
                    on_change()
                return self._json({"ok": True})
            self._json({"error": "not found"}, 404)

    return Handler


class _ExclusiveServer(ThreadingHTTPServer):
    # HTTPServer turns on SO_REUSEADDR, which on Windows lets a second process
    # bind the same port. Take it exclusively so a second Runwatch gets an error.
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        # A browser tab closed mid-response isn't worth a traceback.
        if isinstance(sys.exc_info()[1], (ConnectionAbortedError, ConnectionResetError,
                                          BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def serve(feed: JobFeed, on_change: Callable[[], None] | None = None) -> ThreadingHTTPServer:
    """Start the board in a background thread and return the server."""
    server = _ExclusiveServer(("127.0.0.1", PORT), make_handler(feed, on_change))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
