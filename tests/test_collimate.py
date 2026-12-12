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
from derot.core.collimate.measure import MeasureOptions, direction_words, find_preview_area, measure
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


# --- not a star (live window: interface, a room seen through the camera) -----------------------

LIVE = MeasureOptions(display=True, crop_to_preview=True)


def fake_capture_window(
    star: np.ndarray | None = None, preview: np.ndarray | None = None
) -> np.ndarray:
    """A capture program's window as the live stream sees it (8-bit grey): flat title bar with
    text, a preview on the left (dark sky, the given scene, or a star), a flat side panel with
    labels, a histogram box and two bright buttons."""
    rng = np.random.default_rng(3)
    w = np.full((520, 864), 44, np.uint8)
    w[:14] = 58
    w[4:10, 380:480:6] = 200  # title text
    sky = np.clip(rng.normal(3, 2, (506, 656)), 0, 255).astype(np.uint8)
    w[14:520, 0:656] = sky if preview is None else preview
    if star is not None:
        h_, w_ = star.shape
        y0, x0 = 260 - h_ // 2, 330 - w_ // 2
        w[y0 : y0 + h_, x0 : x0 + w_] = np.maximum(w[y0 : y0 + h_, x0 : x0 + w_], star)
    for y in range(40, 480, 34):  # labels: short bright strokes on the flat panel
        for x in range(672, 840, 9):
            w[y : y + 7, x : x + 5] = 175
    w[200:290, 670:850] = 30  # histogram box with its curve
    xs = np.arange(672, 848)
    w[(280 - 60 * np.exp(-(((xs - 700) / 25.0) ** 2))).astype(int), xs] = 220
    w[470:500, 672:760] = 235  # buttons
    w[470:500, 768:850] = 235
    return w


def _star8(off_x: float = 0.12, off_y: float = -0.08) -> np.ndarray:
    g = render_donut(DonutSpec(width=300, height=300, cx=150, cy=150, radius=90, off_x=off_x,
                               off_y=off_y, peak=60000))  # fmt: skip
    return np.clip(g / 60000 * 210, 0, 255).astype(np.uint8)


def _room() -> np.ndarray:
    """A room through a wide lens: large smooth light and dark shapes, a ring lamp."""
    rng = np.random.default_rng(5)
    small = rng.uniform(0, 255, (12, 16)).astype(np.float32)
    img = cv2.resize(small, (656, 506), interpolation=cv2.INTER_CUBIC)
    yy, xx = np.mgrid[0:506, 0:656]
    d = np.hypot(xx - 300, yy - 280)
    img[(d > 18) & (d < 28)] = 10  # a dark ring lamp on a light ceiling
    img[(xx > 60) & (xx < 140) & (yy > 50) & (yy < 300)] = 250  # a window
    return np.clip(img, 0, 255).astype(np.uint8)


@pytest.mark.parametrize(
    "frame",
    [
        fake_capture_window(),  # dark preview: the panel is the brightest thing
        fake_capture_window(preview=_room()),
        _room(),
        np.clip(cv2.GaussianBlur(_room(), (0, 0), 12) * 0.06, 0, 255).astype(np.uint8),  # dim
        render_donut(DonutSpec(radius=90, obstruction=0.0, vanes=0)),  # a lamp: no dark centre
    ],
    ids=["panel", "window-room", "room", "room-dim", "lamp"],
)
def test_not_a_star_gives_no_reading(frame: np.ndarray) -> None:
    for opts in (LIVE, MeasureOptions(display=True), None):
        r = measure(frame, opts=opts)
        assert not r.ok, (r.magnitude, r.coverage, r.roundness, r.ring_min, r.sky_level)


def test_star_in_capture_window_found_inside_preview() -> None:
    frame = fake_capture_window(_star8())
    box = find_preview_area(frame)
    assert box is not None and box[2] <= 660 and box[3] >= 480  # the preview, not the panel
    r = measure(frame, opts=LIVE)
    assert r.ok, r.error
    assert abs(r.off_x - 0.12) < 0.006 and abs(r.off_y + 0.08) < 0.006
    assert r.area and r.area[0] + r.area[2] <= 660  # the panel was never searched
    assert abs(r.cx - 330) < 1.5 and abs(r.cy - 260) < 1.5  # full-window coordinates
    # beside brighter interface without the crop: the next candidate is tried
    r2 = measure(frame, opts=MeasureOptions(display=True))
    assert r2.ok and abs(r2.off_x - 0.12) < 0.006
    # a plain camera frame is all preview
    assert find_preview_area(_star8()) is None


