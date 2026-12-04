"""ADC setup helper: measure the red-blue spread live, split it into the ADC's rotation error and
its prism-separation error, and say which way to turn (docs/design/adc.md).

Vectors are (x, y) in sensor pixels, y down, "blue minus red": where the blue image sits relative to
the red one. The atmosphere lifts blue more than red, so with the ADC at no correction this vector
points toward the zenith (whatever the camera's rotation). With the ADC set right it is ~0.
"""

from __future__ import annotations

import json
import math
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from derot.core.appdirs import support_dir

Vec = tuple[float, float]

# Sample position of R, G (mean of the two) and B inside a 2 x 2 Bayer cell, sensor px.
_CELL = {
    "RGGB": ((0.0, 0.0), (0.5, 0.5), (1.0, 1.0)),
    "BGGR": ((1.0, 1.0), (0.5, 0.5), (0.0, 0.0)),
    "GRBG": ((1.0, 0.0), (0.5, 0.5), (0.0, 1.0)),
    "GBRG": ((0.0, 1.0), (0.5, 0.5), (1.0, 0.0)),
}

WINDOW = 8  # readings in the running median
MIN_READINGS = 4  # before advice is given
TOL_FRACTION = 0.15  # done: residual <= 15 % of the atmosphere's dispersion ...
TOL_MIN_PX = 0.6  # ... or this many px, whichever is larger
TURN_NOISE_DEG = 1.5  # a turn that moved the axis less than this teaches nothing


def cells_rgb(raw: NDArray[Any], bayer: str) -> NDArray[np.float32]:
    """Bayer mosaic (H x W, any int type) -> half-size RGB 0..1 from the 2 x 2 cells."""
    pat = bayer.upper()
    if pat not in _CELL:
        raise ValueError(f"unknown Bayer pattern {bayer!r}")
    a = np.asarray(raw, dtype=np.float32)
    a = a / (65535.0 if raw.dtype == np.uint16 else 255.0)
    h, w = a.shape[0] // 2 * 2, a.shape[1] // 2 * 2
    a = a[:h, :w]
    q = {(0, 0): a[0::2, 0::2], (1, 0): a[0::2, 1::2], (0, 1): a[1::2, 0::2], (1, 1): a[1::2, 1::2]}
    (rx, ry), _, (bx, by) = _CELL[pat]
    r = q[(int(rx), int(ry))]
    b = q[(int(bx), int(by))]
    greens = [v for k, v in q.items() if k not in ((int(rx), int(ry)), (int(bx), int(by)))]
    g = 0.5 * (greens[0] + greens[1])
    return np.ascontiguousarray(np.dstack([r, g, b]), dtype=np.float32)


@dataclass
class Reading:
    ok: bool
    vec: Vec = (0.0, 0.0)  # blue minus red, sensor px
    reason: str = ""
    agree: bool = True
    time: float = 0.0


def measure_rgb(rgb: NDArray[Any], bin_px: float = 1.0, bayer: str | None = None) -> Reading:
    """Blue-minus-red shift of a planet in an RGB image. ``bin_px``: sensor px per image px;
    ``bayer``: the image came from Bayer cells of that pattern (removes the cells' R/B offset)."""
    from derot.core.postprocess.ops import planet_mask

    img = np.asarray(rgb, dtype=np.float32)
    if img.ndim != 3 or img.shape[2] != 3:
        return Reading(False, reason="needs a colour camera")
    lum = img.mean(axis=2)
    peak = float(np.percentile(lum, 99.9))
    if peak < 0.06:
        return Reading(False, reason="too dark: no planet in view")
    mask = planet_mask(img)
    frac = float((mask > 0.5).mean())
    if frac < 0.002:
        return Reading(False, reason="no planet in view")
    if frac > 0.6:
        return Reading(False, reason="the planet fills the frame: zoom out or use a larger ROI")
    d = rb_shift(img, mask)
    if d is None:
        return Reading(False, reason="red and blue do not match (clouds or a smeared frame?)")
    vx, vy = d[0] * bin_px, d[1] * bin_px
    if bayer:
        (orx, ory), _, (obx, oby) = _CELL[bayer.upper()]
        # a feature at sensor p shows in a channel's cell image at (p - o) / 2: undo that offset
        vx += obx - orx
        vy += oby - ory
    return Reading(True, (vx, vy), time=time.time())


