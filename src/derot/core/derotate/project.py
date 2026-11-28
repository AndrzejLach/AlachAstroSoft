"""Exact orthographic projection between image pixels and planet body-fixed coordinates.

For a measured image (Measurement) at its time, build the frame geometry from the ephemeris:
  M  : ICRF -> body-fixed rotation in the chosen longitude system, at the emission time
  E,N: sky basis (east, north of the true equator of date) at the planet, as ICRF vectors
  O  : unit vector planet -> observer (ICRF)
A pixel maps to sky offsets (e, n) in equatorial radii (Measurement.image_to_sky); the visible
surface point is X = e E + n N + t O with the largest t that puts M X on the spheroid
x^2 + y^2 + (z/k)^2 = 1 (k = polar/equatorial radius). Body coordinates are fixed in the
longitude system, so the same body point in another image is just the inverse chain.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from derot.core.ephem.bodies import PLANETS
from derot.core.ephem.geometry import Site, _context, body_matrix
from derot.core.ephem.rotation import LongitudeSystem, iau_pole_w
from derot.core.measure.model import Measurement

Arr = NDArray[np.float64]


@dataclass(frozen=True)
class FrameGeometry:
    meas: Measurement
    body: Arr  # 3x3 ICRF -> body (system S)
    east: Arr  # ICRF unit vectors
    north: Arr
    toward_obs: Arr
    k: float  # polar / equatorial radius (true shape)
    system: str


def frame_geometry(
    m: Measurement, system: LongitudeSystem, site: Site | None = None
) -> FrameGeometry:
    ctx = _context(m.target, m.time, site)
    pw = iau_pole_w(m.target, ctx.d_emit)
    w_s = system.w(pw.w_deg, ctx.d_emit)
    body = body_matrix(pw.ra_deg, pw.dec_deg, w_s)
    dm_t = ctx.date_matrix.T  # date -> ICRF
    data = PLANETS[m.target]
    return FrameGeometry(
        meas=m,
        body=body,
        east=dm_t @ ctx.east,
        north=dm_t @ ctx.north,
        toward_obs=-ctx.u_app,
        k=data.polar_radius_km / data.equatorial_radius_km,
        system=system.name,
    )


def pixels_to_body(fg: FrameGeometry, xs: Arr, ys: Arr) -> tuple[Arr, NDArray[np.bool_], Arr]:
    """Body-fixed points (N,3, equatorial radii) seen at pixels; mask of on-disc pixels; mu
    (cosine of the emission angle, 1 at the sub-observer point, 0 at the limb)."""
    e, n = fg.meas.image_to_sky(xs, ys, fg.meas.eq_radius_px)
    a_vec = np.outer(np.ravel(e), fg.body @ fg.east) + np.outer(np.ravel(n), fg.body @ fg.north)
    d = fg.body @ fg.toward_obs
    s = np.array([1.0, 1.0, 1.0 / fg.k])
    sa, sd = a_vec * s, d * s
    qa = float(sd @ sd)
    qb = 2.0 * (sa @ sd)
    qc = np.einsum("ij,ij->i", sa, sa) - 1.0
    disc = qb * qb - 4.0 * qa * qc
    on = disc >= 0.0
    t = (-qb + np.sqrt(np.clip(disc, 0.0, None))) / (2.0 * qa)
    b = a_vec + np.outer(t, d)
    mu = _mu(b, d, fg.k)
    return b, on, np.where(on, mu, 0.0)


def body_to_pixels(fg: FrameGeometry, b: Arr) -> tuple[Arr, Arr, Arr]:
    """Image pixels (x, y) of body points in this frame, and mu (<= 0: on the far side)."""
    x_icrf = b @ fg.body  # = (body^T @ b^T)^T
    e = x_icrf @ fg.east
    n = x_icrf @ fg.north
    px, py = fg.meas.sky_to_image(e, n, fg.meas.eq_radius_px)
    d = fg.body @ fg.toward_obs
    return np.asarray(px), np.asarray(py), _mu(b, d, fg.k)


def _mu(b: Arr, d: Arr, k: float) -> Arr:
    nrm = b * np.array([1.0, 1.0, 1.0 / (k * k)])
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-300
    out: Arr = nrm @ d
    return out


def body_lonlat(b: Arr, east_positive: bool = False) -> tuple[Arr, Arr]:
    """Planetographic-system longitude (west-positive unless east_positive) and planetocentric
    latitude of body points, degrees."""
    lon_e = np.degrees(np.arctan2(b[:, 1], b[:, 0])) % 360.0
    lat = np.degrees(np.arcsin(np.clip(b[:, 2] / np.linalg.norm(b, axis=1), -1, 1)))
    lon = lon_e if east_positive else (-lon_e) % 360.0
    return lon, lat


def lonlat_to_body(lon_deg: Any, lat_c_deg: Any, k: float, east_positive: bool = False) -> Arr:
    """Surface point (equatorial radii) at a system longitude and planetocentric latitude."""
    lon = np.radians(np.asarray(lon_deg, dtype=float))
    lat = np.radians(np.asarray(lat_c_deg, dtype=float))
    lon_e = lon if east_positive else -lon
    # radius of the spheroid along the direction (lat_c, lon)
    r = 1.0 / np.sqrt(np.cos(lat) ** 2 + (np.sin(lat) / k) ** 2)
    out: Arr = np.stack(
        [r * np.cos(lat) * np.cos(lon_e), r * np.cos(lat) * np.sin(lon_e), r * np.sin(lat)], axis=-1
    )
    return out


def sub_observer_check(fg: FrameGeometry) -> tuple[float, float]:
    """Body point at the disc centre: returns (system longitude, planetocentric latitude)."""
    b, _on, _ = pixels_to_body(fg, np.array([fg.meas.center_x]), np.array([fg.meas.center_y]))
    lon, lat = body_lonlat(b, PLANETS[fg.meas.target].east_positive)
    return float(lon[0]), float(lat[0])


__all__ = [
    "FrameGeometry",
    "body_lonlat",
    "body_to_pixels",
    "frame_geometry",
    "lonlat_to_body",
    "math",
    "pixels_to_body",
    "sub_observer_check",
]
