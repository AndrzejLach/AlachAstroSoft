"""Local JSON/HTTP service (`derot serve`) used by the native SwiftUI front end."""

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
from derot.core.measure.model import Measurement, load_sidecar, save_sidecar, sidecar_path
from derot.core.measure.synth import SynthOptions, render
from derot.service import api
from derot.service.jobs import Job, JobManager
from derot.service.server import make_server

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
pytestmark = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")

RAW = "2026-11-08-2045_0-Saturn.tif"
CONV = "2026-11-08-2045_0-Saturn_conv.tif"
SINGLE = "2026-11-08-2050_0-Saturn.tif"


def _saturn(cx: float = 160.0) -> Measurement:
    t = Time("2026-11-08T20:45:00", scale="utc")
    g = planet_geometry(Planet.SATURN, t)
    return Measurement(
        Planet.SATURN, t, "test", cx, 120.0, 40.0, 4.0, True,
        g.apparent_flattening, g.pole_pa_deg, quality=0.9,
    )  # fmt: skip


@pytest.fixture
def session(tmp_path: Path) -> Path:
    """Two Saturn stacks (one raw + _conv pair, one single) with a sidecar on the pair."""
    m = _saturn()
    img = render(m, SynthOptions(width=320, height=240))
    for name in (RAW, CONV, SINGLE):
        tifffile.imwrite(tmp_path / name, img, photometric="rgb")
    save_sidecar(m, tmp_path / CONV)
    return tmp_path


@pytest.fixture
def jupiter(tmp_path: Path) -> Path:
    """Three synthetic Jupiter stacks, unmeasured (for auto-fit and the measure job)."""
    pl = Planet.JUPITER
    for k, minute in enumerate((40, 45, 50)):
        t = Time(f"2026-11-08T20:{minute}:00", scale="utc")
        g = planet_geometry(pl, t)
        truth = Measurement(
            pl, t, "x", 240.0 + k, 236.0, 120.0, 4.0, True, g.apparent_flattening, g.pole_pa_deg
        )
        tifffile.imwrite(
            tmp_path / f"2026-11-08-20{minute}_0-Jupiter.tif",
            render(truth, SynthOptions(width=480, height=480, bands=6)),
            photometric="rgb",
        )
    (tmp_path / "derot.toml").write_text("mirrored = true\n")
    return tmp_path


# --- pure API ---------------------------------------------------------------------------------


def test_session_lists_pairs_and_status(session: Path) -> None:
    s = api.session(str(session))
    assert [f["name"] for f in s["frames"]] == [CONV, SINGLE]
    first, second = s["frames"]
    assert first["paired"] and first["status"] == "auto" and first["quality"] == 0.9
    assert first["raw"].endswith(RAW) and first["time"] == "2026-11-08T20:45:00"
    assert second["status"] == "unmeasured" and not second["paired"]


def test_frame_overlay_matches_measurement(session: Path) -> None:
    d = api.frame(str(session / CONV))
    assert (d["width"], d["height"], d["dtype"]) == (320, 240, "uint16")
    m, o = d["measurement"], d["overlay"]
    assert m["center_x"] == 160.0 and m["mirrored"]
    xs = [p[0] for p in o["limb"]]
    assert min(xs) == pytest.approx(120.0, abs=0.5) and max(xs) == pytest.approx(200.0, abs=0.5)
    assert {r["name"] for r in o["rings"]} >= {"A outer", "B outer"}
    assert o["for"]["center_x"] == 160.0
    assert d["sidecar"]["target"] == "saturn"
    json.dumps(d)  # JSON-ready
    # the raw twin of a pair resolves to the same measurement
    assert api.frame(str(session / RAW))["measurement"]["center_x"] == 160.0


def test_outline_edits_move_geometry_and_mark_manual(session: Path) -> None:
    base = api.frame(str(session / CONV))["sidecar"]
    out = api.outline(base, {"center_x": 170.0, "eq_radius_px": 44.0})
    xs = [p[0] for p in out["overlay"]["limb"]]
    assert min(xs) == pytest.approx(126.0, abs=0.5) and max(xs) == pytest.approx(214.0, abs=0.5)
    assert out["measurement"]["method"] == "manual" and not out["measurement"]["needs_review"]
    # no real change keeps the method; edits never touch the files
    assert api.outline(base, {"center_x": 160.0})["measurement"]["method"] == "auto"
    assert load_sidecar(sidecar_path(session / CONV)).center_x == 160.0
    for bad in ({"quality": 1.0}, {"eq_radius_px": -1}, {"center_x": float("nan")}):
        with pytest.raises(api.ApiError):
            api.outline(base, bad)
    with pytest.raises(api.ApiError):
        api.outline({"target": "saturn"}, None)


def test_save_measurement_writes_both_twins(session: Path) -> None:
    base = api.frame(str(session / CONV))["sidecar"]
    out = api.save_measurement(str(session / RAW), base, {"center_x": 161.5, "mirrored": False})
    assert out["row"]["status"] == "manual" and out["row"]["name"] == CONV
    conv = load_sidecar(sidecar_path(session / CONV))
    raw = load_sidecar(sidecar_path(session / RAW))
    assert conv.center_x == raw.center_x == 161.5 and not conv.mirrored
    assert conv.pair == RAW and raw.measured_on == CONV
    # a single stack gets one sidecar
    api.save_measurement(str(session / SINGLE), base, None)
    assert sidecar_path(session / SINGLE).exists()


def test_autofit_one_frame_not_saved(jupiter: Path) -> None:
    f = jupiter / "2026-11-08-2045_0-Jupiter.tif"
    out = api.autofit(str(f), {"mirrored": True})
    m = out["measurement"]
    assert m["target"] == "jupiter" and m["mirrored"]
    assert m["center_x"] == pytest.approx(241.0, abs=0.5)
    assert m["center_y"] == pytest.approx(236.0, abs=0.5)
    assert out["overlay"]["limb"] and not sidecar_path(f).exists()


def test_preview_png_moons_and_errors(session: Path) -> None:
    png = api.preview_png(str(session / SINGLE), max_size=160)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    lifted = api.preview_png(str(session / CONV), moons=True)
    assert lifted[:8] == b"\x89PNG\r\n\x1a\n"
    with pytest.raises(api.ApiError):
        api.frame(str(session / "nope.tif"))
    with pytest.raises(api.ApiError):
        api.session("relative/folder")


