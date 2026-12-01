"""Phase 7a: collimation helper (measurement, response fit, advice, session loop, folder watch)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest

from derot.core.collimate.calibrate import Step, fit_response
from derot.core.collimate.measure import direction_words, measure
from derot.core.collimate.session import CollimationSession, SessionOptions, combine
from derot.core.collimate.solve import advise, fraction_text, null_turns
from derot.core.collimate.sources import FolderWatcher, read_frames
from derot.core.collimate.synth import DonutSpec, Rig, random_rig, render_donut

# --- measurement ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "spec",
    [
        DonutSpec(off_x=0.15),  # the concept's ground-truth test (15 % right)
        DonutSpec(off_x=-0.05, off_y=0.2, radius=180, width=800, height=600, cx=400, cy=300),
        DonutSpec(radius=45, obstruction=0.4),
        DonutSpec(off_x=0.3, off_y=-0.1, brightness_tilt=0.4, noise=40, peak=5000),
        DonutSpec(width=1936, height=1096, cx=968, cy=548, radius=250, off_x=0.08, off_y=0.04),
        DonutSpec(off_x=0.1, vanes=3, vane_width=5, vane_angle_deg=-13),
        DonutSpec(off_x=-0.12, off_y=-0.07, vanes=0, blur=3.0, noise=120, peak=9000),
    ],
)
def test_offset_within_half_percent(spec: DonutSpec) -> None:
    r = measure(render_donut(spec))
    assert r.ok, r.error
    assert abs(r.off_x - spec.off_x) < 0.005 and abs(r.off_y - spec.off_y) < 0.005
    assert abs(r.radius / spec.radius - 1) < 0.01
    assert abs(r.obstruction - spec.obstruction) < 0.015
    assert abs(r.cx - spec.cx) < 1.0 and abs(r.cy - spec.cy) < 1.0


def test_rgb_8bit_and_bayer_frames() -> None:
    spec = DonutSpec(off_x=0.1, off_y=0.05)
    g16 = render_donut(spec)
    g8 = (g16 / 257).astype(np.uint8)
    rgb = np.dstack([g8, g8, g8])
    r = measure(rgb)
    assert r.ok and abs(r.off_x - 0.1) < 0.005 and abs(r.off_y - 0.05) < 0.005
    mosaic = g16.copy()
    mosaic[0::2, 0::2] = (mosaic[0::2, 0::2] * 0.6).astype(np.uint16)  # R pixels dimmer
    mosaic[1::2, 1::2] = (mosaic[1::2, 1::2] * 0.8).astype(np.uint16)
    rb = measure(mosaic, bayer=True)
    assert rb.ok and abs(rb.off_x - 0.1) < 0.006 and abs(rb.off_y - 0.05) < 0.006


def test_star_off_frame_centre_warns() -> None:
    r = measure(render_donut(DonutSpec(cx=150, cy=130, off_x=0.05)))
    assert r.ok and r.star_offset > 0.25
    assert any("off the frame centre" in w for w in r.warnings)


def test_saturation_warns() -> None:
    r = measure(render_donut(DonutSpec(peak=90000)))
    assert r.ok and any("Saturated" in w for w in r.warnings)


@pytest.mark.parametrize(
    ("img", "why"),
    [
        (np.full((300, 400), 500, np.uint16), "no star"),
        (render_donut(DonutSpec(radius=8, obstruction=0.3)), "defocus more"),
        (render_donut(DonutSpec(radius=60, obstruction=0.0, vanes=0)), "defocus more"),
    ],
)
def test_bad_frames_say_why(img: np.ndarray, why: str) -> None:
    r = measure(img)
    assert not r.ok and why in r.error


def test_direction_words() -> None:
    assert direction_words(1, 0) == "right"
    assert direction_words(0, -1) == "up"
    assert direction_words(-1, 1) == "down-left"


# --- response + advice ------------------------------------------------------------------------


def _steps(rig: Rig, turns_list: list[list[float]]) -> list[Step]:
    out = []
    for t in turns_list:
        before = rig.true_offset()
        rig.apply(t)
        out.append(Step(np.array(t, float), rig.true_offset() - before))
    return out


@pytest.mark.parametrize("seed", range(12))
def test_two_probes_recover_rig_and_null_it(seed: int) -> None:
    rig = random_rig(seed)
    resp = fit_response(_steps(rig, [[0.125, 0, 0], [0, 0.125, 0]]))
    assert resp is not None
    assert resp.mirrored == rig.mirrored
    assert abs(resp.gain - rig.gain) < 1e-9 and resp.residual < 1e-9
    t = null_turns(rig.true_offset(), resp)
    assert abs(t.sum()) < 1e-12  # piston pinned: focus does not move
    rig.apply(t)
    assert np.hypot(*rig.true_offset()) < 1e-9


def test_one_probe_is_not_enough() -> None:
    rig = random_rig(3)
    assert fit_response(_steps(rig, [[0.125, 0, 0]])) is None
    assert fit_response(_steps(random_rig(3), [[0.125, 0, 0], [0.125, 0, 0]])) is None


def test_advice_labels_and_tolerance() -> None:
    rig = Rig(rotation_deg=0, mirrored=False, gain=1.0, initial=(0, 0))
    resp = fit_response(_steps(rig, [[0.125, 0, 0], [0, 0.125, 0]]))
    assert resp is not None
    a = advise(np.array([0.0, 0.2]), resp)
    assert not a.collimated and sum(1 for t in a.turns if t.first) == 1
    assert abs(sum(t.turns for t in a.turns)) < 1e-12
    first = next(t for t in a.turns if t.first)
    assert first.label.startswith(("↻", "↺")) and "turn" in first.label
    assert advise(np.array([0.01, 0.0]), resp).collimated
    assert advise(np.array([0.05, 0.0]), resp, se=0.03).collimated  # within the noise
    assert fraction_text(2) == "1/8" and fraction_text(20) == "1 1/4" and fraction_text(16) == "1"


# --- session loop on the simulator --------------------------------------------------------------


def _feed(sess: CollimationSession, rig: Rig, n: int) -> None:
    for _ in range(n):
        r = measure(rig.frame())
        r.time = 0.0  # arrival order
        sess.add(r)


@pytest.mark.parametrize("seed", [1, 2, 5, 8])
def test_simulated_session_converges(seed: int) -> None:
    rig = random_rig(seed)
    sess = CollimationSession(SessionOptions(window=8, min_readings=4, tolerance=0.02))
    _feed(sess, rig, 6)
    g = sess.guide()
    assert g["phase"] == "probe-a"
    for _ in range(3):  # probe A, then B (possibly a second, larger probe)
        if sess.response() is not None:
            break
        probe = sess.guide()["probe"]
        rig.apply(probe)
        sess.record(probe, "probe")
        _feed(sess, rig, 6)
    assert sess.response() is not None and sess.response().mirrored == rig.mirrored
    start = float(np.hypot(*rig.true_offset()))
    hand = np.random.default_rng(seed)
    for _ in range(4):
        adv = sess.advice()
        assert adv is not None
        if adv.collimated:
            break
        # a person turns about as told: 10 % scale error, 5 degrees of slop
        t = [x.turns * (1 + hand.normal(0, 0.1)) + hand.normal(0, 5 / 360) for x in adv.turns]
        rig.apply(t)
        sess.record(t, "advice")
        _feed(sess, rig, 6)
    end = float(np.hypot(*rig.true_offset()))
    assert start > 0.05 and end < 0.03
    assert sess.advice() is not None and sess.advice().collimated


def test_undo_and_combine() -> None:
    rig = Rig()
    sess = CollimationSession()
    _feed(sess, rig, 3)
    sess.record([0.125, 0, 0], "probe")
    _feed(sess, rig, 2)
    assert sess.undo() and len(sess.segments) == 1 and len(sess.segments[0].readings) == 5
    avg = combine(sess.segments[0].readings)
    assert avg is not None and avg.n + avg.rejected == 5 and avg.se < 0.02


def test_readings_go_to_the_segment_they_were_taken_in() -> None:
    sess = CollimationSession(started=100.0)
    sess.record([0.1, 0, 0], "probe", at=200.0)
    r = measure(render_donut(DonutSpec()))
    r.time = 150.0  # saved before the turn was recorded
    sess.add(r)
    assert len(sess.segments[0].readings) == 1 and not sess.segments[1].readings


def test_session_log_saved(tmp_path: Path) -> None:
    sess = CollimationSession()
    _feed(sess, Rig(), 3)
    p = sess.save(tmp_path)
    d = json.loads(p.read_text())
    assert p.parent.name == "collimation" and d["version"] == 1 and len(d["readings"]) == 3


# --- sources --------------------------------------------------------------------------------------


def test_folder_watcher_reports_complete_new_files(tmp_path: Path) -> None:
    old = tmp_path / "old.png"
    cv2.imwrite(str(old), render_donut(DonutSpec()))
    sub = tmp_path / "Saturn" / "2026-12-01Z"
    sub.mkdir(parents=True)
    w = FolderWatcher(tmp_path)
    new = sub / "snap.png"
    cv2.imwrite(str(new), render_donut(DonutSpec(off_x=0.1)))
    assert w.poll() == []  # first sight: size not known to be stable yet
    assert w.poll() == [new]
    assert w.poll() == []
    (tmp_path / "collimation").mkdir()
    cv2.imwrite(str(tmp_path / "collimation" / "x.png"), render_donut(DonutSpec()))
    w.poll()
    assert w.poll() == []  # our own log folder is skipped


def test_read_frames_png_and_fits(tmp_path: Path) -> None:
    from astropy.io import fits

    img = render_donut(DonutSpec(off_y=0.1))
    cv2.imwrite(str(tmp_path / "a.png"), img)
    fits.PrimaryHDU(np.flipud(img)).writeto(tmp_path / "a.fits")  # FITS rows run bottom-up
    os.utime(tmp_path / "a.png", (time.time(), 1_000_000.0))
    for name in ("a.png", "a.fits"):
        (data, bayer, _t), *_ = list(read_frames(tmp_path / name))
        r = measure(data, bayer)
        assert r.ok and abs(r.off_y - 0.1) < 0.005, name
    assert next(read_frames(tmp_path / "a.png"))[2] == 1_000_000.0


# --- service + CLI -----------------------------------------------------------------------------


@pytest.fixture
def http() -> Any:
    import threading

    from derot.service.server import make_server

    srv = make_server(0, token="t")
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    port = srv.server_address[1]

    def call(path: str, body: dict[str, Any] | None = None) -> Any:
        import urllib.request

        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/collimate/{path}", data=data,
                                     method="POST" if data is not None else "GET")  # fmt: skip
        req.add_header("X-Derot-Token", "t")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if r.headers["Content-Type"] == "application/json" else raw

    yield call
    call("close", {})
    srv.shutdown()
    srv.server_close()


def _wait_for(call: Any, cond: Any, timeout: float = 20.0) -> dict[str, Any]:
    end = time.time() + timeout
    st = call("state")
    while not cond(st) and time.time() < end:
        time.sleep(0.1)
        st = call("state")
    return st


def test_service_simulator_loop(http: Any) -> None:
    st = http(
        "open", {"source": "simulator", "seed": 4, "options": {"window": 6, "min_readings": 3}}
    )
    assert st["source"] == "simulator"
    st = _wait_for(http, lambda s: s["guide"]["phase"] == "probe-a")
    assert http("frame")[:4] == b"\x89PNG"
    for _ in range(4):
        if st["response"]:
            break
        probe = st["guide"]["probe"]
        n = len(st["segments"])
        http("record", {"turns": probe, "kind": "probe"})
        st = _wait_for(http, lambda s, n=n: (s["segments"][-1]["average"] or {}).get("n", 0) >= 3
                       and len(s["segments"]) == n + 1)  # fmt: skip
    assert st["response"] is not None and st["advice"] is not None
    for _ in range(4):
        if st["advice"]["collimated"]:
            break
        n = len(st["segments"])
        http("record", {"turns": [t["turns"] for t in st["advice"]["turns"]], "kind": "advice"})
        st = _wait_for(http, lambda s, n=n: len(s["segments"]) == n + 1
                       and (s["segments"][-1]["average"] or {}).get("n", 0) >= 3)  # fmt: skip
    sim = st["simulator"]
    assert np.hypot(sim["true_off_x"], sim["true_off_y"]) < 0.03
    before = len(st["segments"])
    st = http("undo", {})
    assert len(st["segments"]) == before - 1


def test_service_folder_source_and_log(http: Any, tmp_path: Path) -> None:
    st = http("open", {"source": "folder", "folder": str(tmp_path)})
    assert st["running"] and st["seq"] == 0
    for k in range(3):
        cv2.imwrite(str(tmp_path / f"snap{k}.png"), render_donut(DonutSpec(off_x=0.12, seed=k)))
    st = _wait_for(http, lambda s: s["seq"] >= 3)
    assert st["current"]["n"] == 3 and abs(st["current"]["off_x"] - 0.12) < 0.005
    http("close", {})
    logs = list((tmp_path / "collimation").glob("*.collimate.json"))
    assert len(logs) == 1 and len(json.loads(logs[0].read_text())["readings"]) == 3


def test_cli_analyse(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app

    cv2.imwrite(str(tmp_path / "a.png"), render_donut(DonutSpec(off_y=-0.1)))
    res = CliRunner().invoke(app, ["collimate", "analyse", str(tmp_path)])
    assert res.exit_code == 0, res.output
    assert "offset  10.0% up" in res.output and "Average of 1 frames" in res.output


def test_service_stream_push(http: Any, tmp_path: Path) -> None:
    import base64
    import urllib.error

    st = http("open", {"source": "stream", "folder": str(tmp_path)})
    assert st["source"] == "stream" and st["running"]
    g16 = render_donut(DonutSpec(off_x=-0.1, off_y=0.05, cx=170, cy=330, peak=90000))
    g8 = (np.clip(g16, 0, 65535) / 257).astype(np.uint8)  # a stretched, clipped display
    for _ in range(3):
        r = http("push", {"width": 640, "height": 480, "name": "ASICap",
                          "data": base64.b64encode(g8.tobytes()).decode()})  # fmt: skip
        assert r["ok"], r
    st = http("state")
    assert st["current"]["n"] == 3 and abs(st["current"]["off_x"] + 0.1) < 0.006
    assert not st["warnings"]  # display levels and window position are not judged
    with pytest.raises(urllib.error.HTTPError) as e:
        http("push", {"width": 10, "height": 10, "data": "AAAA"})
    assert e.value.code == 400
    http("close", {})
    assert list((tmp_path / "collimation").glob("*.collimate.json"))