def test_lost_star_clears_the_reading() -> None:
    s = CollimationSession(SessionOptions(min_readings=3))
    good = measure(render_donut(DonutSpec(off_x=0.1)))
    bad = measure(np.full((300, 400), 500, np.uint16))
    for _ in range(4):
        s.add(good)
    assert s.current() is not None
    for _ in range(3):
        s.add(bad)
    st = s.state()
    assert st["current"] is None and st["guide"]["phase"] == "no-star" and st["advice"] is None
    assert st["warnings"] == []
    s2 = CollimationSession(SessionOptions(min_readings=3))
    for k in range(10):  # stray readings among failures are not an offset
        s2.add(good if k in (2, 5, 8) else bad)
    assert not s2.star_lost() and s2.current() is None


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
    assert p.parent.name == "collimation" and d["version"] == 2 and len(d["readings"]) == 3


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
def http(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The service with the example setup (8" Classical Cassegrain) saved: collimation needs one."""
    import threading

    from derot.core.capture.equipment import example_equipment, save_equipment
    from derot.service.server import make_server

    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(tmp_path / "support"))
    (tmp_path / "support").mkdir()
    save_equipment(example_equipment())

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


def test_service_needs_a_supported_setup(http: Any, tmp_path: Path) -> None:
    import urllib.error

    from derot.core.capture.equipment import Equipment, example_equipment, save_equipment

    prof = http("profile")
    assert prof["ready"] and prof["kind"] == "classical-cassegrain" and prof["obstruction"] == 0.33
    eq = example_equipment()
    eq.scopes[0].kind = "refractor"
    save_equipment(eq)
    assert not http("profile")["ready"] and "not supported" in http("profile")["message"]
    with pytest.raises(urllib.error.HTTPError) as e:
        http("open", {"source": "simulator"})
    assert e.value.code == 409
    save_equipment(Equipment())
    assert "Set up your telescope" in http("profile")["message"]
    eq.scopes[0].kind = "schmidt-cassegrain"
    save_equipment(eq)
    st = http("open", {"source": "simulator", "seed": 2})
    assert st["profile"]["kind"] == "schmidt-cassegrain" and st["element"] == "secondary"
    assert st["options"]["probe_sixteenths"] == 1
    eq.scopes[0].kind = "classical-cassegrain"
    save_equipment(eq)
    http("open", {"source": "simulator", "seed": 2})
    st = http("element", {"element": "secondary"})
    assert st["element"] == "secondary" and st["options"]["probe_sixteenths"] == 1
    # the setup changes while running: a new session for the new telescope on the same source
    eq.scopes[0].kind = "newtonian"
    save_equipment(eq)
    st = http("telescope", {})
    assert st["running"] and st["source"] == "simulator"
    assert st["profile"]["kind"] == "newtonian" and st["element"] == "primary"
    assert st["options"]["probe_sixteenths"] == 2 and len(st["segments"]) == 1
    eq.scopes[0].kind = "refractor"
    save_equipment(eq)
    st = http("telescope", {})
    assert not st["running"] and st["source"] == "" and not st["equipment"]["ready"]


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


def test_service_simulator_window_loop(http: Any) -> None:
    """Practice through the live path: the rig's display frames (what the app shows in its
    simulator window) are pushed back like a captured window, probes and advice null it."""
    import base64

    st = http("open", {"source": "stream", "simulate": 7})
    assert st["source"] == "stream" and st["simulator"]

    def feed(n: int) -> dict[str, Any]:
        for _ in range(n):
            png = http("simframe")
            g = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
            win = fake_capture_window(preview=cv2.resize(g, (656, 506)))  # inside a window
            r = http("push", {"width": 864, "height": 520,
                              "data": base64.b64encode(win.tobytes()).decode()})  # fmt: skip
            assert r["ok"], r
        return http("state")

    st = feed(4)
    for _ in range(4):
        if st["guide"].get("probe"):
            st = http("record", {"turns": st["guide"]["probe"], "kind": "probe"})
        elif st["advice"] and not st["advice"]["collimated"]:
            st = http("record", {"turns": [t["turns"] for t in st["advice"]["turns"]],
                                 "kind": "advice"})  # fmt: skip
        st = feed(4)
    truth = np.hypot(st["simulator"]["true_off_x"], st["simulator"]["true_off_y"])
    assert st["response"] is not None and truth < 0.03, st["guide"]
    http("close", {})


def test_service_push_camera_frames(http: Any) -> None:
    """Raw camera frames (the app's own capture, `camera: true`) are measured as data: a dim
    linear donut with a dark sky, no display stretch or window crop."""
    import base64

    from derot.core.collimate.synth import DonutSpec, render_donut

    http("open", {"source": "stream"})
    a = render_donut(DonutSpec(obstruction=0.35, off_x=0.08, off_y=-0.04))
    g = np.clip(a / a.max() * 150, 0, 255).astype(np.uint8)  # peak ~60 % like a sane exposure
    h, w = g.shape
    for _ in range(3):
        r = http("push", {"width": w, "height": h, "camera": True,
                          "data": base64.b64encode(g.tobytes()).decode()})  # fmt: skip
        assert r["ok"], r
    st = http("state")
    assert st["last"]["area"] is None or st["last"]["area"] == []
    assert abs(st["current"]["off_x"] - 0.08) < 0.01 and abs(st["current"]["off_y"] + 0.04) < 0.01
    http("close", {})