# --- jobs -------------------------------------------------------------------------------------


def _wait(job: Job, timeout: float = 120.0) -> dict[str, Any]:
    end = time.time() + timeout
    while job.state == "running" and time.time() < end:
        time.sleep(0.05)
    return job.events[-1]


def test_job_events_replay_and_cancel() -> None:
    gate = threading.Event()

    def slow(job: Job) -> dict[str, Any]:
        for i in range(1, 4):
            job.progress(f"step {i}/3")
        gate.wait(10)
        job.check()
        return {"ok": True}

    def boom(job: Job) -> dict[str, Any]:
        raise RuntimeError("broken")

    jm = JobManager({"slow": slow, "boom": boom})
    a = jm.start("slow", {})
    gate.set()
    assert _wait(a)["kind"] == "done" and a.events[-1]["result"] == {"ok": True}
    assert [e["fraction"] for e in a.events[:3]] == pytest.approx([1 / 3, 2 / 3, 1.0])
    assert [e["seq"] for e in a.follow(after=2)] == [3, 4]  # replay from a sequence number

    gate.clear()
    b = jm.start("slow", {})
    jm.cancel(b.id)
    gate.set()
    assert _wait(b)["kind"] == "cancelled"
    assert _wait(jm.start("boom", {}))["text"] == "broken"
    with pytest.raises(api.ApiError):
        jm.start("nope", {})


def test_measure_job_writes_sidecars(jupiter: Path) -> None:
    job = JobManager().start("measure", {"folder": str(jupiter)})
    last = _wait(job)
    assert last["kind"] == "done", last
    assert last["result"]["measured"] == 3 and not last["result"]["failed"]
    fr = [e["fraction"] for e in job.events if "fraction" in e]
    assert fr and fr == sorted(fr) and fr[-1] == 1.0  # two passes mapped onto one bar
    assert len(list(jupiter.glob("measurements/*.derot.json"))) == 3


# --- HTTP -------------------------------------------------------------------------------------


@pytest.fixture
def server() -> Iterator[Any]:
    srv = make_server(0, token="secret")
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _req(
    srv: Any,
    path: str,
    method: str = "GET",
    body: Any = None,
    token: str | None = "secret",
    host: str | None = None,
    ctype: str = "application/json",
) -> Any:
    port = srv.server_address[1]
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", ctype)
    if token:
        req.add_header("X-Derot-Token", token)
    if host:
        req.add_header("Host", host)
    return urllib.request.urlopen(req, timeout=60)


def _code(fn: Any) -> int:
    with pytest.raises(urllib.error.HTTPError) as e:
        fn()
    return e.value.code


def test_http_token_host_and_routes(server: Any, session: Path) -> None:
    assert json.load(_req(server, "/api/health"))["ok"]
    assert _code(lambda: _req(server, "/api/health", token=None)) == 401
    assert _code(lambda: _req(server, "/api/health", token="bad")) == 401
    assert _code(lambda: _req(server, "/api/health", host="evil.com")) == 403
    q = urllib.parse.urlencode({"folder": str(session)})
    assert len(json.load(_req(server, f"/api/session?{q}"))["frames"]) == 2
    assert _code(lambda: _req(server, "/api/session")) == 400
    assert _code(lambda: _req(server, "/api/nope")) == 404
    q = urllib.parse.urlencode({"path": str(session / CONV), "moons": 1, "max": 100})
    assert _req(server, f"/api/preview?{q}").read()[:4] == b"\x89PNG"


def test_http_edit_save_and_body_checks(server: Any, session: Path) -> None:
    q = urllib.parse.urlencode({"path": str(session / CONV)})
    base = json.load(_req(server, f"/api/frame?{q}"))["sidecar"]
    out = json.load(
        _req(server, "/api/outline", "POST", {"base": base, "edits": {"center_x": 150}})
    )
    assert out["overlay"]["for"]["center_x"] == 150
    body = {"path": str(session / CONV), "base": base, "edits": {"rotation_deg": 6.0}}
    saved = json.load(_req(server, "/api/measurement", "PUT", body))
    assert saved["row"]["status"] == "manual"
    assert load_sidecar(sidecar_path(session / RAW)).rotation_deg == 6.0
    assert (
        _code(lambda: _req(server, "/api/outline", "POST", {"base": base}, ctype="text/plain"))
        == 415
    )
    assert _code(lambda: _req(server, "/api/outline", "POST", {"base": 3})) == 400
    assert (
        _code(lambda: _req(server, "/api/outline", "POST", {"base": base, "edits": {"x": 1}}))
        == 400
    )


def test_http_job_stream_and_cancel(server: Any) -> None:
    gate = threading.Event()

    def slow(job: Job) -> dict[str, Any]:
        job.progress("half 1/2")
        gate.wait(10)
        job.check()
        return {"n": 1}

    server.jobs.runners["slow"] = slow
    info = json.load(_req(server, "/api/jobs", "POST", {"kind": "slow", "params": {}}))
    assert info["state"] == "running"
    gate.set()
    stream = _req(server, f"/api/jobs/{info['id']}/events").read().decode()
    kinds = [ln.split(": ", 1)[1] for ln in stream.splitlines() if ln.startswith("event: ")]
    assert kinds == ["progress", "done"]
    assert json.load(_req(server, f"/api/jobs/{info['id']}"))["state"] == "done"

    gate.clear()
    info = json.load(_req(server, "/api/jobs", "POST", {"kind": "slow"}))
    assert json.load(_req(server, f"/api/jobs/{info['id']}", "DELETE"))["id"] == info["id"]
    gate.set()
    tail = _req(server, f"/api/jobs/{info['id']}/events?after=1").read().decode()
    assert "event: cancelled" in tail and "event: progress" not in tail
    assert _code(lambda: _req(server, "/api/jobs/abc123")) == 404
    assert _code(lambda: _req(server, "/api/jobs", "POST", {"kind": "nope"})) == 400


# --- ephemeris --------------------------------------------------------------------------------


