"""Moons as discs and their shadows on the planet."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from derot.core.derotate.project import FrameGeometry
from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.measure.model import Measurement
from derot.core.simulate.options import Arr

# Geometric albedos (V) of the planets, Mallama, Krobusek & Pavlov (2017, Icarus 282, 19):
# only the brightness of moons relative to the disc depends on them.
PLANET_ALBEDO = {
    Planet.MERCURY: 0.142,
    Planet.VENUS: 0.689,
    Planet.MARS: 0.170,
    Planet.JUPITER: 0.538,
    Planet.SATURN: 0.499,
    Planet.URANUS: 0.488,
    Planet.NEPTUNE: 0.442,
}


@dataclass
class _Moon:
    name: str
    x: float  # image px
    y: float
    r_px: float
    value: float  # brightness relative to the globe's centre level
    front: bool
    eclipsed: bool
    pos_body: Arr  # moon centre in body axes, equatorial radii
    radius: float  # equatorial radii
    shadow_xy: tuple[float, float] | None


def _moons(meas: Measurement, fg: FrameGeometry) -> list[_Moon]:
    from derot.core.ephem.moons import moon_positions, moon_vectors

    g, pos = moon_positions(meas.target, meas.time)
    if not pos:
        return []
    vecs = {v.moon.name: v for v in moon_vectors(meas.target, meas.time)}
    a_eq = PLANETS[meas.target].equatorial_radius_km
    px_per_arcsec = meas.eq_radius_px / g.eq_radius_arcsec
    alb = PLANET_ALBEDO.get(meas.target, 0.5)
    out = []
    for mp in pos:
        v = vecs.get(mp.name)
        if v is None:
            continue
        x, y = meas.sky_to_image(mp.offset.east_arcsec, mp.offset.north_arcsec, px_per_arcsec)
        r_arcsec = math.degrees(v.moon.radius_km / (g.distance_au * 1.495978707e8)) * 3600.0
        sh = None
        if mp.shadow is not None:
            sx, sy = meas.sky_to_image(mp.shadow.east_arcsec, mp.shadow.north_arcsec, px_per_arcsec)
            sh = (float(sx), float(sy))
        out.append(
            _Moon(
                mp.name,
                float(x),
                float(y),
                r_arcsec * px_per_arcsec,
                v.moon.albedo / alb,
                mp.distance_diff_km < 0,
                mp.eclipsed,
                fg.body @ (v.position_km / a_eq),
                v.moon.radius_km / a_eq,
                sh,
            )
        )
    return out


def _shadow_reaches(mo: _Moon, sun: Arr) -> bool:
    """Can any of the moon's shadow (umbra or penumbra) fall on the planet? The moon is on the
    Sun's side and the shadow axis passes within a radius (+ the moon's) of the centre. Wider
    than ``shadow_xy`` (centre on the visible disc), which misses half-on shadows at the limb."""
    along = float(mo.pos_body @ sun)
    if along <= 0:
        return False
    miss = float(np.linalg.norm(mo.pos_body - along * sun))
    return miss < 1.0 + 3.0 * mo.radius


def _overlap(r1: Arr, r2: Arr, dd: Arr) -> Arr:
    """Area common to two circles of radii r1, r2 whose centres are dd apart."""
    out = np.zeros_like(dd)
    inner = dd <= np.abs(r1 - r2)
    out[inner] = math.pi * np.minimum(r1, r2)[inner] ** 2
    part = ~inner & (dd < r1 + r2)
    if part.any():
        a, b, c = r1[part], r2[part], dd[part]
        c1 = np.clip((c * c + a * a - b * b) / (2 * c * a), -1, 1)
        c2 = np.clip((c * c + b * b - a * a) / (2 * c * b), -1, 1)
        k = (-c + a + b) * (c + a - b) * (c - a + b) * (c + a + b)
        out[part] = a * a * np.arccos(c1) + b * b * np.arccos(c2) - 0.5 * np.sqrt(np.maximum(k, 0))
    return out


def moon_shadow_factor(p: Arr, sun: Arr, sun_angle: float, moons: list[_Moon]) -> Arr:
    """Fraction of sunlight left at surface points ``p`` (body axes, equatorial radii): the
    uncovered part of the Sun's disc seen from each point. ``sun_angle``: the Sun's angular
    radius at the planet (radians)."""
    out = np.ones(len(p))
    for mo in moons:
        v = mo.pos_body[None, :] - p
        dist = np.linalg.norm(v, axis=1)
        toward = (v @ sun) > 0
        if not toward.any():
            continue
        cos_t = np.clip((v @ sun) / dist, -1, 1)
        theta = np.arccos(cos_t)
        r_moon = np.arcsin(np.clip(mo.radius / dist, 0, 1))
        r_sun = np.full_like(dist, sun_angle)
        near = toward & (theta < r_moon + r_sun)
        if not near.any():
            continue
        cov = _overlap(r_sun[near], r_moon[near], theta[near]) / (math.pi * r_sun[near] ** 2)
        out[near] *= 1.0 - np.clip(cov, 0, 1)
    return out
