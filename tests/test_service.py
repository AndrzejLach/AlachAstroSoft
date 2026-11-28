"""Local JSON/HTTP service (`derot serve`) used by the native SwiftUI prototype."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import tifffile
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.measure.model import Measurement, save_sidecar
from derot.core.measure.synth import SynthOptions, render
from derot.service import api
from derot.service.server import make_server

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
pytestmark = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")


@pytest.fixture
def session(tmp_path: Path) -> Path:
    """Two Saturn stacks (one raw + _conv pair, one single) with a sidecar on the pair."""
    t = Time("2026-11-08T20:45:00", scale="utc")
    g = planet_geometry(Planet.SATURN, t)
    m = Measurement(
        Planet.SATURN, t, "test", 160.0, 120.0, 40.0, 4.0, True,
        g.apparent_flattening, g.pole_pa_deg, quality=0.9,
    )  # fmt: skip
    img = render(m, SynthOptions(width=320, height=240))
    for name in ("2026-11-08-2045_0-Saturn.tif", "2026-11-08-2045_0-Saturn_conv.tif",
                 "2026-11-08-2050_0-Saturn.tif"):  # fmt: skip
        tifffile.imwrite(tmp_path / name, img, photometric="rgb")
    save_sidecar(m, tmp_path / "2026-11-08-2045_0-Saturn_conv.tif")
    return tmp_path


def test_session_lists_pairs_and_status(session: Path) -> None:
    s = api.session(str(session))
    assert [f["name"] for f in s["frames"]] == [
        "2026-11-08-2045_0-Saturn_conv.tif",
        "2026-11-08-2050_0-Saturn.tif",
    ]
    first, second = s["frames"]
    assert first["paired"] and first["status"] == "auto" and first["quality"] == 0.9
    assert first["time"] == "2026-11-08T20:45:00"
    assert second["status"] == "unmeasured" and not second["paired"]


def test_frame_overlay_matches_measurement(session: Path) -> None:
    d = api.frame(str(session / "2026-11-08-2045_0-Saturn_conv.tif"))
    assert (d["width"], d["height"], d["dtype"]) == (320, 240, "uint16")
    m, o = d["measurement"], d["overlay"]
    assert m["center_x"] == 160.0 and m["mirrored"]
    xs = [p[0] for p in o["limb"]]
    assert min(xs) == pytest.approx(120.0, abs=0.5) and max(xs) == pytest.approx(200.0, abs=0.5)
    assert {r["name"] for r in o["rings"]} >= {"A outer", "B outer"}
    json.dumps(d)  # JSON-ready
    # the raw twin of a pair resolves to the same measurement
    raw = api.frame(str(session / "2026-11-08-2045_0-Saturn.tif"))
    assert raw["measurement"]["center_x"] == 160.0


def test_preview_png_and_errors(session: Path) -> None:
    png = api.preview_png(str(session / "2026-11-08-2050_0-Saturn.tif"), max_size=160)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    with pytest.raises(api.ApiError):
        api.frame(str(session / "nope.tif"))
    with pytest.raises(api.ApiError):
        api.session("relative/folder")


@pytest.fixture
def server() -> Iterator[Any]:
    srv = make_server(0, token="secret")
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _get(srv: Any, path: str, token: str | None = "secret", host: str | None = None) -> Any:
    port = srv.server_address[1]
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    if token:
        req.add_header("X-Derot-Token", token)
    if host:
        req.add_header("Host", host)
    return urllib.request.urlopen(req, timeout=10)


def test_http_token_host_and_routes(server: Any, session: Path) -> None:
    assert json.load(_get(server, "/api/health"))["ok"]
    for kw, code in (({"token": None}, 401), ({"token": "bad"}, 401), ({"host": "evil.com"}, 403)):
        with pytest.raises(urllib.error.HTTPError) as e:
            _get(server, "/api/health", **kw)  # type: ignore[arg-type]
        assert e.value.code == code
    q = urllib.parse.urlencode({"folder": str(session)})
    assert len(json.load(_get(server, f"/api/session?{q}"))["frames"]) == 2
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(server, "/api/session")
    assert e.value.code == 400