def test_ephem_table_matches_core_and_csv(server: Any) -> None:
    from derot.core.ephem.table import ephemeris_rows, parse_step, time_range
    from derot.service import ephem_api

    d = json.load(_req(server, "/api/ephem/defaults"))
    assert "saturn" in d["planets"] and d["step"] == "10m"
    q = urllib.parse.urlencode(
        {"planet": "saturn", "start": "2026-11-08T20:00:00", "end": "2026-11-08T21:00:00",
         "step": "30m", "site": "geo", "moons": 1}
    )  # fmt: skip
    t = json.load(_req(server, f"/api/ephem?{q}"))
    g = t["geometry"]
    assert len(g["rows"]) == 3 and g["columns"][:2] == ["planet", "utc"]
    times = list(
        time_range(Time("2026-11-08T20:00:00"), Time("2026-11-08T21:00:00"), parse_step("30m"))
    )
    rows, mrows = ephemeris_rows(Planet.SATURN, times, None, with_moons=True)
    assert g["rows"][1] == [rows[1][c] for c in g["columns"]]
    assert len(t["moons"]["rows"]) == len(mrows) > 0
    csv_text = _req(server, f"/api/ephem?{q}&format=csv&table=moons").read().decode()
    assert (
        csv_text.splitlines()[0].startswith("utc,moon")
        and len(csv_text.splitlines()) == len(mrows) + 1
    )
    assert ephem_api.to_csv({"columns": ["a"], "rows": [[1]]}) == "a\n1\n"
    for bad in ({"step": "x"}, {"site": "1"}, {"planet": "pluto"}, {"start": "nope"}):
        qq = urllib.parse.urlencode({**dict(urllib.parse.parse_qsl(q)), **bad})
        assert _code(lambda qq=qq: _req(server, f"/api/ephem?{qq}")) == 400
    huge = urllib.parse.urlencode(
        {**dict(urllib.parse.parse_qsl(q)), "step": "1s", "end": "2026-11-08T23:00:00"}
    )
    assert _code(lambda: _req(server, f"/api/ephem?{huge}")) == 400  # over the 5000-row limit