def rb_shift(rgb: NDArray[Any], mask: NDArray[Any], iters: int = 6) -> Vec | None:
    """Shift (dx, dy) of blue relative to red, image px. Gauss-Newton on the whole planet box:
    B(x) ~ a R(x - d) + c, so the channels' different brightness does not matter. Uses every
    pixel near the planet (far less noisy than a phase-correlation peak: noise of 1 % of the
    signal moved that by up to 0.5 px)."""
    import cv2

    from derot.core.postprocess.ops import _planet_box

    box = _planet_box(np.dstack([rgb, mask]), mask)
    r = cv2.GaussianBlur(np.ascontiguousarray(box[..., 0], dtype=np.float32), (0, 0), 1.0)
    b = cv2.GaussianBlur(np.ascontiguousarray(box[..., 2], dtype=np.float32), (0, 0), 1.0)
    h, w = r.shape
    if h < 12 or w < 12:
        return None
    m = 6  # ignore the border (shifted-in pixels)
    # Fourier shift (exact for a band-limited image; cv2.remap's cubic kernel biased the result
    # toward half-pixel shifts by up to 0.05 px). The box's edge is sky, so wrap-around is harmless.
    fr = np.fft.rfft2(r - float(np.median(r)))
    ky = np.fft.fftfreq(h)[:, None]
    kx = np.fft.rfftfreq(w)[None, :]
    dx = dy = 0.0
    for _ in range(iters):
        ph = np.exp(-2j * np.pi * (kx * dx + ky * dy))
        rs = np.fft.irfft2(fr * ph, s=(h, w)).astype(np.float32)
        grads: list[NDArray[np.float32]] = list(np.gradient(rs))
        gy, gx = grads[0], grads[1]
        sl = (slice(m, h - m), slice(m, w - m))
        rr, bb, gxx, gyy = rs[sl].ravel(), b[sl].ravel(), gx[sl].ravel(), gy[sl].ravel()
        # B ~ a*(rs - gx*ddx - gy*ddy) + c   (shift right by ddx moves rs by -gx*ddx)
        A = np.stack([rr, np.ones_like(rr), -gxx, -gyy], axis=1).astype(np.float64)
        sol, *_ = np.linalg.lstsq(A, bb.astype(np.float64), rcond=None)
        a = sol[0]
        if not np.isfinite(sol).all() or a <= 1e-6:
            return None
        ddx, ddy = sol[2] / a, sol[3] / a
        dx += float(ddx)
        dy += float(ddy)
        if abs(dx) > w / 4 or abs(dy) > h / 4:
            return None
        if math.hypot(ddx, ddy) < 1e-3:
            break
    return dx, dy


def measure_bayer(raw: NDArray[Any], bayer: str, step: int = 1) -> Reading:
    """Raw mosaic (possibly every ``step``-th 2 x 2 cell) -> blue-minus-red in sensor px."""
    rgb = cells_rgb(raw, bayer)
    return measure_rgb(rgb, 2.0 * step, bayer)


def _norm(v: Vec) -> float:
    return math.hypot(v[0], v[1])


def _median(vs: list[Vec]) -> Vec:
    return (float(np.median([v[0] for v in vs])), float(np.median([v[1] for v in vs])))


