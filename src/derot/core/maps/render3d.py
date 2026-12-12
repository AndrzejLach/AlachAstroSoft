"""Shared ray-tracing pieces of the planet renderers: the globe (core/maps/globe.py, its own camera)
and the simulation (core/simulate.py, the camera of a measured image).

Rays are given as a start point in a plane through the planet's centre (body axes, equatorial
radii) and one common direction toward the observer, ``d``. The surface is the spheroid
x^2 + y^2 + (z/k)^2 = 1; the visible point is the far root along +d (the one nearest the
observer). Saturn's rings lie in z = 0.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from derot.core.maps.build import PlanetMap
from derot.core.maps.ringmap import RingTexture, ray_hits_spheroid, sample_rings

Arr = NDArray[np.float64]
F32 = NDArray[np.float32]


@dataclass
class Hits:
    """Where each ray meets the globe."""

    p0: Arr  # N x 3 ray starts (plane through the centre)
    d: Arr  # 3, toward the observer
    on: NDArray[np.bool_]  # the ray meets the globe
    t: Arr  # distance along d to the visible point
    p: Arr  # N x 3 visible surface points
    nrm: Arr  # N x 3 unit surface normals
    mu: Arr  # cosine of the emission angle, clipped to 0..1


def spheroid_hits(p0: Arr, d: Arr, k: float) -> Hits:
    q = np.array([1.0, 1.0, 1.0 / (k * k)])
    qa = float(d @ (q * d))
    qb = 2.0 * (p0 * q) @ d
    qc = (p0 * p0) @ q - 1.0
    disc = qb * qb - 4 * qa * qc
    on = disc > 0
    t = (-qb + np.sqrt(np.where(on, disc, 0.0))) / (2 * qa)
    p = p0 + np.outer(t, d)
    nrm = p * q
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-300
    mu = np.clip(nrm @ d, 0.0, 1.0)
    return Hits(p0, d, on, t, p, nrm, mu)


def shade(h: Hits, shading: str, ld_k: float, sun: Arr | None) -> Arr:
    """Brightness factor of the surface: ``limb`` = full-phase limb darkening mu^(2k-1),
    ``phase`` = Minnaert mu0^k mu^(k-1) with the Sun direction ``sun`` (night side 0),
    ``flat`` = 1."""
    if shading == "limb":
        out: Arr = np.maximum(h.mu, 1e-3) ** (2 * ld_k - 1.0)
        return out
    if shading == "phase":
        if sun is None:
            raise ValueError("phase shading needs the Sun direction")
        mu0 = np.clip(h.nrm @ sun, 0.0, 1.0)
        out = mu0**ld_k * np.maximum(h.mu, 0.05) ** (ld_k - 1.0)
        return out
    return np.ones_like(h.mu)


def ring_shadow_factor(h: Hits, sun: Arr, r: Arr, alpha: NDArray[Any]) -> Arr:
    """Brightness factor of the globe in the rings' shadow (1 outside it)."""
    if abs(sun[2]) <= 1e-9:
        return np.ones(len(h.p))
    u_s = -h.p[:, 2] / sun[2]
    qs = h.p + np.outer(u_s, sun)
    a_sh = np.interp(np.hypot(qs[:, 0], qs[:, 1]), r, alpha, left=0.0, right=0.0)
    out: Arr = np.where(h.on & (u_s > 0), 1.0 - 0.9 * a_sh, 1.0)
    return out


def sample_map(m: PlanetMap, lon: Arr, lat_g: Arr) -> tuple[F32, NDArray[np.bool_]]:
    """Map values (N x C) and seen mask at system longitudes / planetographic latitudes."""
    n_lon, n_lat = len(m.lon), len(m.lat)
    step = 360.0 / n_lon
    col = ((360.0 - lon) if (m.lon[0] > m.lon[-1]) else lon) % 360.0 / step - 0.5
    lat_top = float(m.lat[0] + (m.lat[0] - m.lat[1]) / 2)
    row = (lat_top - lat_g) / ((2 * lat_top) / n_lat) - 0.5
    src = m.image if m.image.ndim == 3 else m.image[..., None]
    pad = np.concatenate([src[:, -1:], src, src[:, :1]], axis=1).astype(np.float32)
    covp = np.concatenate([m.coverage[:, -1:], m.coverage, m.coverage[:, :1]], axis=1).astype(
        np.float32
    )
    # remap takes at most 32767 rows: lay the samples out as a near-square grid
    npts = len(lon)
    side = math.ceil(math.sqrt(npts))
    padn = side * side - npts
    mx = np.concatenate([col % n_lon + 1, np.zeros(padn)]).astype(np.float32).reshape(side, side)
    my = (
        np.concatenate([np.clip(row, 0, n_lat - 1), np.zeros(padn)])
        .astype(np.float32)
        .reshape(side, side)
    )
    vals = cv2.remap(pad, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    cov = cv2.remap(covp, mx, my, cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE)
    vals = vals.reshape(side * side, -1)[:npts]
    return vals.astype(np.float32), cov.ravel()[:npts] > 0


@dataclass
class RingLayer:
    values: F32  # N x C ring brightness (already lit)
    alpha: F32  # N opacity where the rings are seen (0 behind the globe)
    rho: Arr  # N radius of the ring-plane crossing (equatorial radii)


def ring_layer(
    h: Hits,
    rings: RingTexture,
    ring0_body_deg: float,
    k: float,
    sun: Arr | None,
) -> RingLayer | None:
    """The rings seen along each ray: texture value and opacity, hidden by the globe in front.
    ``ring0_body_deg``: body (east) longitude of ring longitude 0. ``sun``: lights the rings
    (the globe's shadow, and the unlit face when the observer is on the other side); None =
    no lighting."""
    d = h.d
    if abs(d[2]) <= 1e-9:
        return None
    s_r = -h.p0[:, 2] / d[2]
    pr = h.p0 + np.outer(s_r, d)
    rho = np.hypot(pr[:, 0], pr[:, 1])
    th = np.degrees(np.arctan2(pr[:, 1], pr[:, 0]) - math.radians(ring0_body_deg))
    th = (th + 180.0) % 360.0 - 180.0
    r_vals, alpha = sample_rings(rings, rho, th)
    alpha = np.where(~h.on | (s_r > h.t), alpha, 0.0)  # the globe hides the far rings
    lit = np.ones_like(rho)
    if sun is not None:
        lit = np.where(ray_hits_spheroid(pr, sun, k), 0.03, 1.0)
        if np.sign(sun[2]) != np.sign(d[2]):
            lit = lit * 0.25  # looking at the unlit face: light through the rings
    vals = (r_vals * lit[:, None].astype(np.float32)).astype(np.float32)
    return RingLayer(vals, alpha.astype(np.float32), rho)


def downsample(a: F32, size: tuple[int, int]) -> F32:
    """Area-average a supersampled layer to ``size`` = (width, height)."""
    out = np.asarray(cv2.resize(a, size, interpolation=cv2.INTER_AREA), np.float32)
    return out


__all__ = [
    "Hits",
    "RingLayer",
    "downsample",
    "ring_layer",
    "ring_shadow_factor",
    "sample_map",
    "shade",
    "spheroid_hits",
]
