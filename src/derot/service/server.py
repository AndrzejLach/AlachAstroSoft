"""Tiny threaded HTTP server for the service API (stdlib only, localhost only).

Security model: binds 127.0.0.1, rejects foreign Host headers (DNS rebinding), requires a
per-launch random token in ``X-Derot-Token`` (or ``?token=``) and JSON bodies with
``Content-Type: application/json`` (no form posts from other local pages).

Routes (all under ``/api``):

====== ============================ ==================================================
GET    /health
GET    /session?folder=             frames of a folder (one row per raw/_conv pair)
GET    /frame?path=                 size, measurement, sidecar, overlay
GET    /preview?path=&max=&moons=&edges=  8-bit PNG (moons=1 lifts moons, edges=1 RGB edges)
POST   /outline                     {base, edits} -> overlay of an unsaved edit
PUT    /measurement                 {path, base, edits} -> save both sidecars of the pair
POST   /autofit                     {path, hint?} -> fitted measurement (not saved)
POST   /jobs                        {kind, params} -> {id}
GET    /jobs/<id>                   state + last event
GET    /jobs/<id>/events?after=     Server-Sent Events (replays from ``after``)
DELETE /jobs/<id>                   cancel
====== ============================ ==================================================
"""

from __future__ import annotations

import json
import re
import secrets
import sys
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

from derot.service import api
from derot.service.jobs import JobManager

Reply = tuple[int, str, bytes]
MAX_BODY = 8 * 1024 * 1024


def _json(d: dict[str, Any], status: int = 200) -> Reply:
    return status, "application/json", json.dumps(d).encode()


def _body_dict(body: dict[str, Any], key: str) -> dict[str, Any]:
    v = body.get(key)
    if not isinstance(v, dict):
        raise api.ApiError(400, f"'{key}' must be an object")
    return v


def _flag(q: dict[str, str], key: str) -> bool:
    return q.get(key, "0").lower() in ("1", "true", "yes")


def extension_routes() -> list[Callable[[str, str, dict[str, str], dict[str, Any]], Any]]:
    """Per-tab route tables. Each returns ``None`` (not mine), a dict (JSON), PNG bytes or a
    full ``(status, content type, body)`` reply."""
    from derot.service import (
        adc_api,
        collimate_api,
        combine_api,
        derotate_api,
        ephem_api,
        equipment_api,
        extras_api,
        map_api,
        night_api,
        process_api,
        session_api,
        simulate_api,
        stack_api,
        uvir_api,
        video_api,
    )  # fmt: skip

    return [
        ephem_api.routes, night_api.routes, derotate_api.routes, process_api.routes,
        stack_api.routes, collimate_api.routes, equipment_api.routes, adc_api.routes,
        map_api.routes, combine_api.routes, uvir_api.routes, simulate_api.routes,
        session_api.routes, extras_api.routes, video_api.routes,
    ]  # fmt: skip


class TokenServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A client that goes away mid-request (the app quitting) is normal: stay quiet."""
        import sys

        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)

    token: str = ""
    jobs: JobManager


def make_server(
    port: int = 0, token: str | None = None, jobs: JobManager | None = None
) -> TokenServer:
    tok = token or secrets.token_urlsafe(24)
    manager = jobs or JobManager()

    def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Reply | None:
        if method == "GET" and path == "/api/health":
            return _json(api.health())
        if method == "GET" and path == "/api/session":
            return _json(api.session(q["folder"]))
        if method == "GET" and path == "/api/frame":
            return _json(api.frame(q["path"]))
        if method == "GET" and path == "/api/preview":
            png = api.preview_png(
                q["path"], int(q.get("max", 0)), _flag(q, "moons"), _flag(q, "edges")
            )
            return 200, "image/png", png
        if method == "POST" and path == "/api/outline":
            return _json(api.outline(_body_dict(body, "base"), body.get("edits")))
        if method == "PUT" and path == "/api/measurement":
            return _json(
                api.save_measurement(str(body["path"]), _body_dict(body, "base"), body.get("edits"))
            )
        if method == "POST" and path == "/api/autofit":
            return _json(api.autofit(str(body["path"]), body.get("hint")))
        if method == "POST" and path == "/api/jobs":
            job = manager.start(str(body["kind"]), body.get("params") or {})
            return _json(job.info(), 202)
        mt = re.fullmatch(r"/api/jobs/([0-9a-f]+)", path)
        if mt and method == "GET":
            return _json(manager.get(mt.group(1)).info())
        if mt and method == "DELETE":
            return _json(manager.cancel(mt.group(1)).info())
        for ext in extension_routes():
            out = ext(method, path, q, body)
            if out is None:
                continue
            if isinstance(out, dict):
                return _json(out)
            if isinstance(out, (bytes, bytearray)):
                return 200, "image/png", bytes(out)
            return cast(Reply, out)
        return None

    class Handler(BaseHTTPRequestHandler):
        server_version = "derot-service"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # stdout is the handshake
            sys.stderr.write("derot serve: " + fmt % args + "\n")

        def _send(self, status: int, ctype: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _authorised(self, q: dict[str, str]) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            if host not in ("127.0.0.1", "localhost"):
                self._send(*_json({"error": "bad host"}, 403))
                return False
            if self.headers.get("X-Derot-Token", q.pop("token", "")) != tok:
                self._send(*_json({"error": "bad token"}, 401))
                return False
            return True

        def _read_body(self) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            if n == 0:
                return {}
            if n > MAX_BODY:
                raise api.ApiError(413, "body too large")
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
            raw = self.rfile.read(n)
            if ctype != "application/json":
                raise api.ApiError(415, "JSON body required")
            try:
                d = json.loads(raw)
            except json.JSONDecodeError as e:
                raise api.ApiError(400, f"bad JSON: {e}") from e
            if not isinstance(d, dict):
                raise api.ApiError(400, "body must be a JSON object")
            return d

        def _handle(self, method: str) -> None:
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if not self._authorised(q):
                return
            try:
                body = self._read_body() if method in ("POST", "PUT") else {}
                mt = re.fullmatch(r"/api/jobs/([0-9a-f]+)/events", url.path)
                if mt and method == "GET":
                    return self._stream(manager.get(mt.group(1)).follow, int(q.get("after", 0)))
                reply = routes(method, url.path, q, body)
            except KeyError as e:
                return self._send(*_json({"error": f"missing parameter {e}"}, 400))
            except (TypeError, ValueError) as e:
                return self._send(*_json({"error": f"bad parameter: {e}"}, 400))
            except api.ApiError as e:
                return self._send(*_json({"error": str(e)}, e.status))
            if reply is None:
                return self._send(*_json({"error": f"no route {method} {url.path}"}, 404))
            self._send(*reply)

        def _stream(self, follow: Callable[..., Any], after: int) -> None:
            """Server-Sent Events until the job's terminal event (or the client leaves)."""
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                for ev in follow(after):
                    if ev is None:
                        self.wfile.write(b": keep-alive\n\n")
                    else:
                        self.wfile.write(
                            f"id: {ev['seq']}\nevent: {ev['kind']}\n"
                            f"data: {json.dumps(ev)}\n\n".encode()
                        )
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_PUT(self) -> None:
            self._handle("PUT")

        def do_DELETE(self) -> None:
            self._handle("DELETE")

    srv = TokenServer(("127.0.0.1", port), Handler)
    srv.token = tok
    srv.jobs = manager
    return srv


def serve(port: int = 0, token: str | None = None, parent_stdin: bool = False) -> None:
    """Serve forever. The first stdout line is a JSON handshake {"url": ..., "token": ...}
    that the launching app reads (port 0 = pick a free port). With ``parent_stdin`` the
    service stops when stdin reaches EOF, i.e. when the launching app exits or crashes."""
    srv = make_server(port, token)
    if parent_stdin:

        def watch() -> None:
            while sys.stdin.buffer.read(4096):
                pass
            srv.shutdown()

        threading.Thread(target=watch, daemon=True).start()
    p = srv.server_address[1]
    print(json.dumps({"url": f"http://127.0.0.1:{p}", "token": srv.token}), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