@dataclass
class AdcSession:
    """One ADC setup at the telescope. Record a baseline with the ADC at no correction, then
    follow the advice: rotate the ADC body until its correction lies along the baseline, then
    change the prism separation until the residual is gone."""

    window: int = WINDOW
    readings: deque[Vec] = field(default_factory=deque)
    last_reason: str = ""
    baseline: Vec | None = None
    cw_effect: int | None = None  # +1: turning clockwise raises the axis error
    pending: tuple[str, float] | None = None  # (direction, axis error before the turn)
    turns: int = 0
    started: float = field(default_factory=time.time)
    done_once: bool = False

    def add(self, r: Reading) -> None:
        if not r.ok:
            self.last_reason = r.reason
            return
        self.last_reason = ""
        self.readings.append(r.vec)
        while len(self.readings) > self.window:
            self.readings.popleft()
        if self.pending is not None and len(self.readings) >= MIN_READINGS:
            self._learn_turn()

    @property
    def current(self) -> Vec | None:
        if len(self.readings) < MIN_READINGS:
            return None
        return _median(list(self.readings))

    def scatter(self) -> float | None:
        """Typical distance of a reading from the median (seeing noise), px."""
        c = self.current
        if c is None:
            return None
        return float(np.median([_norm((v[0] - c[0], v[1] - c[1])) for v in self.readings]))

    def record_baseline(self) -> Vec:
        c = self.current
        if c is None:
            raise ValueError("not enough readings yet: keep the planet in view a few seconds")
        self.baseline = c
        self.cw_effect = None
        self.done_once = False
        return c

    def parts(self, v: Vec) -> tuple[float, float]:
        """(along, across) of a residual relative to the baseline axis: along > 0 = the ADC
        corrects too little, across = the ADC's axis is off."""
        assert self.baseline is not None
        a = self.baseline
        n = max(_norm(a), 1e-9)
        ux, uy = a[0] / n, a[1] / n
        return v[0] * ux + v[1] * uy, -v[0] * uy + v[1] * ux

    def axis_error(self, v: Vec) -> float | None:
        """Angle (deg, -180..180) from the atmosphere's axis to what the ADC corrects now, or
        None while the ADC corrects too little to have a direction."""
        assert self.baseline is not None
        a = self.baseline
        corr = (a[0] - v[0], a[1] - v[1])
        if _norm(corr) < 0.25 * _norm(a):
            return None
        ang = math.degrees(math.atan2(corr[1], corr[0]) - math.atan2(a[1], a[0]))
        return (ang + 180.0) % 360.0 - 180.0

    def turned(self, direction: str) -> None:
        """The person turned the ADC body (cw / ccw seen from behind the camera). Its effect on
        the axis error is read from the next readings and teaches which way reduces it."""
        if direction not in ("cw", "ccw"):
            raise ValueError("direction must be cw or ccw")
        before = self.current
        self.turns += 1
        if self.baseline is None or before is None:
            return
        err = self.axis_error(before)
        if err is None:
            return
        self.pending = (direction, err)
        self.readings.clear()

    def _learn_turn(self) -> None:
        assert self.pending is not None and self.baseline is not None
        direction, e0 = self.pending
        self.pending = None
        c = self.current
        e1 = None if c is None else self.axis_error(c)
        if e1 is None:
            return
        d = (e1 - e0 + 180.0) % 360.0 - 180.0
        if abs(d) < TURN_NOISE_DEG:
            return
        effect = 1 if d > 0 else -1
        self.cw_effect = effect if direction == "cw" else -effect

    def tolerance(self) -> float:
        a = _norm(self.baseline) if self.baseline else 0.0
        return max(TOL_FRACTION * a, TOL_MIN_PX)

    def advice(self) -> dict[str, Any]:
        c = self.current
        out: dict[str, Any] = {"phase": "wait", "rotate": None, "separate": None}
        if c is None:
            if self.last_reason:
                out["phase"] = "no-planet"
                out["text"] = self.last_reason
            else:
                out["text"] = (
                    "Measuring after the turn..."
                    if self.pending
                    else "Reading the colour fringe..."
                )
            return out
        if self.baseline is None:
            out["phase"] = "baseline"
            out["text"] = (
                "Set the ADC to no correction (prisms cancelling: levers together / at zero), "
                "wait for the arrow to settle, then press Record baseline."
            )
            return out
        a = self.baseline
        an = _norm(a)
        tol = self.tolerance()
        if an < TOL_MIN_PX:
            out["phase"] = "done"
            out["text"] = (
                f"The atmosphere's spread is only {an:.1f} px here: the ADC is not needed at this "
                "altitude and sampling. Leave it at no correction."
            )
            return out
        along, across = self.parts(c)
        res = _norm(c)
        err = self.axis_error(c)
        out.update({
            "along_px": along, "across_px": across, "residual_px": res, "tolerance_px": tol,
            "correction_pct": 100.0 * (an - along) / an, "axis_error_deg": err,
        })  # fmt: skip
        if res <= tol:
            self.done_once = True
            out["phase"] = "done"
            out["text"] = f"Done: red and blue within {res:.1f} px. Lock the ADC."
            return out
        if self.pending is not None:
            out["text"] = "Measuring after the turn..."
            return out
        if err is None:
            out["phase"] = "open"
            out["separate"] = "open"
            out["text"] = (
                "Open the prisms a little (about a third of the way) so the ADC starts to "
                "correct; then the helper can tell its axis."
            )
            return out
        # off axis: the across part is too big, or the ADC pushes the wrong way (> 45 deg)
        if abs(across) > 0.7 * tol or abs(err) > 45.0:
            out["phase"] = "rotate"
            if self.cw_effect is None:
                out["text"] = (
                    f"The ADC's axis is {abs(err):.0f}° off. Turn the ADC body a few degrees "
                    "either way, then press the button for the way you turned it."
                )
            else:
                # turning cw changes the error by cw_effect x the turn: go against the error
                way = "ccw" if (err > 0) == (self.cw_effect > 0) else "cw"
                out["rotate"] = way
                word = "clockwise" if way == "cw" else "counter-clockwise"
                out["text"] = (
                    f"Turn the ADC body {word} about {abs(err):.0f}° (seen from behind the camera)."
                )
            return out
        out["phase"] = "separate"
        if along > 0:
            out["separate"] = "open"
            out["text"] = f"Under-corrected by {along:.1f} px: open the prisms a little more."
        else:
            out["separate"] = "close"
            out["text"] = f"Over-corrected by {-along:.1f} px: close the prisms a little."
        return out

    def state(self, arcsec_per_px: float | None = None) -> dict[str, Any]:
        c = self.current
        sc = self.scatter()
        st: dict[str, Any] = {
            "readings": len(self.readings),
            "current": None if c is None else {"x": c[0], "y": c[1], "px": _norm(c)},
            "trail": [{"x": v[0], "y": v[1]} for v in self.readings],
            "scatter_px": sc,
            "baseline": None if self.baseline is None else {
                "x": self.baseline[0], "y": self.baseline[1], "px": _norm(self.baseline),
            },
            "cw_learned": self.cw_effect is not None,
            "turns": self.turns,
            "advice": self.advice(),
        }  # fmt: skip
        if arcsec_per_px:
            st["arcsec_per_px"] = arcsec_per_px
            if c is not None:
                st["current"]["arcsec"] = _norm(c) * arcsec_per_px
            if self.baseline is not None:
                st["baseline"]["arcsec"] = _norm(self.baseline) * arcsec_per_px
        return st


