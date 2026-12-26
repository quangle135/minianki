"""The reader's API (PROTOCOL.md), plain HTTP on localhost: Tailscale Funnel in front adds HTTPS.
Standard library only; one sync runs at a time, in a thread."""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import ankiweb, engine, planner, settings

log = logging.getLogger("minianki_bridge")

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
PAGE = 50  # plan steps per page, at most


def _clean(text: str) -> str:
    """One line, for the reader's screen."""
    return re.sub(r"\s+", " ", str(text)).strip()[:300]


def start_job(d: str, snap: planner.Snapshot) -> str:
    with JOBS_LOCK:
        for jid, j in JOBS.items():
            if j["state"] == "running":
                return jid  # the reader asked again while its sync runs: the same job
        jid = uuid.uuid4().hex[:12]
        job = {"state": "running", "step": "Starting...", "started": time.time()}
        JOBS[jid] = job
        for old in [k for k, j in JOBS.items() if k != jid and time.time() - j["started"] > 3600]:
            JOBS.pop(old, None)

    def work() -> None:
        s = settings.load(d)
        try:
            res = engine.run(d, s, snap, lambda s2: settings.save(s2, d),
                             progress=lambda t: job.__setitem__("step", t))
            job.update(state="done", plan=res.plan["id"], count=res.plan["count"], summary=res.summary())
            log.info("sync done: %s", res.summary())
        except (engine.SyncStopped, ankiweb.AnkiWebError) as e:
            job.update(state="error", message=_clean(e))
            log.warning("sync stopped: %s", e)
        except Exception as e:  # noqa: BLE001 — said on the reader, the details in the log
            job.update(state="error", message=_clean(f"The bridge failed: {e}"))
            log.error("sync failed:\n%s", traceback.format_exc())

    threading.Thread(target=work, daemon=True).start()
    return jid


class Handler(BaseHTTPRequestHandler):
    server_version = "minianki-bridge"
    protocol_version = "HTTP/1.1"
    data_dir = "data"

    def log_message(self, fmt_, *args):  # noqa: N802 — the access log, without query strings
        log.info("%s %s", self.command, urlparse(self.path).path)

    # ------------------------------------------------------------ plumbing
    def _send(self, code: int, body: bytes | str = b"", ctype: str = "text/plain; charset=utf-8") -> None:
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _lines(self, pairs: list[tuple[str, object]]) -> None:
        self._send(200, "".join(f"{k}\t{v}\n" for k, v in pairs))

    def _authorized(self, s: settings.Settings) -> bool:
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer ") and settings.token_ok(s, auth[7:].strip()):
            return True
        time.sleep(1)  # a wrong token costs a second
        self._send(401, "error\tThe reader's bridge token is wrong.\n")
        return False

    def _body(self, s: settings.Settings) -> bytes | None:
        if self.headers.get("Content-Length") is None and self.headers.get("Transfer-Encoding") is None:
            return b""  # a reader with nothing to send (no /anki yet): some clients send no length then
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send(411, "error\tLength required.\n")
            return None
        if n < 0 or n > s.max_upload_mb * 1024 * 1024:
            self._send(413, "error\tThe reader's files are too large for the bridge.\n")
            return None
        data = b""
        while len(data) < n:
            chunk = self.rfile.read(min(1 << 16, n - len(data)))
            if not chunk:
                break
            data += chunk
        if len(data) != n:
            self._send(400, "error\tThe upload was cut short.\n")
            return None
        return data

    # ------------------------------------------------------------ routes
    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        parts = [p for p in url.path.split("/") if p]
        if parts == ["healthz"]:
            return self._send(200, "ok\n")
        d = self.data_dir
        s = settings.load(d)
        if not self._authorized(s):
            return None
        if parts == ["api", "ping"]:
            return self._lines([("ok", 1), ("ankiweb", 1 if ankiweb.load_raw(d).get("hkey") else 0),
                                ("decks", len(s.decks))])
        if len(parts) == 3 and parts[:2] == ["api", "job"]:
            job = JOBS.get(parts[2])
            if job is None:
                return self._send(404, "state\terror\nmessage\tThe bridge restarted: sync again.\n")
            if job["state"] == "running":
                return self._lines([("state", "running"), ("step", _clean(job["step"]))])
            if job["state"] == "error":
                return self._lines([("state", "error"), ("message", job["message"])])
            return self._lines([("state", "done"), ("plan", job["plan"]), ("count", job["count"]),
                                ("summary", _clean(job["summary"]))])
        if len(parts) == 4 and parts[:2] == ["api", "plan"] and parts[3] == "steps":
            plan = planner.load_plan(d, parts[2])
            if plan is None:
                return self._send(410, "error\tThis transfer was replaced: sync again.\n")
            q = parse_qs(url.query)
            start = int((q.get("from") or ["0"])[0])
            count = min(PAGE, int((q.get("count") or [str(PAGE)])[0]))
            return self._send(200, planner.step_lines(plan["steps"], start, count))
        if len(parts) == 5 and parts[:2] == ["api", "plan"] and parts[3] == "file":
            plan = planner.load_plan(d, parts[2])
            if plan is None:
                return self._send(410, "error\tThis transfer was replaced: sync again.\n")
            try:
                step = plan["steps"][int(parts[4])]
            except (ValueError, IndexError):
                return self._send(404, "error\tNo such step.\n")
            if step[0] == "K":  # a K step's names, one per line
                return self._send(200, "".join(n + "\n" for n in step[2]))
            if step[0] != "P" or not os.path.isfile(step[3]) or os.path.getsize(step[3]) != step[2]:
                return self._send(410, "error\tThis transfer's files changed: sync again.\n")
            with open(step[3], "rb") as f:
                return self._send(200, f.read(), "application/octet-stream")
        return self._send(404, "error\tNot found.\n")

    def do_POST(self):  # noqa: N802
        url = urlparse(self.path)
        parts = [p for p in url.path.split("/") if p]
        d = self.data_dir
        s = settings.load(d)
        if not self._authorized(s):
            return None
        body = self._body(s)
        if body is None:
            return None
        if parts == ["api", "sync"]:
            try:
                files, listing = planner.parse_upload(body)
            except planner.SnapshotError as e:
                return self._send(400, f"error\tThe reader's upload is damaged ({_clean(e)}).\n")
            h = self.headers
            try:
                done = int(h.get("X-Minianki-Done", "0") or 0)
            except ValueError:
                done = 0
            snap = planner.Snapshot(files=files, listing=listing, version=h.get("X-Minianki-Version") or None,
                                    clock=engine.reader_clock(h.get("X-Minianki-Time")),
                                    plan=h.get("X-Minianki-Plan", ""), done=done)
            return self._lines([("job", start_job(d, snap))])
        if len(parts) == 4 and parts[:2] == ["api", "plan"] and parts[3] == "done":
            try:
                n = int(body.decode().strip() or 0)
            except ValueError:
                return self._send(400, "error\tBad step count.\n")
            if not planner.report_done(d, parts[2], n):
                return self._send(410, "error\tThis transfer was replaced: sync again.\n")
            return self._lines([("ok", 1)])
        return self._send(404, "error\tNot found.\n")


def serve(d: str, host: str = "127.0.0.1", port: int = 8080) -> None:
    settings.folders(d)
    Handler.data_dir = d
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    log.info("miniAnki bridge on %s:%d, data in %s", host, port, d)
    httpd.serve_forever()