def test_ephem_night_and_moment(
    server: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from datetime import date

    from derot.core.ephem.geometry import Site
    from derot.core.ephem.night import night_plan, plan_dict

    try:
        kernels.load_planetary()
    except kernels.KernelMissing:
        pytest.skip("JPL kernels not downloaded")
    monkeypatch.setenv("DEROT_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.delenv("DEROT_SITE", raising=False)
    q = "planet=jupiter&date=2027-01-18"
    assert json.load(_req(server, f"/api/ephem/night?{q}"))["needs_site"] is True  # no site yet
    n = json.load(_req(server, f"/api/ephem/night?{q}&site=50,10,0"))
    want = plan_dict(night_plan(Planet.JUPITER, date(2027, 1, 18), Site(50, 10, 0)))
    assert n["needs_site"] is False
    assert n["planet_transit"] == want["planet_transit"] and n["dark"] == want["dark"]
    assert n["sun_limit_deg"] == -12 and n["min_alt_deg"] == 20
    assert len(n["samples"]["time"]) == 289 and set(n["samples"]["cm"]) == {"I", "II", "III"}
    m = json.load(
        _req(server, "/api/ephem/moment?planet=jupiter&time=2027-01-18T22:00:00Z&site=50,10,0")
    )
    assert m["sky"]["night"] == "2027-01-18" and len(m["moons"]) == 4
    # observing limits: Settings change the plan
    o = json.load(_req(server, "/api/observing"))
    assert o["settings"]["sun_limit_venus_deg"] == 0 and o["settings"]["sun_limit_deg"] == -12
    _req(
        server,
        "/api/observing",
        "POST",
        {"settings": {"sun_limit_deg": -18, "min_altitude_deg": 30}},
    )
    n2 = json.load(_req(server, f"/api/ephem/night?{q}&site=50,10,0"))
    assert n2["sun_limit_deg"] == -18 and n2["min_alt_deg"] == 30
    assert n2["observable_minutes"] < n["observable_minutes"]
    v = json.load(_req(server, "/api/ephem/night?planet=venus&date=2027-01-18&site=50,10,0"))
    assert v["sun_limit_deg"] == 0
    for bad in (
        "/api/ephem/night?planet=pluto",
        "/api/ephem/night?planet=mars&date=x&site=50,10",
        "/api/ephem/night?planet=mars&site=1",
        "/api/ephem/night?planet=mars&step=2h&site=50,10",
        "/api/ephem/moment?planet=mars",
        "/api/ephem/night?planet=jupiter&site=50,10&date=2050-01-01",
    ):
        assert _code(lambda bad=bad: _req(server, bad)) == 400, bad
    assert (
        _code(lambda: _req(server, "/api/observing", "POST", {"settings": {"sun_limit_deg": 3}}))
        == 400
    )
    # E3: events of a few nights, the GRS setting changes the GRS transits
    q = "planet=jupiter&from=2026-03-08&nights=2&site=50,10,0"
    ev = json.load(_req(server, f"/api/ephem/events?{q}"))
    kinds = {e["kind"] for e in ev["events"]}
    assert {"transit", "shadow", "occultation", "eclipse", "grs"} <= kinds
    assert all(e["night"] in ("2026-03-08", "2026-03-09") for e in ev["events"])
    assert ev["grs"]["grs_lon_ii"] == 91 and ev["sun_limit_deg"] == -18  # saved above
    g1 = [e["start"]["time"] for e in ev["events"] if e["kind"] == "grs"]
    o = json.load(_req(server, "/api/observing", "POST", {"grs": {"grs_lon_ii": 120}}))
    assert o["grs"]["grs_lon_ii"] == 120 and o["settings"]["sun_limit_deg"] == -18
    ev2 = json.load(_req(server, f"/api/ephem/events?{q}&kinds=grs"))
    g2 = [e["start"]["time"] for e in ev2["events"]]
    assert {e["kind"] for e in ev2["events"]} == {"grs"} and g2 != g1
    geo = json.load(
        _req(server, "/api/ephem/events?planet=jupiter&from=2026-03-08&nights=1&site=geo")
    )
    assert geo["site"] is None and geo["events"][0]["observable"] == "unknown"
    for bad in ("kinds=moonrise", "nights=0", "from=x", "planet=pluto"):
        k = bad.split("=")[0]
        rest = "&".join(p for p in q.split("&") if not p.startswith(k + "="))
        assert _code(lambda b=f"{rest}&{bad}": _req(server, f"/api/ephem/events?{b}")) == 400, bad
    assert _code(lambda: _req(server, "/api/observing", "POST", {"grs": {"grs_epoch": "x"}})) == 400
    # E6: the season strip
    se = json.load(
        _req(server, "/api/ephem/season?planet=saturn&from=2026-09-01&days=30&site=50,10")
    )
    assert (
        se["needs_site"] is False and len(se["nights"]) == 30 and se["nights"][0]["ring_b_deg"] < 0
    )
    # E5: mutual events of the Galilean moons, with their peak and type
    mq = "planet=jupiter&from=2026-12-01&nights=3&kinds=mutual-occultation,mutual-eclipse"
    mu = json.load(_req(server, f"/api/ephem/events?{mq}"))["events"]
    assert mu and all(
        e["peak"] and e["note"] in ("total", "annular", "partial", "penumbral") for e in mu
    )
    # E4: Saturn's events (ring passages too) and the moon strip
    sat = json.load(
        _req(server, "/api/ephem/events?planet=saturn&from=2026-01-03&nights=2&site=50,10,0")
    )
    sk = {e["kind"] for e in sat["events"]}
    assert {"transit", "shadow", "ring-occultation"} <= sk and sat["grs"] is None
    st = json.load(_req(server, "/api/ephem/strip?planet=jupiter&date=2026-03-09&site=50,10,0"))
    assert st["night"] == "2026-03-09" and len(st["times"]) == 289
    io = next(m for m in st["moons"] if m["name"] == "Io")
    assert len(io["x"]) == 289 and 1.0 in io["hidden"] and max(map(abs, io["x"])) < 6.5
    ss = json.load(_req(server, "/api/ephem/strip?planet=saturn&date=2026-03-09&step=10m"))
    assert ss["ring_outer_radii"] > 2.2 and len(ss["times"]) == 145
    assert json.load(_req(server, "/api/ephem/strip?planet=mercury"))["moons"] == []
    for bad in ("planet=saturn&step=0m", "planet=saturn&date=x", "planet=pluto"):
        assert _code(lambda b=bad: _req(server, f"/api/ephem/strip?{b}")) == 400, bad


# --- night ------------------------------------------------------------------------------------


@pytest.fixture
def night(tmp_path: Path) -> Path:
    """A night folder with one session of five synthetic Jupiter stacks (+ a too-short one)."""
    pl = Planet.JUPITER
    sess = tmp_path / "night" / "jup"
    short = tmp_path / "night" / "short"
    sess.mkdir(parents=True)
    short.mkdir()
    for k, minute in enumerate((40, 42, 44, 46, 48)):
        t = Time(f"2026-11-08T20:{minute}:00", scale="utc")
        g = planet_geometry(pl, t)
        truth = Measurement(
            pl, t, "x", 240.0 + k, 236.0, 120.0, 4.0, True, g.apparent_flattening, g.pole_pa_deg
        )
        img = render(truth, SynthOptions(width=480, height=480, bands=6))
        tifffile.imwrite(sess / f"2026-11-08-20{minute}_0-Jupiter.tif", img, photometric="rgb")
        if k < 2:
            tifffile.imwrite(short / f"2026-11-08-21{minute}_0-Jupiter.tif", img, photometric="rgb")
    (sess / "derot.toml").write_text("mirrored = true\n")
    return tmp_path / "night"


def test_night_presets_plan_and_errors(server: Any, night: Path) -> None:
    p = json.load(_req(server, "/api/night/presets"))
    names = [x["name"] for x in p["presets"]]
    assert {"recommended", "series-20m", "measure-only"} <= set(names)
    plan = json.load(
        _req(server, "/api/night/plan", "POST", {"folders": [str(night)], "preset": "single-mid"})
    )
    assert len(plan["groups"]) == 1
    g = plan["groups"][0]
    assert g["planet"] == "Jupiter" and g["frames"] == "5" and g["folder"] == "night/jup"
    assert any("skipped" in n for n in plan["notes"])  # the 2-frame session
    assert plan["presets"][str(night)] == "single-mid"
    bad = {"folders": [str(night)], "preset": "single-mid", "outputs": ["x"]}
    assert json.load(_req(server, "/api/night/plan", "POST", bad))["notes"]  # reported, not 500
    assert _code(lambda: _req(server, "/api/night/plan", "POST", {"folders": ["rel"]})) == 404
    summary = night / "s.png"
    summary.write_bytes(api.preview_png(str(night / "jup" / "2026-11-08-2040_0-Jupiter.tif"), 64))
    q = urllib.parse.urlencode({"path": str(summary)})
    assert _req(server, f"/api/image?{q}").read()[:4] == b"\x89PNG"
    q = urllib.parse.urlencode({"path": str(night / "jup" / "derot.toml")})
    assert _code(lambda: _req(server, f"/api/image?{q}")) == 404


def test_night_job_dry_run_and_measure_only(night: Path) -> None:
    jm = JobManager()
    dry = jm.start("night", {"folders": [str(night)], "preset": "single-mid", "dry_run": True})
    last = _wait(dry)
    assert (
        last["kind"] == "done" and last["result"]["dry_run"] and len(last["result"]["groups"]) == 1
    )
    assert not list(night.rglob("*.derot.json"))  # dry run writes nothing
    job = jm.start("night", {"folders": [str(night)], "preset": "measure-only"})
    last = _wait(job, 300)
    assert last["kind"] == "done", last
    assert last["result"]["groups_done"] == 1 and last["result"]["nights"] == [str(night)]
    kinds = {e.get("event", {}).get("kind") for e in job.events if e["kind"] == "progress"}
    assert {"night", "group-done"} <= kinds
    assert job.events[-2]["fraction"] == 1.0
    assert len(list((night / "jup").glob("measurements/*.derot.json"))) == 5


# --- derotate ---------------------------------------------------------------------------------


@pytest.fixture
def measured(night: Path) -> Path:
    sess = night / "jup"
    assert _wait(JobManager().start("measure", {"folder": str(sess)}), 300)["kind"] == "done"
    return sess


def _log(support: Path) -> list[dict[str, Any]]:
    f = support / "decisions.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def test_derotate_session_select_analyse_apply_and_log(
    measured: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from derot.service import derotate_api as da

    support = tmp_path / "support"
    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(support))
    st = da.open_folder(str(measured))
    assert len(st["frames"]) == 5 and st["default_system"] == "II"
    assert [s["name"] for s in st["systems"]][:3] == ["I", "II", "III"]
    f0 = st["frames"][0]
    assert f0["time"] == "20:40:00" and f0["badge"] == "raw only" and 0 <= f0["score"] <= 100
    # a tick before any recommendation: saved, not logged
    st = da.select({"folder": str(measured), "tag": f0["tag"], "included": False})
    assert not st["frames"][0]["selected"] and "exclude" in (measured / "derot.toml").read_text()
    assert _log(support) == []
    st = da.select({"folder": str(measured), "auto": True})
    assert st["frames"][0]["selected"]
    st = da.select({"folder": str(measured), "min_sharpness": 0.0})
    assert st["min_sharpness"] == 0.0
    with pytest.raises(api.ApiError):
        da.select({"folder": str(measured), "tag": "9999_9", "included": True})
    with pytest.raises(api.ApiError):
        da.apply_recommended(str(measured), True)  # no analysis yet
    assert da.label(str(measured), 0.5)["label"].startswith("2026-11-08  20:44:00")

    job = JobManager().start("analyse", {"folder": str(measured)})
    last = _wait(job, 300)
    assert last["kind"] == "done", last
    a = last["result"]
    assert len(a["points"]) == 5 and a["card"]["total"] == 5
    assert 0 <= a["card"]["reference_fraction"] <= 1
    st = da.apply_recommended(str(measured), save=False)  # Edit: not saved
    assert st["window_min"] == 2 * a["card"]["window_half_min"] and st["rec_applied"]
    st = da.apply_recommended(str(measured), save=True)
    # now ticks, slider and window edits are logged like the Qt tab
    da.select(
        {"folder": str(measured), "tag": f0["tag"], "included": False,
         "ref_fraction": 0.5, "window_min": 6.0}
    )  # fmt: skip
    assert da.log_change({"folder": str(measured), "kind": "reference", "ref_fraction": 0.25,
                          "window_min": 6.0})["logged"]  # fmt: skip
    da.log_change(
        {"folder": str(measured), "kind": "window", "ref_fraction": 0.25, "window_min": 8}
    )
    log = _log(support)
    assert [r["kind"] for r in log] == ["toggle", "reference", "window"]
    assert log[0]["detail"] == {"tag": f0["tag"], "included": False}
    assert log[1]["final"]["reference_utc"].startswith("2026-11-08T20:42:00")
    assert log[2]["final"]["window_min"] == 8 and "recommendation" in log[2]
    with pytest.raises(api.ApiError):
        da.log_change({"folder": str(measured), "kind": "final"})


def test_derotate_jobs_preview_save_series_rate(
    measured: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, server: Any
) -> None:
    from derot.service import derotate_api as da

    support = tmp_path / "support"
    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(support))
    body = {"folder": str(measured)}
    json.load(_req(server, "/api/derotate/open", "POST", body))
    jm = server.jobs
    prm = {"folder": str(measured), "ref_fraction": 0.5, "window_min": 6, "system": "II",
           "view": "corrected", "outputs": "both"}  # fmt: skip
    last = _wait(jm.start("derotate", {**prm, "mode": "preview"}), 300)
    assert last["kind"] == "done", last
    r = last["result"]
    assert r["kinds"] == ["raw"] and r["show_first"] == "raw" and "frames" in r["status"]
    assert not (measured / "derotated").exists()  # preview writes nothing
    q = urllib.parse.urlencode({"folder": str(measured), "kind": "raw", "moons": 1})
    assert _req(server, f"/api/derotate/result?{q}").read()[:4] == b"\x89PNG"
    last = _wait(jm.start("derotate", {**prm, "mode": "save"}), 300)
    assert last["kind"] == "done", last
    saved = [Path(p) for p in last["result"]["paths"]]
    assert saved and all(p.exists() for p in saved)
    assert _log(support) == []  # no recommendation: "final" is not logged (as in Qt)
    out = json.load(_req(server, "/api/derotate/rate", "POST", {**body, "rating": 4}))
    assert "4/5" in out["status"]
    rating = _log(support)[-1]
    assert rating["kind"] == "rating" and rating["rating"] == 4
    assert rating["detail"]["images"] == [p.name for p in saved]
    last = _wait(
        jm.start("derotate", {**prm, "mode": "series", "window_min": 4, "every_min": 2}), 300
    )
    assert last["kind"] == "done" and len(last["result"]["paths"]) >= 2, last
    assert _code(lambda: _req(server, "/api/derotate/rate", "POST", {**body, "rating": 9})) == 400
    assert _wait(jm.start("derotate", {**prm, "system": "X"}))["kind"] == "error"
    assert _wait(jm.start("derotate", {**prm, "outputs": "x"}))["kind"] == "error"
    q = urllib.parse.urlencode({"folder": "/nope"})
    assert _code(lambda: _req(server, f"/api/derotate/state?{q}")) == 409
    da.SESSIONS.clear()


