"""ADC setup helper (Capture tab): live red-blue spread from the camera, guided rotation and prism
separation, prediction from the site, and a log of lever settings (docs/design/adc.md).

    POST /api/adc/open      {planet, setup?}: start a session (forgets the previous one)
    POST /api/adc/close
    GET  /api/adc/state     meter + advice + prediction + suggested lever (poll it)
    POST /api/adc/push      {width, height, data: base64 8-bit Bayer mosaic, bayer: RGGB,
                             step?: cells skipped (1 = every cell)}: one camera frame
    POST /api/adc/baseline  the ADC is at no correction now: record the atmosphere's spread
    POST /api/adc/turned    {direction: cw|ccw}: the ADC body was turned that way
    POST /api/adc/reset     start over (same planet)
    POST /api/adc/save      {lever?, practice?}: log this setting (altitude, setup, residual,
                            lever); practice (simulated camera) is not logged
    GET  /api/adc/predict   ?planet=&setup=&time=: altitude and dispersion now and over the night
"""

from __future__ import annotations

import base64
import binascii
import threading
import time
from collections.abc import Callable
from typing import Any

import numpy as np

from derot.core.capture.adc import AdcSession, log_setting, measure_bayer, predict, suggest_lever
from derot.service.api import ApiError

PREDICT_EVERY_S = 300.0


def _scale(setup: str | None) -> tuple[str | None, float | None]:
    from derot.core.capture.equipment import EquipmentError, load_equipment

    try:
        o = load_equipment().optics(setup or None)
    except (EquipmentError, OSError, ValueError):
        return setup, None
    return o.setup, o.arcsec_per_px


class Controller:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.session: AdcSession | None = None
        self.planet = "saturn"
        self.setup: str | None = None
        self.arcsec_per_px: float | None = None
        self.prediction: dict[str, Any] | None = None
        self.predicted_at = 0.0
        self.frames = 0
        self.saved: dict[str, Any] | None = None

    def open(self, body: dict[str, Any]) -> dict[str, Any]:
        planet = str(body.get("planet") or "saturn").lower()
        setup, scale = _scale(body.get("setup") or None)
        with self.lock:
            self.session = AdcSession()
            self.planet, self.setup, self.arcsec_per_px = planet, setup, scale
            self.prediction, self.predicted_at, self.frames, self.saved = None, 0.0, 0, None
        return self.state()

    def close(self) -> dict[str, Any]:
        with self.lock:
            self.session = None
        return {"open": False}

    def _need(self) -> AdcSession:
        if self.session is None:
            raise ApiError(409, "no ADC session: open one first")
        return self.session

    def _predict(self) -> dict[str, Any] | None:
        now = time.time()
        if self.prediction is None or now - self.predicted_at > PREDICT_EVERY_S:
            try:
                self.prediction = predict(self.planet, self.arcsec_per_px)
            except Exception as e:  # ephemeris kernels missing etc.: the meter still works
                self.prediction = {"planet": self.planet, "site": False, "text": str(e)}
            self.predicted_at = now
        return self.prediction

    def push(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            w, h = int(body["width"]), int(body["height"])
            raw = base64.b64decode(str(body["data"]), validate=True)
        except (KeyError, ValueError, binascii.Error) as e:
            raise ApiError(400, f"bad frame: {e}") from e
        if w <= 0 or h <= 0 or len(raw) != w * h:
            raise ApiError(400, f"bad frame: {len(raw)} bytes for {w} x {h}")
        bayer = str(body.get("bayer") or "")
        if not bayer:
            raise ApiError(400, "the ADC helper needs a colour (Bayer) camera")
        step = max(1, int(body.get("step") or 1))
        img = np.frombuffer(raw, dtype=np.uint8).reshape(h, w)
        try:
            r = measure_bayer(img, bayer, step)
        except ValueError as e:
            raise ApiError(400, str(e)) from e
        with self.lock:
            s = self._need()
            s.add(r)
            self.frames += 1
        return self.state()

    def baseline(self) -> dict[str, Any]:
        with self.lock:
            try:
                self._need().record_baseline()
            except ValueError as e:
                raise ApiError(409, str(e)) from e
        return self.state()

    def turned(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            try:
                self._need().turned(str(body.get("direction", "")))
            except ValueError as e:
                raise ApiError(400, str(e)) from e
        return self.state()

    def reset(self) -> dict[str, Any]:
        with self.lock:
            self._need()
            self.session = AdcSession()
            self.saved = None
        return self.state()

    def save(self, body: dict[str, Any]) -> dict[str, Any]:
        lever = body.get("lever")
        try:
            lever_v = None if lever in (None, "") else float(lever)
        except (TypeError, ValueError) as e:
            raise ApiError(400, f"lever: {e}") from e
        with self.lock:
            s = self._need()
            pred = self._predict() or {}
            c = s.current
            alt = (pred.get("now") or {}).get("altitude_deg")
            entry: dict[str, Any] = {
                "planet": self.planet, "setup": self.setup, "altitude_deg": alt, "lever": lever_v,
                "residual_px": None if c is None else round(float(np.hypot(*c)), 2),
                "atmosphere_px": None if s.baseline is None
                else round(float(np.hypot(*s.baseline)), 2),
            }  # fmt: skip
            if body.get("practice"):  # the simulated camera: shown, never taught to the lever fit
                entry["practice"] = True
            else:
                log_setting(entry)
            self.saved = entry
        return self.state()

    def state(self) -> dict[str, Any]:
        with self.lock:
            if self.session is None:
                return {"open": False}
            st = self.session.state(self.arcsec_per_px)
            pred = self._predict()
            alt = ((pred or {}).get("now") or {}).get("altitude_deg")
            sug = suggest_lever(alt, self.setup) if isinstance(alt, (int, float)) else None
            return {
                "open": True, "planet": self.planet, "setup": self.setup, "frames": self.frames,
                **st, "prediction": pred, "suggested_lever": sug, "saved": self.saved,
            }  # fmt: skip


CTRL = Controller()


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if not path.startswith("/api/adc"):
        return None
    c = CTRL
    if method == "GET" and path == "/api/adc/state":
        return c.state()
    if method == "GET" and path == "/api/adc/predict":
        _, scale = _scale(q.get("setup"))
        try:
            return predict(q.get("planet") or "saturn", scale, q.get("time") or None)
        except (KeyError, ValueError) as e:
            raise ApiError(400, str(e)) from e
    if method != "POST":
        return None
    handlers: dict[str, Callable[[], Any]] = {
        "/api/adc/open": lambda: c.open(body),
        "/api/adc/close": c.close,
        "/api/adc/push": lambda: c.push(body),
        "/api/adc/baseline": c.baseline,
        "/api/adc/turned": lambda: c.turned(body),
        "/api/adc/reset": c.reset,
        "/api/adc/save": lambda: c.save(body),
    }
    h = handlers.get(path)
    return h() if h else None
