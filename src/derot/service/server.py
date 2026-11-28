"""Tiny threaded HTTP server for the service API (stdlib only, localhost only).

Security model (prototype): binds 127.0.0.1, rejects foreign Host headers (DNS rebinding)
and requires a per-launch random token in ``X-Derot-Token`` (or ``?token=``), so other
local web pages cannot read the owner's files through it.
"""

from __future__ import annotations

import json
import secrets
import sys
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from derot.service import api

Route = Callable[[dict[str, str]], tuple[str, bytes]]


def _json(d: dict[str, Any]) -> tuple[str, bytes]:
    return "application/json", json.dumps(d).encode()


ROUTES: dict[str, Route] = {
    "/api/health": lambda q: _json(api.health()),
    "/api/session": lambda q: _json(api.session(q["folder"])),
    "/api/frame": lambda q: _json(api.frame(q["path"])),
    "/api/preview": lambda q: ("image/png", api.preview_png(q["path"], int(q.get("max", 0)))),
}


class TokenServer(ThreadingHTTPServer):
    token: str = ""


def make_server(port: int = 0, token: str | None = None) -> TokenServer:
    tok = token or secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        server_version = "derot-service"

        def log_message(self, fmt: str, *args: Any) -> None:  # quiet; stdout is the handshake
            sys.stderr.write("derot serve: " + fmt % args + "\n")

        def _send(self, status: int, ctype: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            host = (self.headers.get("Host") or "").split(":")[0]
            if host not in ("127.0.0.1", "localhost"):
                return self._send(403, "text/plain", b"bad host")
            if self.headers.get("X-Derot-Token", q.pop("token", "")) != tok:
                return self._send(401, "text/plain", b"bad token")
            route = ROUTES.get(url.path)
            if route is None:
                return self._send(404, *_json({"error": f"no route {url.path}"}))
            try:
                ctype, body = route(q)
            except KeyError as e:
                return self._send(400, *_json({"error": f"missing parameter {e}"}))
            except api.ApiError as e:
                return self._send(e.status, *_json({"error": str(e)}))
            self._send(200, ctype, body)

    srv = TokenServer(("127.0.0.1", port), Handler)
    srv.token = tok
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