# --- process ----------------------------------------------------------------------------------


def test_process_meta_auto_render_save(session: Path, server: Any, tmp_path: Path) -> None:
    import cv2
    import numpy as np

    from derot.core.postprocess.controls import CONTROLS
    from derot.core.postprocess.finish import FINISH_STEPS
    from derot.core.postprocess.recipe import Recipe, apply
    from derot.service import process_api as pa

    m = json.load(_req(server, "/api/process/meta"))
    assert [s["key"] for s in m["steps"]] == list(CONTROLS) and "moons" in [
        s["key"] for s in m["steps"]
    ]
    align = next(st for st in m["steps"] if st["key"] == "align")
    assert align["controls"][0]["parts"] == 2 and "auto" in m["builtins"]
    assert all(st["hint"] for st in m["steps"])  # hints for every step and control
    assert all(c["hint"] for st in m["steps"] for c in st["controls"])
    assert {"planet", "none", "file"} <= {p["value"] for p in m["palettes"]}
    f = session / CONV
    info = json.load(_req(server, "/api/process/open", "POST", {"path": str(f)}))
    assert info["measured"] and info["planet"] == "saturn" and info["width"] == 320
    files = json.load(
        _req(server, f"/api/process/files?{urllib.parse.urlencode({'folder': str(session)})}")
    )
    assert len(files["files"]) == 3
    gentle = json.load(_req(server, "/api/process/builtin?name=gentle"))["recipe"]
    assert gentle["deconv"]["enabled"] is False
    assert _code(lambda: _req(server, "/api/process/builtin?name=nope")) == 400
    out = json.load(_req(server, "/api/process/auto", "POST", {"path": str(f), "recipe": gentle}))
    assert out["status"].startswith("Auto: S/N") and out["recipe"]["deconv"]["enabled"] is False
    r = out["recipe"]
    # Auto all switches every step to auto, but never the finish (taste)
    assert all(r[s]["auto"] is (s not in FINISH_STEPS) for s in CONTROLS)
    assert not any(r[s]["enabled"] for s in FINISH_STEPS)
    # keep_manual: a manual step keeps its numbers
    r2 = json.loads(json.dumps(r))
    r2["levels"]["auto"], r2["levels"]["gamma"] = False, 1.7
    body = {"path": str(f), "recipe": r2, "keep_manual": True}
    kept = json.load(_req(server, "/api/process/auto", "POST", body))["recipe"]
    assert kept["levels"]["gamma"] == 1.7 and not kept["levels"]["auto"]
    # full-size render == the core applied to the same (manual) numbers
    png = _req(server, "/api/process/render", "POST", {"path": str(f), "recipe": r}).read()
    got = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)[..., ::-1]
    s = pa.SESSIONS[str(f)]
    want = (
        np.clip(apply(Recipe.from_dict(r).manual(), s.img, s.meas, s.planet), 0, 1) * 255
    ).astype(np.uint8)
    assert got.shape == want.shape and np.abs(got.astype(int) - want).max() <= 1
    small = _req(
        server, "/api/process/render", "POST", {"path": str(f), "recipe": r, "scale": 0.5}
    ).read()
    assert cv2.imdecode(np.frombuffer(small, np.uint8), cv2.IMREAD_COLOR).shape[:2] == (120, 160)
    q = urllib.parse.urlencode({"path": str(f)})
    assert _req(server, f"/api/process/original?{q}").read()[:4] == b"\x89PNG"
    hist = json.load(_req(server, f"/api/process/histogram?{q}&bins=64"))
    assert len(hist["r"]) == 64 and sum(hist["l"]) == 120 * 160  # the last render (half size)
    saved = json.load(_req(server, "/api/process/save", "POST", {"path": str(f), "recipe": r}))
    target = Path(saved["target"])
    assert target.exists() and target.with_suffix(".png").exists()
    assert target.with_name(target.name + ".process.json").exists()
    for ext, head in ((".jpg", b"\xff\xd8"), (".png", b"\x89PNG"), (".tif", b"II")):
        t = tmp_path / f"mine{ext}"
        body = {"path": str(f), "recipe": r, "target": str(t)}
        assert json.load(_req(server, "/api/process/export", "POST", body))["target"] == str(t)
        assert t.read_bytes().startswith(head)
    before = f.read_bytes()
    for bad in (str(f), str(tmp_path / "x.gif"), str(tmp_path / "none" / "x.png"), "x.png"):
        body = {"path": str(f), "recipe": r, "target": bad}
        assert _code(lambda b=body: _req(server, "/api/process/export", "POST", b)) == 400
    assert f.read_bytes() == before  # the original is never written over
    again = json.load(_req(server, "/api/process/save", "POST", {"path": str(f), "recipe": r}))
    assert Path(again["target"]).name.endswith("_proc_v2.tif") and target.exists()  # no overwrite
    rf = tmp_path / "mine.json"
    json.load(_req(server, "/api/process/recipe/save", "POST", {"file": str(rf), "recipe": kept}))
    loaded = json.load(_req(server, "/api/process/recipe/load", "POST", {"file": str(rf)}))[
        "recipe"
    ]
    assert loaded["name"] == "mine" and loaded["levels"]["gamma"] == 1.7
    assert (
        _code(
            lambda: _req(
                server, "/api/process/render", "POST", {"path": str(session / RAW), "recipe": r}
            )
        )
        == 409
    )
    assert (
        _code(
            lambda: _req(
                server, "/api/process/render", "POST", {"path": str(f), "recipe": r, "scale": 2}
            )
        )
        == 400
    )
    assert (
        _code(lambda: _req(server, "/api/process/recipe/load", "POST", {"file": "/nope.json"}))
        == 404
    )


