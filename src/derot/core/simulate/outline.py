"""Vector outlines in image pixels: limb, terminator, graticule, rings, moons."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.typing import NDArray

from derot.core.derotate.project import (
    FrameGeometry,
    body_to_pixels,
    lonlat_to_body,
)
from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.maps.ringmap import EDGES, ray_hits_spheroid
from derot.core.measure.model import Measurement
from derot.core.simulate.options import Arr, SimOptions


def _polylines(
    fg: FrameGeometry, pts: Arr, visible: NDArray[np.bool_], closed: bool = False
) -> list[list[list[float]]]:
    """Image-pixel polylines of body points, split where they are hidden."""
    px, py, _ = body_to_pixels(fg, pts)
    out: list[list[list[float]]] = []
    cur: list[list[float]] = []
    for x, y, v in zip(px, py, visible, strict=True):
        if v and np.isfinite(x) and np.isfinite(y):
            cur.append([round(float(x), 2), round(float(y), 2)])
        elif cur:
            out.append(cur)
            cur = []
    if cur:
        if closed and out and visible[0]:
            out[0] = cur + out[0]
        else:
            out.append(cur)
    return [line for line in out if len(line) > 1]


def _facing(fg: FrameGeometry, b: Arr, k: float) -> NDArray[np.bool_]:
    _, _, mu = body_to_pixels(fg, b)
    out: NDArray[np.bool_] = mu > 0
    return out


def outlines(meas: Measurement, geo: dict[str, Any], opts: SimOptions) -> dict[str, Any]:
    """Vector outlines in image pixels: limb, terminator, graticule, central meridian,
    longitude 0 (``lon0``), ring edges, the edges of the rings' shadow on the globe, moons
    and their shadows."""
    fg: FrameGeometry = geo["_fg"]
    sun: Arr = geo["_sun"]
    k: float = geo["_k"]
    east = PLANETS[meas.target].east_positive
    d = fg.body @ fg.toward_obs
    out: dict[str, Any] = {
        "limb": [[[round(float(x), 2), round(float(y), 2)] for x, y in meas.limb_polygon(360)]]
    }
    # terminator: spheroid points x = (u1, u2, k u3), |u| = 1, whose normal is at right angles
    # to the Sun: u . (s1, s2, s3 / k) = 0
    s2 = np.array([sun[0], sun[1], sun[2] / k])
    s2 /= np.linalg.norm(s2)
    a = np.cross(s2, [0.0, 0.0, 1.0] if abs(s2[2]) < 0.9 else [1.0, 0.0, 0.0])
    a /= np.linalg.norm(a)
    b = np.cross(s2, a)
    phi = np.linspace(0, 2 * math.pi, 361)
    u = np.outer(np.cos(phi), a) + np.outer(np.sin(phi), b)
    term = u * np.array([1.0, 1.0, k])
    out["terminator"] = _polylines(fg, term, _facing(fg, term, k))
    grid: list[list[list[float]]] = []
    step = max(1.0, float(opts.grid_deg))
    lons = np.arange(0.0, 360.0, 1.0)
    for lat_g in np.arange(-90.0 + step, 90.0, step):
        lat_c = np.degrees(np.arctan(k * k * math.tan(math.radians(lat_g))))
        pts = lonlat_to_body(lons, np.full_like(lons, lat_c), k, east)
        grid += _polylines(fg, pts, _facing(fg, pts, k), closed=True)
    lats_g = np.arange(-89.0, 89.5, 1.0)
    lats_c = np.degrees(np.arctan(k * k * np.tan(np.radians(lats_g))))
    for lon in np.arange(0.0, 360.0, step):
        pts = lonlat_to_body(np.full_like(lats_c, lon), lats_c, k, east)
        grid += _polylines(fg, pts, _facing(fg, pts, k))
    out["graticule"] = grid
    cm_pts = lonlat_to_body(np.full_like(lats_c, geo["cm"]), lats_c, k, east)
    out["cm"] = _polylines(fg, cm_pts, _facing(fg, cm_pts, k))
    # longitude 0 of the system, wherever it is on the disc (empty when on the far side)
    lon0 = lonlat_to_body(np.zeros_like(lats_c), lats_c, k, east)
    out["lon0"] = _polylines(fg, lon0, _facing(fg, lon0, k))
    out["ring_edges"] = []
    out["ring_shadow"] = []
    if meas.target is Planet.SATURN and geo["rings"] != "off":
        phi = np.linspace(0, 2 * math.pi, 721)
        for r in sorted(set(EDGES.values())):
            pts = np.stack([r * np.cos(phi), r * np.sin(phi), np.zeros_like(phi)], axis=1)
            seen = ~ray_hits_spheroid(pts, d, k)
            out["ring_edges"] += _polylines(fg, pts, seen, closed=True)
            # shadow of this edge on the globe: from the ring point back along the Sun ray
            hit = _first_hit(pts, -sun, k)
            ok = np.isfinite(hit[:, 0])
            hp = np.where(ok[:, None], hit, 0.0)
            vis = ok & _facing(fg, hp, k) & ~ray_hits_spheroid(hp + 1e-6 * d, d, k)
            out["ring_shadow"] += _polylines(fg, hp, vis, closed=True)
    out["moons"] = [
        {"name": mo["name"], "x": mo["x"], "y": mo["y"], "r": mo["r_px"], "front": mo["front"]}
        for mo in geo["moons"]
    ]
    out["shadows"] = [
        {"name": mo["name"], "x": mo["shadow"][0], "y": mo["shadow"][1], "r": mo["r_px"]}
        for mo in geo["moons"]
        if mo["shadow"] is not None
    ]
    return out


def _first_hit(p: Arr, dirn: Arr, k: float) -> Arr:
    """First point where rays p + l dirn (l > 0) meet the spheroid (NaN where they miss)."""
    q = np.array([1.0, 1.0, 1.0 / (k * k)])
    a = float(dirn @ (q * dirn))
    b = 2.0 * (p * q) @ dirn
    c = (p * p) @ q - 1.0
    disc = b * b - 4 * a * c
    lam = (-b - np.sqrt(np.where(disc >= 0, disc, 0.0))) / (2 * a)
    ok = (disc >= 0) & (lam > 0)
    out: Arr = np.where(ok[:, None], p + np.outer(lam, dirn), np.nan)
    return out
