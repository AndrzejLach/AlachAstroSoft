"""Simulation service (docs/design/simulation.md test 14): sources, simulate, save, the job."""

from __future__ import annotations

import json
import threading
import time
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
from derot.service.jobs import JobManager
from derot.service.server import make_server

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
pytestmark = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")

IMG = "2026-03-08-2017_0-Jupiter_conv.tif"
BARE = "2026-03-08-2020_0-Jupiter.tif"


@pytest.fixture
def night(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A measured synthetic Jupiter stack and an unmeasured one; a private cache."""
    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(tmp_path / "support"))
    folder = tmp_path / "night"
    folder.mkdir()
    t = Time("2026-03-08T20:17:00", scale="utc")
    g = planet_geometry(Planet.JUPITER, t)
    m = Measurement(
        Planet.JUPITER, t, "test", 150.0, 140.0, 100.0, 10.0, False,
        g.apparent_flattening, g.pole_pa_deg, quality=0.9, image_size=(300, 280),
    )  # fmt: skip
    img = render(m, SynthOptions(width=300, height=280, bands=6))
    tifffile.imwrite(folder / IMG, img, photometric="rgb")
    tifffile.imwrite(folder / BARE, img, photometric="rgb")
    save_sidecar(m, folder / IMG)
    return folder


@pytest.fixture
def server() -> Iterator[Any]:
    srv = make_server(0, token="t")
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _req(srv: Any, path: str, body: Any = None) -> Any:
    port = srv.server_address[1]
    data = json.dumps(body).encode() if body is not None else None
    method = "POST" if body is not None else "GET"
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method)
    req.add_header("X-Derot-Token", "t")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=120) as r:
        raw = r.read().decode()
    assert "NaN" not in raw and "Infinity" not in raw  # Swift's decoder rejects them
    return json.loads(raw)


def _code(srv: Any, path: str, body: Any = None) -> int:
    with pytest.raises(urllib.error.HTTPError) as e:
        _req(srv, path, body)
    return e.value.code


def _listing(folder: Path) -> set[str]:
    return {str(p.relative_to(folder)) for p in folder.rglob("*")}


def test_sources_reports_measurement_and_maps(server: Any, night: Path) -> None:
    q = urllib.parse.urlencode({"image": str(night / IMG)})
    out = _req(server, f"/api/simulate/sources?{q}")
    assert out["measured"] and out["planet"] == "jupiter" and out["size"] == [300, 280]
    assert out["maps"] == [] and out["auto"]["kind"] == "none" and not out["ring_map"]
    q = urllib.parse.urlencode({"image": str(night / BARE)})
    out = _req(server, f"/api/simulate/sources?{q}")
    assert not out["measured"] and "not measured" in out["error"]
    assert _code(server, "/api/simulate/sources?image=/nope.tif") == 400


def test_files_lists_the_folder(server: Any, night: Path) -> None:
    q = urllib.parse.urlencode({"folder": str(night)})
    out = _req(server, f"/api/simulate/files?{q}")
    got = {f["name"]: f["measured"] for f in out["files"]}
    assert got == {IMG: True, BARE: False}


def test_simulate_caches_and_writes_nothing_beside_the_image(server: Any, night: Path) -> None:
    before = _listing(night)
    body = {"image": str(night / IMG), "supersample": 1}
    t0 = time.perf_counter()
    first = _req(server, "/api/simulate", body)
    t_first = time.perf_counter() - t0
    assert not first["cached"] and first["width"] == 300 and first["height"] == 280
    assert first["match"] is not None and first["match"] > 0.6  # plain disc vs belts
    for k in ("image_png", "sim_png"):
        p = Path(first[k])
        assert p.read_bytes()[:4] == b"\x89PNG"
        assert p.is_relative_to(night.parent / "support" / "cache" / "simulate")
    assert first["outlines"]["limb"] and isinstance(first["facts"], dict)
    t0 = time.perf_counter()
    again = _req(server, "/api/simulate", body)
    assert again["cached"] and again["cache_key"] == first["cache_key"]
    assert time.perf_counter() - t0 < t_first
    # another option -> another key; nothing written in the session folder
    other = _req(server, "/api/simulate", {**body, "moons": False})
    assert other["cache_key"] != first["cache_key"] and not other["cached"]
    assert _listing(night) == before


def test_simulate_refuses_bad_requests(server: Any, night: Path) -> None:
    assert _code(server, "/api/simulate", {"image": str(night / BARE)}) == 409  # not measured
    assert _code(server, "/api/simulate", {"image": str(night / "x.tif")}) == 400
    assert _code(server, "/api/simulate", {"image": str(night / IMG), "rings": "maybe"}) == 400
    assert _code(server, "/api/simulate", {"image": str(night / IMG), "moons": "yes"}) == 400
    bad = {"image": str(night / IMG), "compare": ["side", "wiggle"]}
    assert _code(server, "/api/simulate/save", bad) == 400


def test_save_writes_the_cli_files(server: Any, night: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "saved"
    out = _req(
        server,
        "/api/simulate/save",
        {"image": str(night / IMG), "compare": ["side"], "out_dir": str(out_dir), "supersample": 1},
    )
    names = sorted(Path(f).name for f in out["files"])
    stem = IMG.removesuffix(".tif")
    assert names == sorted(
        [f"{stem}_sim.tif", f"{stem}_sim.png", f"{stem}_compare_side.png", f"{stem}.sim.json"]
    )
    assert all(Path(f).parent == out_dir for f in out["files"])


def test_simulate_job_does_a_folder(night: Path, tmp_path: Path) -> None:
    jobs = JobManager()
    job = jobs.start(
        "simulate",
        {
            "folder": str(night),
            "compare": "side",
            "out_dir": str(tmp_path / "bulk"),
            "options": {"supersample": 1},
        },
    )
    end = time.time() + 120
    while job.state == "running" and time.time() < end:
        time.sleep(0.05)
    assert job.state == "done", job.events[-1]
    res = job.events[-1]["result"]
    # the measured conv stack is done; the unmeasured single stack is skipped with the reason
    assert res["simulated"] == 1 and len(res["skipped"]) == 1
    assert "not measured" in res["skipped"][0]
    assert (tmp_path / "bulk" / f"{IMG.removesuffix('.tif')}_compare_side.png").exists()


def test_refmaps_routes_list_and_refuse(server: Any, night: Path) -> None:
    out = _req(server, "/api/refmaps?planet=jupiter")
    assert out["maps"] and all(m["planet"] == "jupiter" for m in out["maps"])
    assert all(m["available"] == (m["reason"] == "") for m in out["maps"])
    q = urllib.parse.urlencode({"image": str(night / IMG)})
    assert "refmaps" in _req(server, f"/api/simulate/sources?{q}")
    assert _code(server, "/api/refmaps/remove", {"id": "all"}) == 400
    # an unpinned catalogue entry is refused by the fetch job, with the reason
    unpinned = [m for m in out["maps"] if not m["available"]]
    if unpinned:
        job = JobManager().start("refmaps-fetch", {"id": unpinned[0]["id"]})
        end = time.time() + 30
        while job.state == "running" and time.time() < end:
            time.sleep(0.05)
        assert job.state == "error" and "not pinned" in job.events[-1]["text"]


def test_moment_renders_caches_and_takes_the_camera(server: Any, night: Path) -> None:
    """Ephemeris E2: the planet at a moment, no image; nothing written in the session."""
    before = _listing(night)
    body = {"planet": "jupiter", "time": "2026-03-08T20:17:00", "size": 200, "texture": "none"}
    first = _req(server, "/api/simulate/moment", body)
    assert not first["cached"] and Path(first["sim_png"]).exists()
    assert (first["width"], first["height"]) == (200, 200)
    assert first["orientation"] == "axis" and first["planet"] == "jupiter"
    assert {m["name"] for m in first["outlines"]["moons"]} >= {"Io", "Europa"}
    again = _req(server, "/api/simulate/moment", body)
    assert again["cached"] and again["cache_key"] == first["cache_key"]
    sky = _req(server, "/api/simulate/moment", {**body, "orientation": "sky"})
    assert sky["cache_key"] != first["cache_key"]
    # camera: the session's measured Jupiter (rotation 10 deg)
    cam_body = {**body, "orientation": "camera", "session": str(night)}
    cam = _req(server, "/api/simulate/moment", cam_body)
    assert cam["measurement"]["rotation_deg"] == 10.0
    assert _listing(night) == before
    sat = {**body, "planet": "saturn", "orientation": "camera", "session": str(night)}
    assert _code(server, "/api/simulate/moment", sat) == 409  # no measured Saturn
    assert _code(server, "/api/simulate/moment", {**body, "planet": "pluto"}) == 400
    assert _code(server, "/api/simulate/moment", {**body, "time": "soon"}) == 400
    assert _code(server, "/api/simulate/moment", {**body, "orientation": "up"}) == 400
    assert _code(server, "/api/simulate/moment", {**body, "time": "2050-01-01T00:00:00"}) == 400
