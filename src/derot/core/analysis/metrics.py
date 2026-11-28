"""Image metrics of one planetary stack: sharpness, signal-to-noise, brightness, clipping.

Sharpness combines two independent signs of a sharp image, each made independent of exposure
by dividing by the disc brightness:
* detail: the standard deviation of a Laplacian (of a lightly smoothed image) inside the disc,
  away from the limb (and Saturn's ring band), with the same measure on the sky removed, so
  pixel noise does not count as detail;
* limb contrast: the steepest radial brightness gradient across the limb (per pixel), median
  over directions - seeing blurs the limb as much as the detail.
The absolute sharpness is their geometric mean (no weights to tune); a session normalises it
to 0-100. The absolute value is stored so sessions can be compared later.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from derot.core.ephem.bodies import Planet
from derot.core.measure.model import Measurement


@dataclass
class Disc:
    """Where the planet is: from the measurement, or a quick estimate."""

    cx: float
    cy: float
    r_px: float  # equatorial radius
    flattening: float
    axis_deg: float  # screen angle of the north pole, CCW from image-up
    source: str  # "measurement" | "quick"
    target: Planet | None = None


def disc_from_measurement(m: Measurement) -> Disc:
    return Disc(
        m.center_x,
        m.center_y,
        m.eq_radius_px,
        m.apparent_flattening,
        m.axis_angle_deg,
        "measurement",
        m.target,
    )


def luminance(data: NDArray[Any]) -> NDArray[np.float32]:
    a = data.astype(np.float32)
    return a.mean(axis=2) if a.ndim == 3 else a


def quick_disc(data: NDArray[Any], planet: Planet | None, flattening: float = 0.0) -> Disc:
    """Threshold + largest blob: centre and radius in a few milliseconds (no limb fit)."""
    lum = luminance(data)
    small = cv2.GaussianBlur(lum, (0, 0), 2.0)
    lo, hi = float(np.percentile(small, 5)), float(np.percentile(small, 99.8))
    mask = (small > lo + 0.25 * (hi - lo)).astype(np.uint8)
    n, _lab, stats, cents = cv2.connectedComponentsWithStats(mask)
    if n <= 1:
        h, w = lum.shape
        return Disc(w / 2, h / 2, min(w, h) / 4, flattening, 0.0, "quick", planet)
    k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, bw, bh, area = stats[k]
    if planet is Planet.SATURN:  # the rings widen the blob: the globe's height is the measure
        r = bh / 2.0 / max(1.0 - flattening, 0.5)
        cx, cy = x + bw / 2.0, y + bh / 2.0
    else:
        r = math.sqrt(area / math.pi)
        cx, cy = float(cents[k][0]), float(cents[k][1])
    return Disc(float(cx), float(cy), float(r), flattening, 0.0, "quick", planet)


def _norm_radius(shape: tuple[int, int], d: Disc) -> tuple[NDArray[np.float64], Any, Any]:
    h, w = shape
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float64)
    dx, dy = xs - d.cx, -(ys - d.cy)
    a = math.radians(d.axis_deg)  # rotate so +v is the planet's north
    u = dx * math.cos(a) + dy * math.sin(a)
    v = -dx * math.sin(a) + dy * math.cos(a)
    v_eq = v / max(1.0 - d.flattening, 0.5)
    return np.hypot(u, v_eq) / max(d.r_px, 1.0), u / max(d.r_px, 1.0), v / max(d.r_px, 1.0)


@dataclass
class ImageMetrics:
    sharpness_abs: float
    detail: float
    limb_contrast: float
    snr: float
    mean_brightness: float  # disc mean, 0..1 of the full range
    clipped_pct: float  # pixels at the top of the range (any channel), % of the disc
    disc_px: float  # equatorial diameter in pixels


def sharpness_parts(data: NDArray[Any], d: Disc) -> tuple[float, float]:
    """(detail, limb contrast), both relative to the disc brightness."""
    lum = luminance(data)
    rr, _u, v = _norm_radius(lum.shape, d)
    inner = rr < 0.8
    if d.target is Planet.SATURN:
        inner &= np.abs(v) > 0.30  # skip the band where the rings cross the globe
    sky = rr > (2.6 if d.target is Planet.SATURN else 1.4)
    if inner.sum() < 30:
        return 0.0, 0.0
    level = float(np.median(lum[inner]))
    if level <= 0:
        return 0.0, 0.0
    lap = cv2.Laplacian(cv2.GaussianBlur(lum, (0, 0), 1.0), cv2.CV_32F, ksize=3)
    det_var = float(np.var(lap[inner]))
    noise_var = float(np.var(lap[sky])) if sky.sum() > 200 else 0.0
    detail = math.sqrt(max(det_var - noise_var, 0.0)) / level
    # limb: radial gradient sampled on rays where the limb is not hidden by Saturn's rings
    gy, gx = np.gradient(cv2.GaussianBlur(lum, (0, 0), 0.7))
    angles = np.linspace(0, 2 * math.pi, 72, endpoint=False)
    if d.target is Planet.SATURN:
        angles = angles[np.abs(np.sin(angles)) > 0.6]
    steps = np.linspace(0.85, 1.15, 31)
    a = math.radians(d.axis_deg)
    best = []
    h, w = lum.shape
    for t in angles:
        ue, ve = math.cos(t), math.sin(t) * (1 - d.flattening)
        dxs = (ue * math.cos(a) - ve * math.sin(a)) * d.r_px * steps
        dys = -(ue * math.sin(a) + ve * math.cos(a)) * d.r_px * steps
        xs, ys = d.cx + dxs, d.cy + dys
        ok = (xs > 1) & (ys > 1) & (xs < w - 2) & (ys < h - 2)
        if ok.sum() < 10:
            continue
        xi, yi = np.round(xs[ok]).astype(int), np.round(ys[ok]).astype(int)
        nx, ny = dxs[ok], dys[ok]
        nn = np.hypot(nx, ny) + 1e-9
        radial = -(gx[yi, xi] * nx + gy[yi, xi] * ny) / nn  # brightness drop going outwards
        best.append(float(radial.max()))
    limb = float(np.median(best)) / level if best else 0.0
    return detail, max(limb, 0.0)


def signal_noise(data: NDArray[Any], d: Disc) -> tuple[float, float, float]:
    """(SNR, mean brightness 0..1, clipped % of the disc)."""
    top = 255.0 if data.dtype == np.uint8 else (65535.0 if data.dtype == np.uint16 else 1.0)
    lum = luminance(data)
    rr, _u, _v = _norm_radius(lum.shape, d)
    inner = rr < 0.8
    disc = rr < 1.0
    sky = rr > (2.6 if d.target is Planet.SATURN else 1.4)
    if inner.sum() < 30:
        return 0.0, 0.0, 0.0
    signal = float(np.median(lum[inner]))
    if sky.sum() > 200:
        s = lum[sky]
        hp = s - float(np.median(s))
        noise = float(1.4826 * np.median(np.abs(hp)))
        bg = float(np.median(s))
    else:
        noise, bg = 0.0, 0.0
    if noise <= 0:  # perfectly black sky (stacker clipping): use the disc's pixel-scale noise
        fine = lum - cv2.GaussianBlur(lum, (0, 0), 1.0)
        noise = float(1.4826 * np.median(np.abs(fine[inner]))) or 1e-6
    snr = (signal - bg) / noise
    chans = data.reshape(*data.shape[:2], -1)
    clipped = (chans >= top * 0.999).any(axis=2)
    clipped_pct = 100.0 * float(clipped[disc].mean()) if disc.any() else 0.0
    return float(snr), float(np.mean(lum[disc]) / top), clipped_pct


def image_metrics(sharp_data: NDArray[Any], raw_data: NDArray[Any], d: Disc) -> ImageMetrics:
    """Sharpness from the sharpened twin, signal/noise from the raw stack (same crop)."""
    detail, limb = sharpness_parts(sharp_data, d)
    snr, mean_b, clipped = signal_noise(raw_data, d)
    return ImageMetrics(
        sharpness_abs=math.sqrt(detail * limb),
        detail=detail,
        limb_contrast=limb,
        snr=snr,
        mean_brightness=mean_b,
        clipped_pct=clipped,
        disc_px=2.0 * d.r_px,
    )