# --- prediction -------------------------------------------------------------------------------


def predict(
    planet: str, arcsec_per_px: float | None, when: Any = None, hours: float = 10.0,
    step_min: float = 30.0,
) -> dict[str, Any]:  # fmt: skip
    """Altitude and the atmosphere's R-B spread for a planet now and over the next hours
    (needs the observing site)."""
    from astropy.time import Time, TimeDelta

    from derot.core.analysis.context import alt_az
    from derot.core.config import default_site
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.geometry import planet_geometry
    from derot.core.equipment import dispersion_arcsec

    site = default_site()
    p = (
        Planet(planet.lower())
        if planet.lower() in {x.value for x in Planet}
        else Planet[planet.upper()]
    )
    t0 = Time(when) if when is not None else Time.now()
    out: dict[str, Any] = {"planet": p.value, "site": site is not None, "time": t0.isot[:16] + "Z"}
    if site is None:
        out["text"] = "Set the observing site (Settings → Site) for the predicted dispersion."
        return out

    def at(t: Time) -> dict[str, Any]:
        g = planet_geometry(p, t, site)
        alt = alt_az(g.ra_deg, g.dec_deg, t, site)[0]
        row: dict[str, Any] = {"time": t.isot[:16] + "Z", "altitude_deg": round(alt, 1)}
        if alt > 0:
            d = dispersion_arcsec(alt, elevation_m=site.elevation_m)
            row["dispersion_arcsec"] = round(d, 2)
            if arcsec_per_px:
                row["dispersion_px"] = round(d / arcsec_per_px, 1)
        return row

    now = at(t0)
    out["now"] = now
    n = int(hours * 60 / step_min) + 1
    out["night"] = [at(t0 + TimeDelta(i * step_min * 60, format="sec")) for i in range(n)]
    if now["altitude_deg"] <= 0:
        out["text"] = f"{p.value.title()} is below the horizon now."
    elif "dispersion_px" in now:
        px = now["dispersion_px"]
        worth = "an ADC helps" if px >= 1.0 else "below a pixel: an ADC adds little"
        out["text"] = (
            f"{p.value.title()} at {now['altitude_deg']:.0f}°: red-blue spread "
            f'{now["dispersion_arcsec"]:.2f}" = {px:.1f} px ({worth}).'
        )
    else:
        out["text"] = (
            f"{p.value.title()} at {now['altitude_deg']:.0f}°: red-blue spread "
            f'{now["dispersion_arcsec"]:.2f}".'
        )
    return out