def test_save_formats_and_folder(session: Path, server: Any, tmp_path: Path) -> None:
    import cv2

    from derot.core.postprocess.recipe import Recipe

    f, r = session / CONV, Recipe.neutral()
    r.frame.enabled, r.frame.crop = True, "1:1"  # framed: beside the image it gets a measurement
    dest = tmp_path / "pictures"
    dest.mkdir()

    def save(**kw: Any) -> Any:
        body = {"path": str(f), "recipe": r.to_dict(), **kw}
        return json.load(_req(server, "/api/process/save", "POST", body))

    _req(server, "/api/process/open", "POST", {"path": str(f)})
    a = save(formats="jpg", save_to=str(dest))
    assert Path(a["target"]) == dest / f"{f.stem}_proc.jpg" and not a["beside"]
    assert [p.name for p in dest.iterdir()] == [f"{f.stem}_proc.jpg"]  # the picture alone
    assert cv2.imread(a["target"]).ndim == 3
    b = save(formats="png", save_to=str(dest))  # never over an earlier one, whatever its format
    assert Path(b["target"]).name == f"{f.stem}_proc_v2.png"
    c = save(formats="png")
    assert c["beside"] and Path(c["target"]).suffix == ".png"
    assert not Path(c["target"]).with_suffix(".tif").exists()
    d = save(save_to=str(session))  # the image's own folder is "beside"; TIFF + PNG by default
    assert d["beside"] and Path(d["target"]).suffix == ".tif" and "+ PNG" in d["status"]
    for bad in ({"formats": "bmp"}, {"save_to": str(tmp_path / "gone")}, {"save_to": "x"}):
        assert _code(lambda kw=bad: save(**kw)) == 400
    params = {"folder": str(session), "recipe": r.to_dict(), "formats": "jpg"}
    before = {p.name for p in session.iterdir()}
    last = _wait(server.jobs.start("process-folder", params | {"save_to": str(dest)}), 300)
    assert last["kind"] == "done", last
    done = last["result"]["done"]
    assert done and all(Path(p).parent == dest and p.endswith(".jpg") for p in done)
    assert {p.name for p in session.iterdir()} == before


