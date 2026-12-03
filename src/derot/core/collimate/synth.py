"""Synthetic defocused stars and a simulated telescope (tests, self-test, practice mode).

The simulator is feel-tuned, not ray-traced: screw turns tilt the primary, the tilt moves the
secondary's shadow inside the donut through a hidden rotation / mirror / gain (the things the
real-rig calibration has to discover), plus seeing jitter, blur and noise.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2
import numpy as np
from numpy.typing import NDArray

from derot.core.collimate.calibrate import SCREW_AZ_DEG


@dataclass
class DonutSpec:
    width: int = 640
    height: int = 480
    cx: float = 320.0
    cy: float = 240.0
    radius: float = 120.0
    obstruction: float = 0.35
    off_x: float = 0.0  # shadow offset, fraction of radius, image axes
    off_y: float = 0.0
    vanes: int = 4
    vane_width: float = 3.0  # px
    vane_angle_deg: float = 20.0
    blur: float = 1.6  # Gaussian sigma, px
    noise: float = 4.0  # sigma in counts (16-bit)
    peak: float = 30000.0  # ring brightness, counts
    background: float = 600.0
    brightness_tilt: float = 0.0  # ring brighter on the side the shadow moved to (coma-like)
    seed: int | None = 0


def render_donut(spec: DonutSpec) -> NDArray[np.uint16]:
    """A defocused star as a 16-bit mono frame (2x supersampled edges)."""
    ss = 2
    w, h = spec.width * ss, spec.height * ss
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    xx = (xx + 0.5) / ss - 0.5
    yy = (yy + 0.5) / ss - 0.5
    hx = spec.cx + spec.off_x * spec.radius
    hy = spec.cy + spec.off_y * spec.radius
    img = (np.hypot(xx - spec.cx, yy - spec.cy) <= spec.radius).astype(np.float32)
    img[np.hypot(xx - hx, yy - hy) <= spec.obstruction * spec.radius] = 0
    for k in range(spec.vanes):
        a = math.radians(spec.vane_angle_deg + 360.0 * k / spec.vanes)
        dx, dy = math.cos(a), math.sin(a)
        along = (xx - hx) * dx + (yy - hy) * dy
        across = np.abs(-(xx - hx) * dy + (yy - hy) * dx)
        img[(along > 0) & (across < spec.vane_width / 2)] = 0
    if spec.brightness_tilt and (spec.off_x or spec.off_y):
        ang = math.atan2(spec.off_y, spec.off_x)
        u = ((xx - spec.cx) * math.cos(ang) + (yy - spec.cy) * math.sin(ang)) / spec.radius
        img *= 1 + spec.brightness_tilt * u
    img = cv2.resize(img, (spec.width, spec.height), interpolation=cv2.INTER_AREA)
    if spec.blur > 0:
        img = cv2.GaussianBlur(img, (0, 0), spec.blur)
    rng = np.random.default_rng(spec.seed)
    out = spec.background + spec.peak * img + rng.normal(0, spec.noise, img.shape)
    return np.asarray(np.clip(out, 0, 65535), dtype=np.uint16)


@dataclass
class Rig:
    """A hidden telescope. ``turns`` are the total screw turns applied so far (+ = clockwise seen
    from behind); offset = gain * R(rotation) * F(mirror) * (initial tilt + sum turns_i * u_i)."""

    rotation_deg: float = 37.0
    mirrored: bool = False
    gain: float = 0.9  # shadow offset (fraction of R) per turn of tilt
    initial: tuple[float, float] = (0.11, -0.06)  # starting tilt, turns
    seeing: float = 0.012  # per-frame offset jitter (fraction of R)
    drift_px: float = 60.0  # star drift per turn of tilt
    spec: DonutSpec = field(default_factory=DonutSpec)
    turns: NDArray[np.float64] = field(default_factory=lambda: np.zeros(3))
    frame_no: int = 0
    seed: int = 1

    def tilt(self) -> NDArray[np.float64]:
        az = np.radians(SCREW_AZ_DEG)
        u = np.stack([np.cos(az), np.sin(az)])
        return np.asarray(self.initial) + u @ self.turns

    def true_offset(self) -> NDArray[np.float64]:
        t = self.tilt()
        if self.mirrored:
            t = np.array([t[0], -t[1]])
        a = math.radians(self.rotation_deg)
        rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
        o = self.gain * rot @ t
        m = float(np.hypot(*o))
        return o * (0.6 / m) if m > 0.6 else o

    def apply(self, turns: NDArray[np.float64] | list[float]) -> None:
        self.turns = self.turns + np.asarray(turns, dtype=float)

    def frame(self) -> NDArray[np.uint16]:
        rng = np.random.default_rng(self.seed * 100003 + self.frame_no)
        self.frame_no += 1
        o = self.true_offset() + rng.normal(0, self.seeing, 2)
        t = self.tilt()
        s = self.spec
        spec = DonutSpec(**{**s.__dict__})
        spec.off_x, spec.off_y = float(o[0]), float(o[1])
        spec.cx = s.cx + self.drift_px * t[0] + rng.normal(0, 1.5)
        spec.cy = s.cy - self.drift_px * t[1] + rng.normal(0, 1.5)
        spec.blur = s.blur * (1 + 0.3 * abs(rng.normal()))
        spec.seed = int(rng.integers(1 << 30))
        return render_donut(spec)


def random_rig(seed: int) -> Rig:
    rng = np.random.default_rng(seed)
    ang = rng.uniform(0, 2 * np.pi)
    mag = rng.uniform(0.08, 0.2)
    return Rig(
        rotation_deg=float(rng.uniform(0, 360)),
        mirrored=bool(rng.integers(2)),
        gain=float(rng.uniform(0.6, 1.4)),
        initial=(float(mag * np.cos(ang)), float(mag * np.sin(ang))),
        seed=seed,
    )