# --- lever log --------------------------------------------------------------------------------


def log_path() -> Path:
    return support_dir() / "adc-settings.jsonl"


def log_setting(entry: dict[str, Any], path: Path | None = None) -> Path:
    p = path or log_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    row = {"time": datetime.now(UTC).isoformat(timespec="seconds"), **entry}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")
    return p


def read_log(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or log_path()
    if not p.is_file():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def suggest_lever(
    altitude_deg: float, setup: str | None = None, path: Path | None = None
) -> dict[str, Any] | None:
    """Lever value for this altitude from your own history: a straight line of lever vs tan z
    (two or more altitudes), or through zero from a single setting (the needed correction grows
    with tan z; lever 0 = no correction)."""
    pts = [
        (math.tan(math.radians(90.0 - float(r["altitude_deg"]))), float(r["lever"]))
        for r in read_log(path)
        if r.get("lever") is not None and r.get("altitude_deg") is not None
        and 3.0 < float(r["altitude_deg"]) < 89.0 and (setup is None or r.get("setup") == setup)
    ]  # fmt: skip
    if not pts or altitude_deg <= 3.0:
        return None
    tz = math.tan(math.radians(90.0 - altitude_deg))
    xs = np.array([p[0] for p in pts])
    ys = np.array([p[1] for p in pts])
    if len(pts) >= 2 and float(np.ptp(xs)) > 0.05:
        k, c = np.polyfit(xs, ys, 1)
        how = f"line through {len(pts)} settings"
    else:
        k, c = float(np.sum(xs * ys) / np.sum(xs * xs)), 0.0
        how = f"scaled from {len(pts)} setting{'s' if len(pts) > 1 else ''}"
    return {"lever": round(float(k * tz + c), 1), "from": how, "settings": len(pts)}