def test_finish_live_render_frame_and_presets(session: Path, server: Any) -> None:
    import cv2
    import numpy as np

    from derot.core.measure.model import load_sidecar, sidecar_path
    from derot.core.postprocess.recipe import Recipe, apply
    from derot.service import process_api as pa

    f = session / CONV

    def post(path: str, **body: Any) -> Any:
        return _req(server, f"/api/process/{path}", "POST", {"path": str(f), **body})

    def picture(**body: Any) -> Any:
        buf = np.frombuffer(post("render", **body).read(), np.uint8)
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)[..., ::-1]

    post("open")
    meta = json.load(_req(server, "/api/process/meta"))
    assert "Finish" in meta["groups"] and meta["finish_steps"][0] == "finish_tone"
    assert [s["auto"] for s in meta["steps"]].count(False) == len(meta["finish_steps"])
    r = Recipe.neutral()
    plain = picture(recipe=r.to_dict())
    base = pa.SESSIONS[str(f)].base
    r.finish_tone.enabled, r.finish_tone.shadows = True, 1.0
    r.frame.enabled, r.frame.crop, r.frame.scale = True, "4:3", 1.5
    d = r.to_dict()
    lit = picture(recipe=d)
    assert pa.SESSIONS[str(f)].base is base  # only the finish ran again
    s = pa.SESSIONS[str(f)]
    want = (np.clip(apply(r, s.img, s.meas, s.planet), 0, 1) * 255).astype(np.uint8)
    assert np.abs(lit.astype(int) - want).max() <= 1 and lit.mean() > plain.mean()
    assert np.array_equal(picture(recipe=d, finish=False), plain)  # before / after
    info = json.load(post("frame", recipe=d))
    framed = picture(recipe=d, framed=True)
    assert info["oriented"] and len(info["outline"]) == 4
    assert framed.shape[:2] == (info["height"], info["width"])
    assert info["width"] / info["height"] == pytest.approx(4 / 3, abs=0.02)
    assert not json.load(post("frame", recipe=Recipe().to_dict()))["enabled"]
    hist = "/api/process/histogram?" + urllib.parse.urlencode({"path": str(f), "which": "before"})
    assert json.load(_req(server, hist))["l"]
    # saved: framed, with the planet's place in the new picture; a plain save has none of its own
    target = Path(json.load(post("save", recipe=d))["target"])
    m = load_sidecar(sidecar_path(target))
    assert m.image_size == (info["width"], info["height"])
    assert m.center_x == pytest.approx((info["width"] - 1) / 2, abs=0.01)
    plain_target = Path(json.load(post("save", recipe=Recipe.neutral().to_dict()))["target"])
    assert not sidecar_path(plain_target).exists()
    # presets: only the finish steps travel
    assert json.load(post("finish/save", name="Soft light", recipe=d))["presets"] == ["Soft light"]
    other = Recipe.neutral()
    other.levels.gamma = 1.3
    got = json.load(post("finish/load", name="Soft light", recipe=other.to_dict()))["recipe"]
    assert got["finish_tone"]["shadows"] == 1.0 and got["levels"]["gamma"] == 1.3
    assert _code(lambda: post("finish/load", name="nope", recipe=d)) == 400
    assert _code(lambda: post("finish/save", name="../x", recipe=d)) == 400
    assert json.load(post("finish/remove", name="Soft light"))["presets"] == []


def test_process_folder_job(session: Path) -> None:
    from derot.core.postprocess.recipe import builtin

    job = JobManager().start(
        "process-folder", {"folder": str(session), "recipe": builtin("gentle").to_dict()}
    )
    last = _wait(job, 300)
    assert last["kind"] == "done", last
    assert len(last["result"]["done"]) == 3 and len(list(session.glob("*_proc.tif"))) == 3
    assert any("fraction" in e for e in job.events)


# --- rolling batches + RGB alignment ------------------------------------------------------------


