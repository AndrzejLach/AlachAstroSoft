"""ADC setup helper: R-B measurement, rotate/separate advice, a full simulated setup, lever log,
prediction and the service (docs/design/adc.md)."""

from __future__ import annotations

import base64
import json
import math
import random
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from derot.core.capture.adc import (
    AdcSession,
    Reading,
    cells_rgb,
    log_setting,
    measure_bayer,
    read_log,
    suggest_lever,
)


def _mosaic(res: tuple[float, float], size: int = 400, noise: float = 0.01, seed: int = 1,
            pattern: str = "RGGB", blur: float = 2.0) -> np.ndarray:  # fmt: skip
    """A banded planet on an RGGB sensor with blue at +res/2 and red at -res/2 (sensor px)."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:size, 0:size].astype(float)
    c = size / 2

    def scene(ox: float, oy: float) -> np.ndarray:
        r = np.hypot(x - c - ox, (y - c - oy) / 0.93) / 60
        bands = 1 - 0.2 * np.sin((y - c - oy) / 60 * 7.5) ** 2
        return 0.8 / (1 + np.exp((r - 1) * 60 / blur)) * bands

    cells = {"RGGB": ("R", "G", "G", "B"), "BGGR": ("B", "G", "G", "R")}[pattern]
    which = np.empty((size, size), dtype="<U1")
    which[0::2, 0::2], which[0::2, 1::2] = cells[0], cells[1]
    which[1::2, 0::2], which[1::2, 1::2] = cells[2], cells[3]
    out = np.zeros((size, size))
    for ch, (ox, oy), tint in (("R", (-res[0] / 2, -res[1] / 2), 1.0), ("G", (0, 0), 0.86),
                               ("B", (res[0] / 2, res[1] / 2), 0.62)):  # fmt: skip
        m = which == ch
        out[m] = (scene(ox, oy) * tint)[m]
    out += rng.normal(0, noise, out.shape)
    return (np.clip(out, 0, 1) * 255).astype(np.uint8)


@pytest.mark.parametrize("res", [(0.0, 0.0), (2.0, 0.0), (1.0, -1.5), (-3.0, 2.5), (0.3, 0.4)])
def test_measure_bayer_within_tenth_px(res: tuple[float, float]) -> None:
    r = measure_bayer(_mosaic(res), "RGGB")
    assert r.ok, r.reason
    assert abs(r.vec[0] - res[0]) < 0.1 and abs(r.vec[1] - res[1]) < 0.1, r.vec


def test_measure_other_pattern_and_step() -> None:
    r = measure_bayer(_mosaic((1.5, -0.5), pattern="BGGR"), "BGGR")
    assert abs(r.vec[0] - 1.5) < 0.1 and abs(r.vec[1] + 0.5) < 0.1, r.vec
    # every other cell (the app downsamples big frames): still within a few tenths
    raw = _mosaic((2.0, 1.0), size=800, blur=4.0)
    sub = np.zeros((400, 400), np.uint8)
    for dy in (0, 1):
        for dx in (0, 1):
            sub[dy::2, dx::2] = raw[dy::4, dx::4]
    r2 = measure_bayer(sub, "RGGB", step=2)
    assert abs(r2.vec[0] - 2.0) < 0.3 and abs(r2.vec[1] - 1.0) < 0.3, r2.vec


def test_cells_rgb_shape_and_no_planet() -> None:
    assert cells_rgb(np.zeros((10, 12), np.uint8), "RGGB").shape == (5, 6, 3)
    r = measure_bayer(np.full((200, 200), 3, np.uint8), "RGGB")
    assert not r.ok and "dark" in r.reason


def _feed(s: AdcSession, v: tuple[float, float], n: int = 8) -> None:
    for _ in range(n):
        s.add(Reading(True, v))


def test_advice_steps() -> None:
    s = AdcSession()
    _feed(s, (3.0, -4.0))  # atmosphere: 5 px
    assert s.advice()["phase"] == "baseline"
    s.record_baseline()
    assert s.advice()["phase"] == "open"  # nothing corrected yet
    # corrects 60 % along the axis, nothing across: under-corrected -> open more
    _feed(s, (1.2, -1.6))
    a = s.advice()
    assert (
        a["phase"] == "separate" and a["separate"] == "open" and a["along_px"] == pytest.approx(2.0)
    )
    # over-corrected
    _feed(s, (-1.2, 1.6))
    assert s.advice()["separate"] == "close"

    # corrects 3 px along and 1.5 px across (axis ~27 deg off): rotate; direction unknown
    # until a turn has been seen. Axis u = (0.6, -0.8), across n = (0.8, 0.6).
    def res(along: float, across: float) -> tuple[float, float]:
        return (0.6 * along + 0.8 * across, -0.8 * along + 0.6 * across)

    _feed(s, res(2.0, 1.5))
    a = s.advice()
    assert a["phase"] == "rotate" and a["rotate"] is None
    e0 = a["axis_error_deg"]
    s.turned("cw")
    _feed(s, res(2.0, 2.0))  # the cw turn moved the ADC's axis further off (more across)
    assert s.cw_effect is not None
    a = s.advice()
    assert abs(a["axis_error_deg"]) > abs(e0) and a["rotate"] == "ccw"
    _feed(s, (0.1, 0.2))
    assert s.advice()["phase"] == "done"


def test_small_dispersion_needs_no_adc() -> None:
    s = AdcSession()
    _feed(s, (0.2, -0.3))
    s.record_baseline()
    a = s.advice()
    assert a["phase"] == "done" and "not needed" in a["text"]


@pytest.mark.parametrize("seed", range(40))
def test_simulated_setup_reaches_one_px(seed: int) -> None:
    """A hidden ADC (random camera rotation, mirror, body rotation, lever) and an atmosphere;
    following only the advice gets the residual below 1 px."""
    rng = random.Random(seed)
    atm_ang = rng.uniform(0, 2 * math.pi)
    atm = rng.uniform(2.0, 6.0)
    A = (atm * math.cos(atm_ang), atm * math.sin(atm_ang))
    theta = rng.uniform(0, 2 * math.pi)  # ADC body angle
    parity = rng.choice([1, -1])  # how "clockwise" shows in the image
    lever = 0.0  # 0 = no correction
    k = 8.0  # px of correction at lever 1

    def reading() -> Reading:
        c = (k * lever * math.cos(theta), k * lever * math.sin(theta))
        return Reading(True, (A[0] - c[0] + rng.gauss(0, 0.15), A[1] - c[1] + rng.gauss(0, 0.15)))

    s = AdcSession()
    for _ in range(8):
        s.add(reading())
    s.record_baseline()
    for _step in range(200):
        for _ in range(8):
            s.add(reading())
        a = s.advice()
        if a["phase"] == "done":
            break
        if a["phase"] in ("open", "separate"):
            lever = max(0.0, lever + (0.04 if a["separate"] == "open" else -0.02))
        elif a["phase"] == "rotate":
            way = a["rotate"] or rng.choice(["cw", "ccw"])
            theta += parity * math.radians(4 if way == "cw" else -4)
            s.turned(way)
    c = (k * lever * math.cos(theta), k * lever * math.sin(theta))
    assert math.hypot(A[0] - c[0], A[1] - c[1]) < 1.0, (seed, _step, a)


def test_lever_log_and_suggestion(tmp_path: Path) -> None:
    p = tmp_path / "adc.jsonl"
    assert suggest_lever(30, path=p) is None
    log_setting({"altitude_deg": 30.0, "lever": 4.0, "setup": "C8"}, p)
    one = suggest_lever(45, "C8", p)
    # through zero: lever scales with tan z (tan 45 / tan 60 = 0.577)
    assert one is not None and one["lever"] == pytest.approx(4.0 * 1 / math.sqrt(3), abs=0.1)
    log_setting({"altitude_deg": 60.0, "lever": 2.0, "setup": "C8"}, p)
    log_setting({"altitude_deg": 20.0, "lever": 9.0, "setup": "other"}, p)
    two = suggest_lever(45, "C8", p)
    assert two is not None and two["settings"] == 2 and 2.0 < two["lever"] < 4.0
    assert len(read_log(p)) == 3


def test_predict_with_site(monkeypatch: pytest.MonkeyPatch) -> None:
    from derot.core.capture.adc import predict
    from derot.core.capture.equipment import dispersion_arcsec

    monkeypatch.setenv("DEROT_SITE", "54.56,18.54,100")
    try:
        p = predict("saturn", 0.164, "2026-11-08T19:00:00")
    except Exception as e:  # kernels not downloaded
        pytest.skip(f"ephemeris unavailable: {e}")
    now = p["now"]
    assert p["site"] and now["altitude_deg"] > 10
    assert now["dispersion_arcsec"] == pytest.approx(
        dispersion_arcsec(now["altitude_deg"], elevation_m=100), abs=0.02
    )
    assert now["dispersion_px"] == pytest.approx(now["dispersion_arcsec"] / 0.164, abs=0.1)
    assert len(p["night"]) == 21


def test_predict_without_site(monkeypatch: pytest.MonkeyPatch) -> None:
    from derot.core.capture.adc import predict

    monkeypatch.delenv("DEROT_SITE", raising=False)
    monkeypatch.setattr("derot.core.config.default_site", lambda: None)
    p = predict("jupiter", 0.16)
    assert not p["site"] and "site" in p["text"]


@pytest.fixture
def adc_http() -> Any:
    import threading
    import urllib.request

    from derot.service.server import make_server

    srv = make_server(0, token="t")
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    port = srv.server_address[1]

    def call(path: str, body: dict[str, Any] | None = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/adc/{path}", data=data,
                                     method="POST" if data is not None else "GET")  # fmt: skip
        req.add_header("X-Derot-Token", "t")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())

    yield call
    srv.shutdown()


def test_service_session(adc_http: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("derot.core.config.default_site", lambda: None)
    st = adc_http("open", {"planet": "saturn"})
    assert st["open"] and st["advice"]["phase"] == "wait"

    def push(res: tuple[float, float], seed: int) -> Any:
        raw = _mosaic(res, seed=seed)
        return adc_http("push", {"width": 400, "height": 400, "bayer": "RGGB",
                                 "data": base64.b64encode(raw.tobytes()).decode()})  # fmt: skip

    for i in range(5):
        st = push((2.0, -3.0), i)
    assert st["advice"]["phase"] == "baseline"
    assert st["current"]["x"] == pytest.approx(2.0, abs=0.1)
    st = adc_http("baseline", {})
    assert st["baseline"]["px"] == pytest.approx(math.hypot(2, 3), abs=0.1)
    for i in range(8):
        st = push((0.1, -0.1), 10 + i)
    assert st["advice"]["phase"] == "done"
    st = adc_http("save", {"lever": 3.5})
    assert st["saved"]["lever"] == 3.5 and st["saved"]["residual_px"] < 0.3
    assert read_log()[-1]["lever"] == 3.5  # private support dir (conftest)
    st = adc_http("save", {"lever": 9, "practice": True})  # simulator: shown, not logged
    assert st["saved"]["practice"] and len(read_log()) == 1
    st = adc_http("turned", {"direction": "cw"})
    assert st["turns"] == 1
    assert adc_http("close", {}) == {"open": False}
