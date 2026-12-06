"""Planet maps (Phase 10a): a night's measured stacks unrolled into a cylindrical map and polar
views.

Every map pixel is a planetographic latitude and a longitude in the chosen system; the exact
orthographic geometry of derotation (core/derotate/project.py) finds where each stack saw that
surface point. Samples are flattened for limb darkening (Minnaert, I = I0 mu0^k mu^(k-1), k fitted
per stack), weighted by quality and by how squarely the point was seen and lit, matched in
brightness to the stacks already placed, and blended. Hidden points never count: the far side,
the night side (phase), moons and their shadows, Saturn's rings in front of the globe and the
rings' shadow on it. Polar views are resampled from the cylindrical map (azimuthal equidistant,
seen from above the pole).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.derotate.engine import _moon_mask, default_derotation_system, fit_limb_darkening
from derot.core.derotate.project import (
    body_to_pixels,
    frame_geometry,
    lonlat_to_body,
    pixels_to_body,
)
from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.ephem.geometry import _context, planet_geometry
from derot.core.ephem.rings import saturn_rings
from derot.core.ephem.rotation import LongitudeSystem
from derot.core.measure.model import Measurement

Arr = NDArray[np.float64]


@dataclass
class MapOptions:
    system: LongitudeSystem | None = None
    res_deg: float = 0.25  # map pixel size (degrees)
    lat_limit: float = 90.0  # cylindrical map spans -lat_limit..+lat_limit
    lon_increasing: str = "left"  # "left": as on the disc (north up, east left); "right"
    feather: tuple[float, float] = (0.12, 0.45)  # mu (and mu0) range over which a stack fades in
    weight_power: float = 2.0  # extra weight for points seen face-on: mu ** p
    moon_mask_px: float = 4.0
    min_weight: float = 0.02  # below this summed weight a map pixel counts as not seen
    match_brightness: bool = True


@dataclass
class MapFrame:
    data: NDArray[Any]  # H x W or H x W x 3 (linear, any scale)
    meas: Measurement
    name: str = ""


@dataclass
class PlanetMap:
    image: NDArray[np.float32]  # cylindrical, H x W (x C), same scale as the inputs
    coverage: NDArray[np.float32]  # summed weight per map pixel
    lon: Arr  # longitude of each column centre (degrees, system longitude)
    lat: Arr  # planetographic latitude of each row centre (degrees, north at the top)
    system: str
    planet: Planet
    log: dict[str, Any] = field(default_factory=dict)

    @property
    def seen(self) -> NDArray[np.bool_]:
        out: NDArray[np.bool_] = self.coverage > 0
        return out


def graphic_to_centric(lat_g: Any, k: float) -> Arr:
    """Planetographic -> planetocentric latitude (degrees); k = polar / equatorial radius."""
    out: Arr = np.degrees(np.arctan(k * k * np.tan(np.radians(np.asarray(lat_g, dtype=float)))))
    return out


def map_grid(opts: MapOptions) -> tuple[Arr, Arr]:
    """Column longitudes and row latitudes (pixel centres) of the cylindrical map."""
    n_lon = max(8, round(360.0 / opts.res_deg))
    n_lat = max(4, round(2 * opts.lat_limit / opts.res_deg))
    step = 360.0 / n_lon
    cols: Arr = (np.arange(n_lon, dtype=np.float64) + 0.5) * step
    lon: Arr = 360.0 - cols if opts.lon_increasing == "left" else cols
    rows = np.arange(n_lat, dtype=np.float64) + 0.5
    lat: Arr = opts.lat_limit - rows * (2 * opts.lat_limit / n_lat)
    return lon, lat


def _sun_body(meas: Measurement, body: Arr) -> Arr:
    ctx = _context(meas.target, meas.time, None)
    s = np.asarray(ctx.sun_from_planet_km, dtype=float)
    out: Arr = body @ (s / np.linalg.norm(s))
    return out


def _mu0(b: Arr, sun: Arr, k: float) -> Arr:
    """Cosine of the incidence angle (Sun height above the local surface)."""
    nrm = b * np.array([1.0, 1.0, 1.0 / (k * k)])
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-300
    out: Arr = nrm @ sun
    return out


def _ring_shadow(b: Arr, sun: Arr, time: Time) -> NDArray[np.bool_]:
    """Saturn: surface points whose Sun ray crosses the ring plane inside the rings."""
    rg = saturn_rings(planet_geometry(Planet.SATURN, time))
    inner, outer = rg.edges[0].semi_major_radii, rg.edges[-1].semi_major_radii
    if abs(sun[2]) < 1e-9:
        return np.zeros(len(b), bool)
    t = -b[:, 2] / sun[2]
    q = b + np.outer(t, sun)
    rho = np.hypot(q[:, 0], q[:, 1])
    out: NDArray[np.bool_] = (t > 0) & (rho > inner) & (rho < outer)
    return out


def _rings_in_front(b: Arr, toward_obs: Arr, time: Time) -> NDArray[np.bool_]:
    """Saturn: surface points hidden behind the rings (line of sight crosses the ring plane
    inside the rings before reaching the observer)."""
    rg = saturn_rings(planet_geometry(Planet.SATURN, time))
    inner, outer = rg.edges[0].semi_major_radii, rg.edges[-1].semi_major_radii
    d = toward_obs
    if abs(d[2]) < 1e-9:
        return np.zeros(len(b), bool)
    t = -b[:, 2] / d[2]
    q = b + np.outer(t, d)
    rho = np.hypot(q[:, 0], q[:, 1])
    out: NDArray[np.bool_] = (t > 0) & (rho > inner - 0.02) & (rho < outer + 0.02)
    return out


def _smooth(x: Arr, a: float, b: float) -> Arr:
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    out: Arr = t * t * (3 - 2 * t)
    return out


def _fit_k(data: NDArray[Any], meas: Measurement, system: LongitudeSystem) -> NDArray[np.float64]:
    """Limb-darkening exponent of one stack per colour channel, from its own disc (the limb
    darkens differently in red and blue: one k from the brightness left blue rims on the map)."""
    h, w = data.shape[:2]
    step = max(1, int(min(h, w) / 300))
    ys, xs = np.mgrid[0:h:step, 0:w:step].astype(float)
    fg = frame_geometry(meas, system)
    _b, on, mu = pixels_to_body(fg, xs.ravel(), ys.ravel())
    sub = data[::step, ::step].astype(np.float64)
    chans = [sub] if sub.ndim == 2 else [sub[..., c] for c in range(sub.shape[2])]
    # fit_limb_darkening gives p in I ~ mu**p; at the small phase of a stack (mu0 ~ mu) Minnaert's
    # I = I0 mu0^k mu^(k-1) is mu^(2k-1), so k = (p + 1) / 2
    ks = [(fit_limb_darkening(ch.ravel()[on], mu[on]) + 1.0) / 2.0 for ch in chans]
    return np.array(ks, dtype=np.float64)


def build_map(
    frames: list[MapFrame],
    opts: MapOptions | None = None,
    progress: Callable[[str], None] | None = None,
) -> PlanetMap:
    """Cylindrical map of the planet from measured stacks (any number, same planet)."""
    if not frames:
        raise ValueError("no stacks to map")
    opts = opts or MapOptions()
    planet = frames[0].meas.target
    if any(f.meas.target is not planet for f in frames):
        raise ValueError("all stacks must show the same planet")
    system = opts.system or default_derotation_system(planet)
    data = PLANETS[planet]
    k_shape = data.polar_radius_km / data.equatorial_radius_km
    lon, lat_g = map_grid(opts)
    lon2, lat2 = np.meshgrid(lon, lat_g)
    b = lonlat_to_body(
        lon2.ravel(), graphic_to_centric(lat2.ravel(), k_shape), k_shape, data.east_positive
    )
    hh, ww = lat2.shape
    channels = 1 if frames[0].data.ndim == 2 else frames[0].data.shape[2]
    acc = np.zeros((hh * ww, channels))
    wsum = np.zeros(hh * ww)
    log_frames: list[dict[str, Any]] = []
    # best stacks first: the brightness reference is the best one
    order = sorted(range(len(frames)), key=lambda i: -(frames[i].meas.quality or 0.0))
    for n, i in enumerate(order):
        f = frames[i]
        if progress:
            progress(f"[{n + 1}/{len(frames)}] {f.name or f.meas.image}")
        fh, fw = f.data.shape[:2]
        fg = frame_geometry(f.meas, system)
        px, py, mu = body_to_pixels(fg, b)
        toward = fg.body @ fg.toward_obs
        sun = _sun_body(f.meas, fg.body)
        mu0 = _mu0(b, sun, k_shape)
        inside = (px > 1) & (py > 1) & (px < fw - 2) & (py < fh - 2)
        vis = (mu > 0) & (mu0 > 0) & inside
        if planet is Planet.SATURN:
            vis &= ~_rings_in_front(b, toward, f.meas.time) & ~_ring_shadow(b, sun, f.meas.time)
        moons = _moon_mask(f.meas, (fh, fw), opts.moon_mask_px)
        mapx = np.where(vis, px, -10.0).astype(np.float32).reshape(hh, ww)
        mapy = np.where(vis, py, -10.0).astype(np.float32).reshape(hh, ww)
        if moons.any():
            hit = cv2.remap(moons.astype(np.float32), mapx, mapy, cv2.INTER_LINEAR, borderValue=0)
            vis &= hit.ravel() < 0.25
        src = f.data.astype(np.float32)
        vals = cv2.remap(
            src, mapx, mapy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=0
        )
        vals = np.asarray(vals, dtype=np.float64).reshape(hh * ww, -1)
        k_ld = _fit_k(f.data, f.meas, system)
        mu_c, mu0_c = np.clip(mu, 0.12, 1.0), np.clip(mu0, 0.12, 1.0)
        k_ch = np.resize(k_ld, channels)  # one k per channel (a grey stack: the same k)
        vals /= mu0_c[:, None] ** k_ch * mu_c[:, None] ** (k_ch - 1.0)  # Minnaert: flat disc
        base = f.meas.fit.get("weight")
        q = float(
            base if base is not None else (f.meas.quality if f.meas.quality is not None else 0.7)
        )
        weight = (
            q
            * _smooth(mu, *opts.feather)
            * _smooth(mu0, *opts.feather)
            * np.clip(mu, 0, 1) ** opts.weight_power
        )
        weight = np.where(vis, weight, 0.0)
        gain = np.ones(channels)
        if opts.match_brightness:
            overlap = (weight > 0.05) & (wsum > 0.05)
            if overlap.sum() > 200:
                mosaic = acc[overlap] / wsum[overlap, None]
                for c in range(channels):
                    den = float(np.median(vals[overlap, c]))
                    if den > 0:
                        gain[c] = float(np.median(mosaic[:, c])) / den
        acc += weight[:, None] * vals * gain
        wsum += weight
        seen_lon = lon2.ravel()[weight > 0.05]
        log_frames.append(
            {
                "image": f.name or f.meas.image,
                "time": str(f.meas.time.utc.isot),
                "quality": f.meas.quality,
                "limb_darkening_k": round(float(np.mean(k_ld)), 3),
                "limb_darkening_k_channels": [round(float(x), 3) for x in k_ld],
                "gain": [round(g, 4) for g in gain],
                "seen_pct": round(100 * float((weight > 0.05).mean()), 1),
                "lon_range": _lon_span(seen_lon),
            }
        )
    img = np.where(wsum[:, None] > opts.min_weight, acc / np.maximum(wsum, 1e-12)[:, None], 0.0)
    img = img.reshape(hh, ww, channels).astype(np.float32)
    if channels == 1:
        img = img[..., 0]
    cov = np.where(wsum > opts.min_weight, wsum, 0.0).reshape(hh, ww).astype(np.float32)
    seen_cols = (cov > 0).any(axis=0)
    log = {
        "planet": planet.value,
        "system": system.name,
        "res_deg": opts.res_deg,
        "lon_increasing": opts.lon_increasing,
        "latitude": "planetographic",
        "frames": sorted(log_frames, key=lambda d: str(d["time"])),
        "longitude_covered_pct": round(100 * float(seen_cols.mean()), 1),
    }
    return PlanetMap(img, cov, lon, lat_g, system.name, planet, log)


def _lon_span(lons: Arr) -> list[float] | None:
    """Smallest longitude interval [a, b] (degrees, may wrap past 360) holding all points."""
    if lons.size == 0:
        return None
    s = np.sort(np.unique(np.round(lons % 360.0, 2)))
    if s.size == 1:
        return [float(s[0]), float(s[0])]
    gaps = np.diff(np.concatenate([s, [s[0] + 360.0]]))
    j = int(np.argmax(gaps))
    start, end = s[(j + 1) % s.size], s[j]
    return [float(start), float(end if end >= start else end + 360.0)]


def polar_view(
    m: PlanetMap, pole: str = "north", size: int | None = None, edge_lat: float = 0.0
) -> NDArray[np.float32]:
    """Azimuthal equidistant view of one pole, seen from above it, out to ``edge_lat``
    (planetographic, toward the equator). Resampled from the cylindrical map; unseen = 0."""
    size = size or len(m.lat)
    c = (size - 1) / 2.0
    ys, xs = np.mgrid[0:size, 0:size].astype(float)
    dx, dy = (xs - c) / c, (ys - c) / c
    r = np.hypot(dx, dy)
    sign = 1.0 if pole == "north" else -1.0
    lat = sign * (90.0 - r * (90.0 - abs(edge_lat)))
    # seen from above the pole: east longitude counter-clockwise (north) / clockwise (south);
    # longitude 0 at the bottom of both views
    ang = np.degrees(np.arctan2(dx, dy))  # 0 = down, increasing counter-clockwise
    east_ccw = ang if pole == "north" else -ang
    east_positive = PLANETS[m.planet].east_positive
    lon = (east_ccw if east_positive else -east_ccw) % 360.0
    # map coordinates -> pixel columns / rows of the cylindrical map
    n_lon, n_lat = len(m.lon), len(m.lat)
    step = 360.0 / n_lon
    col = ((360.0 - lon) if (m.lon[0] > m.lon[-1]) else lon) / step - 0.5
    lat_top = float(m.lat[0] + (m.lat[0] - m.lat[1]) / 2)
    row = (lat_top - lat) / ((2 * lat_top) / n_lat) - 0.5
    outside = r > 1.0
    src = m.image if m.image.ndim == 3 else m.image[..., None]
    # wrap in longitude: pad one column each side
    pad = np.concatenate([src[:, -1:], src, src[:, :1]], axis=1)
    covp = np.concatenate([m.coverage[:, -1:], m.coverage, m.coverage[:, :1]], axis=1)
    mx = (col % n_lon + 1).astype(np.float32)
    my = row.astype(np.float32)
    out = cv2.remap(
        pad.astype(np.float32),
        mx,
        my,
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    cov = cv2.remap(
        covp.astype(np.float32),
        mx,
        my,
        cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    out = out if out.ndim == 3 else out[..., None]
    out[outside | (cov <= 0)] = 0
    res = out.astype(np.float32)
    return res[..., 0] if m.image.ndim == 2 else res


def grid_overlay(img8: NDArray[np.uint8], m: PlanetMap, every: float = 30.0) -> NDArray[np.uint8]:
    """Latitude/longitude lines and labels drawn on an 8-bit copy of the cylindrical map."""
    out: NDArray[np.uint8] = (
        img8.copy()
        if img8.ndim == 3
        else np.asarray(cv2.cvtColor(img8, cv2.COLOR_GRAY2BGR), np.uint8)
    )
    h, w = out.shape[:2]
    line = (90, 110, 120)
    step = 360.0 / len(m.lon)
    for lv in np.arange(0.0, 360.0, every):
        x = round(((360.0 - lv) % 360.0 if m.lon[0] > m.lon[-1] else lv) / step)
        x = min(max(x, 0), w - 1)
        cv2.line(out, (x, 0), (x, h - 1), line, 1)
        cv2.putText(
            out,
            f"{int(lv)}",
            (min(x + 3, w - 30), h - 6),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.4,
            (200, 210, 215),
            1,
            cv2.LINE_AA,
        )
    lat_top = float(m.lat[0] + (m.lat[0] - m.lat[1]) / 2)
    for la in np.arange(-90.0, 90.1, every):
        if abs(la) >= lat_top - 1.0:  # no line or label on the top/bottom edge
            continue
        y = round((lat_top - la) / (2 * lat_top) * h)
        y = min(max(y, 0), h - 1)
        cv2.line(out, (0, y), (w - 1, y), line, 1)
        cv2.putText(
            out,
            f"{int(la):+d}",
            (3, max(y - 3, 10)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.4,
            (200, 210, 215),
            1,
            cv2.LINE_AA,
        )
    return out


def colour_balance(m: PlanetMap, lat_band: float = 60.0) -> list[float] | None:
    """Display gains per channel that make the planet's mean colour neutral (green kept), from
    the seen pixels within ``lat_band`` degrees of the equator (polar edges rest on few, slanted
    samples). The stacks' own colour is often far off (Jupiter 2026-03-08: R/G 0.82, B/G 1.08);
    the map data keep it, only the images meant for viewing are balanced. None for mono maps."""
    if m.image.ndim != 3 or m.image.shape[2] != 3:
        return None
    band = np.abs(m.lat) <= lat_band
    sel = m.seen & band[:, None]
    if sel.sum() < 100:
        sel = m.seen
    if sel.sum() < 100:
        return None
    means = m.image[sel].astype(np.float64).mean(axis=0)
    if means.min() <= 0:
        return None
    gains = np.clip(means[1] / means, 0.5, 2.0)
    return [round(float(g), 4) for g in gains]


def display_white(m: PlanetMap, gains: list[float] | None = None) -> float:
    """White point of the map's pictures and the globe: the 99.8th percentile of the seen pixels
    at least 5 degrees inside the seen area (map edges rest on few, slanted samples)."""
    a = m.image if m.image.ndim == 3 else m.image[..., None]
    if gains is not None and a.shape[2] == len(gains):
        a = a * np.asarray(gains, np.float32)
    rad = max(1, math.ceil(5.0 / (360.0 / len(m.lon))))
    seen = m.seen.astype(np.uint8)
    inner = cv2.erode(seen, np.ones((2 * rad + 1, 2 * rad + 1), np.uint8)) > 0
    vals = a[inner] if inner.sum() > 100 else a[m.seen]
    return float(np.percentile(vals, 99.8)) if vals.size else 1.0


def to_display(
    img: NDArray[np.float32],
    seen: NDArray[np.bool_],
    gray: int = 48,
    gains: list[float] | None = None,
    white: float | None = None,
) -> NDArray[np.uint8]:
    """8-bit BGR view; unseen pixels dark grey. Black = no light (a black point at the darkest
    belt exaggerated every colour difference: chocolate belts, blue zones, rainbow edges);
    ``white`` defaults to the 99.8th percentile of the seen pixels. ``gains``: colour balance
    per channel (RGB) applied first."""
    a = img if img.ndim == 3 else img[..., None]
    if gains is not None and a.shape[2] == len(gains):
        a = a * np.asarray(gains, np.float32)
    vals = a[seen]
    lo = 0.0
    hi = white if white is not None else (float(np.percentile(vals, 99.8)) if vals.size else 1.0)
    out = np.clip((a - lo) / max(hi - lo, 1e-9) * 255.0, 0, 255).astype(np.uint8)
    if out.shape[2] == 1:
        out = np.repeat(out, 3, axis=2)
    else:
        out = out[..., ::-1].copy()  # RGB -> BGR for OpenCV
    out[~seen] = gray
    res: NDArray[np.uint8] = np.ascontiguousarray(out, dtype=np.uint8)
    return res


__all__ = [
    "MapFrame",
    "MapOptions",
    "PlanetMap",
    "build_map",
    "colour_balance",
    "display_white",
    "graphic_to_centric",
    "grid_overlay",
    "map_grid",
    "polar_view",
    "to_display",
]