def test_derotate_rgb_column_edges_and_rolling(
    measured: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, server: Any
) -> None:
    from derot.service import derotate_api as da

    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(tmp_path / "support"))
    st = json.load(_req(server, "/api/derotate/open", "POST", {"folder": str(measured)}))
    f0 = st["frames"][0]
    assert "rgb" in f0 and "rgb_tip" in f0
    assert da.rgb_info([[0.5, 0.0], [-0.5, 0.0]]) == {
        "rgb": 1.0,
        "rgb_tip": "red +0.50, +0.00 px · blue -0.50, +0.00 px "
        "(vs green; aligned before derotation)",
    }
    assert da.rgb_info(None) == {"rgb": None, "rgb_tip": None}
    q = urllib.parse.urlencode({"path": f0["path"], "edges": 1})
    assert _req(server, f"/api/preview?{q}").read()[:4] == b"\x89PNG"
    prm = {"folder": str(measured), "mode": "rolling", "batch_size": 3, "batch_step": 1,
           "outputs": "both", "window_min": 20}  # fmt: skip
    last = _wait(server.jobs.start("derotate", prm), 600)
    assert last["kind"] == "done", last
    r = last["result"]
    assert len(r["paths"]) == 3 and r["folder"].endswith("rolling-N3")  # 5 frames, batches of 3
    assert [Path(d).name for d in r["dirs"]] == ["raw"]  # this session has no _conv twins
    assert all(Path(x).parent.name == "raw" for x in r["paths"])
    assert "rolling images (batch 3, step 1)" in r["status"] and r["kinds"] == ["raw"]
    q = urllib.parse.urlencode({"folder": str(measured), "kind": "raw", "edges": 1})
    assert _req(server, f"/api/derotate/result?{q}").read()[:4] == b"\x89PNG"
    assert _wait(server.jobs.start("derotate", {**prm, "batch_size": 1}))["kind"] == "error"
    # animation after processing: none yet, process the folder, then animate it
    raw = r["dirs"][0]
    q = urllib.parse.urlencode({"folder": raw})
    assert json.load(_req(server, f"/api/process/animation?{q}"))["frames"] == 0
    assert _wait(server.jobs.start("animate", {"folder": raw}))["kind"] == "error"
    gentle = json.load(_req(server, "/api/process/builtin?name=gentle"))["recipe"]
    job = server.jobs.start("process-folder", {"folder": raw, "recipe": gentle})
    assert _wait(job, 600)["kind"] == "done"
    assert json.load(_req(server, f"/api/process/animation?{q}"))["frames"] == 3
    last = _wait(server.jobs.start("animate", {"folder": raw, "formats": ["gif", "webp"],
                                               "fps": 4, "reverse": True}))  # fmt: skip
    assert last["kind"] == "done", last
    names = [Path(a).name for a in last["result"]["animations"]]
    assert names == ["rolling-N3-raw-4fps-reverse.gif", "rolling-N3-raw-4fps-reverse.webp"]
    info = json.load(_req(server, f"/api/process/animation?{q}"))
    assert len(info["animations"]) == 2
    da.SESSIONS.clear()


def test_night_presets_include_rolling(server: Any) -> None:
    names = [p["name"] for p in json.load(_req(server, "/api/night/presets"))["presets"]]
    assert {"rolling-5", "rolling-5-anim"} <= set(names)


def test_process_deconvolution_choices_and_psf_preview(session: Path, server: Any) -> None:
    import base64

    m = json.load(_req(server, "/api/process/meta"))
    dec = next(st for st in m["steps"] if st["key"] == "deconv")
    fields = {c["field"]: [o["value"] for o in c["options"]] for c in dec["choices"]}
    assert fields == {
        "method": ["rl", "rltv", "wiener"],
        "psf": ["auto", "gaussian", "moffat", "moon", "file"],
    }
    when = {c["field"]: c["when"] for c in dec["controls"]}
    assert when["nsr"] == {"method": ["wiener"]} and when["beta"] == {"psf": ["moffat"]}
    assert all(c["hint"] for c in dec["choices"])
    f = session / CONV
    _req(server, "/api/process/open", "POST", {"path": str(f)})
    recipe = json.load(_req(server, "/api/process/builtin?name=auto"))["recipe"]
    recipe["deconv"]["psf"] = "moffat"
    out = json.load(_req(server, "/api/process/psf", "POST", {"path": str(f), "recipe": recipe}))
    assert out["info"]["source"] == "moffat" and out["info"]["fwhm_px"] > 0
    assert base64.b64decode(out["png"])[:4] == b"\x89PNG"
    recipe["deconv"]["psf"] = "moon"  # the synthetic session has no usable moon: falls back
    out = json.load(_req(server, "/api/process/psf", "POST", {"path": str(f), "recipe": recipe}))
    assert out["info"]["source"] == "gaussian" and "Gaussian used" in out["info"]["note"]
    recipe["deconv"]["method"] = "wiener"
    png = _req(server, "/api/process/render", "POST", {"path": str(f), "recipe": recipe}).read()
    assert png[:4] == b"\x89PNG"


def test_stack_tab_api_and_job(tmp_path: Path, server: Any) -> None:
    from tests.test_ingest import write_avi
    from tests.test_stack import seeing_frames

    frames, _ = seeing_frames(20)
    cap = write_avi(tmp_path / "2026-11-27-2010_0-Saturn.AVI", frames)
    q = urllib.parse.urlencode({"folder": str(tmp_path)})
    lst = json.load(_req(server, f"/api/stack/captures?{q}"))
    assert [c["name"] for c in lst["captures"]] == [cap.name] and not lst["captures"][0]["ingested"]
    pq = urllib.parse.urlencode({"path": str(cap)})
    assert _req(server, f"/api/stack/frame?{pq}").read()[:4] == b"\x89PNG"  # before ingest
    assert _code(lambda: _req(server, f"/api/stack/result?{pq}")) == 404
    last = _wait(server.jobs.start("stack", {"captures": [str(cap)], "analyse_only": True}), 300)
    assert last["kind"] == "done", last
    c = json.load(_req(server, f"/api/stack/captures?{q}"))["captures"][0]
    assert c["ingested"] and c["graded"] and c["curve"][0] == 100 and c["stack"] is None
    last = _wait(server.jobs.start("stack", {"captures": [str(cap)], "keep": "50%"}), 300)
    assert last["kind"] == "done" and last["result"]["status"] == "Stacked 1 of 1 captures", last
    c = json.load(_req(server, f"/api/stack/captures?{q}"))["captures"][0]
    assert c["stack"]["ap_grid"]["count"] >= 1 and c["stack"]["raw"].endswith(".tif")
    assert _req(server, f"/api/stack/result?{pq}").read()[:4] == b"\x89PNG"
    assert _req(server, f"/api/stack/frame?{pq}").read()[:4] == b"\x89PNG"  # best graded frame
    assert _wait(server.jobs.start("stack", {"captures": []}))["kind"] == "error"
    # any keep value: a frame count -> AS_F<n>; an invalid one is refused with the reason
    last = _wait(server.jobs.start("stack", {"captures": [str(cap)], "keep": "7"}), 300)
    assert last["kind"] == "done", last
    c = json.load(_req(server, f"/api/stack/captures?{q}"))["captures"][0]
    assert "/AS_F7/" in c["stack"]["raw"]
    bad = _wait(server.jobs.start("stack", {"captures": [str(cap)], "keep": "0%"}))
    assert bad["kind"] == "error" and "above 0" in json.dumps(bad)
