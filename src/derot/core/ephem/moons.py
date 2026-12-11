"""Satellite positions relative to the planet, and Jupiter-style shadow transits.

Offsets are gnomonic (tangent-plane) coordinates of the moon's apparent position about the
planet's apparent centre, in the true equator & equinox of date, in arcsec:
  east  = xi  (positive toward celestial east)
  north = eta (positive toward celestial north)
They are also given in the planet frame, in units of the apparent equatorial radius:
  x along the projected equator, positive toward PA = P + 90 deg (the east side when P = 0),
  y along the projected rotation axis, positive toward the north pole (PA = P).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from astropy.time import Time

from derot.core.ephem.bodies import MOONS, PLANETS, MoonData, Planet
from derot.core.ephem.geometry import (
    ARCSEC_PER_RAD,
    PlanetGeometry,
    Site,
    Vec,
    _Context,
    _context,
    _geometry_from_context,
    _unit,
    satellite_segment,
)


@dataclass(frozen=True)
class SkyOffset:
    east_arcsec: float
    north_arcsec: float
    x_radii: float
    y_radii: float


@dataclass(frozen=True)
class MoonPosition:
    name: str
    naif_id: int
    offset: SkyOffset
    distance_diff_km: float  # moon distance - planet distance (negative = in front)
    in_transit: bool  # in front of the disc
    occulted: bool  # behind the disc
    eclipsed: bool  # inside the planet's shadow
    shadow: SkyOffset | None  # moon's shadow on the planet's visible disc, if any


def gnomonic(ra0: float, dec0: float, ra: float, dec: float) -> tuple[float, float]:
    """Tangent-plane (xi east, eta north) of (ra, dec) about (ra0, dec0); radians in, arcsec out."""
    dra = ra - ra0
    cosc = math.sin(dec0) * math.sin(dec) + math.cos(dec0) * math.cos(dec) * math.cos(dra)
    xi = math.cos(dec) * math.sin(dra) / cosc
    eta = (math.cos(dec0) * math.sin(dec) - math.sin(dec0) * math.cos(dec) * math.cos(dra)) / cosc
    return xi * ARCSEC_PER_RAD, eta * ARCSEC_PER_RAD


def to_planet_frame(east: float, north: float, g: PlanetGeometry) -> tuple[float, float]:
    p = math.radians(g.pole_pa_deg)
    x = east * math.cos(p) - north * math.sin(p)
    y = east * math.sin(p) + north * math.cos(p)
    r = g.eq_radius_arcsec
    return x / r, y / r


def _sky(east: float, north: float, g: PlanetGeometry) -> SkyOffset:
    x, y = to_planet_frame(east, north, g)
    return SkyOffset(east, north, x, y)


def _ray_spheroid(origin: Vec, direction: Vec, m: Vec, a: float, c: float) -> Vec | None:
    """First intersection (planet-centred ICRF, km) of a ray with the planet's spheroid."""
    o = m @ origin
    d = m @ direction
    s = np.array([1.0 / a, 1.0 / a, 1.0 / c])
    o, d = o * s, d * s
    qa = float(d @ d)
    qb = 2.0 * float(o @ d)
    qc = float(o @ o) - 1.0
    disc = qb * qb - 4 * qa * qc
    if disc < 0:
        return None
    lam = (-qb - math.sqrt(disc)) / (2 * qa)
    if lam <= 0:
        return None
    hit_body = (o + lam * d) / s
    out: Vec = m.T @ hit_body
    return out


def _moon(ctx: _Context, g: PlanetGeometry, moon: MoonData) -> MoonPosition:
    seg = satellite_segment(ctx.planet, moon.naif_id)
    if seg is None:
        raise KeyError(f"no kernel data for {moon.name}")
    from derot.core.ephem import kernels

    eph = kernels.load_planetary()
    moon_vf = eph[ctx.data.barycenter_id] + seg
    astro = ctx.observer.at(ctx.t).observe(moon_vf)
    app = astro.apparent()
    ra, dec, _ = app.radec(epoch="date")
    xi, eta = gnomonic(
        math.radians(g.ra_deg), math.radians(g.dec_deg), float(ra.radians), float(dec.radians)
    )
    offset = _sky(xi, eta, g)
    dist_diff = float(astro.distance().km) - ctx.distance_km

    inside = offset.x_radii**2 + (offset.y_radii / (1.0 - g.apparent_flattening)) ** 2 < 1.0
    in_transit = inside and dist_diff < 0
    occulted = inside and dist_diff > 0

    # Shadow geometry at the planet's emission time (planet-centred ICRF vectors, km).
    moon_rel = _moon_rel(ctx, moon_vf)
    sun_rel = ctx.sun_from_planet_km
    away = _unit(moon_rel - sun_rel)  # direction of sunlight past the moon
    a, c = ctx.data.equatorial_radius_km, ctx.data.polar_radius_km

    # Eclipse: the moon lies in the planet's shadow if the ray moon -> Sun hits the planet.
    eclipsed = _ray_spheroid(moon_rel, -away, ctx.body_matrix, a, c) is not None

    shadow: SkyOffset | None = None
    hit = _ray_spheroid(moon_rel, away, ctx.body_matrix, a, c)
    if hit is not None and float(hit @ (-ctx.u_geo)) > 0:  # on the hemisphere facing us
        hd = ctx.date_matrix @ hit
        east = float(hd @ ctx.east) / ctx.distance_km * ARCSEC_PER_RAD
        north = float(hd @ ctx.north) / ctx.distance_km * ARCSEC_PER_RAD
        shadow = _sky(east, north, g)

    return MoonPosition(
        moon.name, moon.naif_id, offset, dist_diff, in_transit, occulted, eclipsed, shadow
    )


def _moon_rel(ctx: _Context, moon_vf: Any) -> Vec:
    """Moon minus planet at the planet's emission time (ICRF, km)."""
    out: Vec = np.asarray(moon_vf.at(ctx.t_emit).position.km, dtype=float) - np.asarray(
        ctx.planet_vf.at(ctx.t_emit).position.km, dtype=float
    )
    return out


@dataclass(frozen=True)
class MoonVector:
    """A moon in space around the planet, for shadows computed on the surface."""

    moon: MoonData
    position_km: Vec  # moon minus planet, ICRF, at the planet's emission time
    sun_km: Vec  # Sun minus planet, ICRF, at the same time


def moon_vectors(planet: Planet, time: Time, site: Site | None = None) -> list[MoonVector]:
    """3D positions of the planet's major moons (and the Sun) relative to the planet."""
    ctx = _context(planet, time, site)
    from derot.core.ephem import kernels

    eph = kernels.load_planetary()
    out = []
    for moon in MOONS.get(planet, []):
        seg = satellite_segment(planet, moon.naif_id)
        if seg is None:
            continue
        rel = _moon_rel(ctx, eph[ctx.data.barycenter_id] + seg)
        out.append(MoonVector(moon, rel, np.asarray(ctx.sun_from_planet_km, dtype=float)))
    return out


def moon_positions(
    planet: Planet, time: Time, site: Site | None = None
) -> tuple[PlanetGeometry, list[MoonPosition]]:
    """Planet geometry plus the positions of its major moons (empty list if it has none)."""
    ctx = _context(planet, time, site)
    g = _geometry_from_context(ctx, time, site, None)
    return g, [_moon(ctx, g, m) for m in MOONS.get(planet, [])]


__all__ = [
    "PLANETS",
    "MoonPosition",
    "MoonVector",
    "SkyOffset",
    "gnomonic",
    "moon_positions",
    "moon_vectors",
]
