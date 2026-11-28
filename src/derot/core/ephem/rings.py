"""Saturn ring geometry.

The rings lie in Saturn's equatorial plane, so the ring opening angle B (Earth) is the
planetocentric sub-observer latitude and B' (Sun) the planetocentric sub-solar latitude.
A circular ring of radius r projects to an ellipse with semi-major axis r/Delta and semi-minor
axis (r/Delta)|sin B|; the major axis is perpendicular to the projected pole (PA = P + 90 deg).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from derot.core.ephem.bodies import PLANETS, SATURN_RINGS, Planet
from derot.core.ephem.geometry import ARCSEC_PER_RAD, AU_KM, PlanetGeometry


@dataclass(frozen=True)
class RingEllipse:
    name: str
    radius_km: float
    semi_major_arcsec: float
    semi_minor_arcsec: float
    semi_major_radii: float  # in units of Saturn's equatorial radius

    @property
    def semi_minor_radii(self) -> float:
        return self.semi_major_radii * self.semi_minor_arcsec / self.semi_major_arcsec


@dataclass(frozen=True)
class RingGeometry:
    b_earth_deg: float  # B: ring opening seen from Earth (+ = north face visible)
    b_sun_deg: float  # B': ring opening seen from the Sun (+ = north face lit)
    major_axis_pa_deg: float
    edges: list[RingEllipse]

    @property
    def lit_face_visible(self) -> bool:
        """False when Earth and Sun are on opposite sides of the ring plane (dark side view)."""
        return self.b_earth_deg * self.b_sun_deg > 0


def saturn_rings(g: PlanetGeometry) -> RingGeometry:
    if g.planet is not Planet.SATURN:
        raise ValueError("ring geometry is only defined for Saturn")
    delta_km = g.distance_au * AU_KM
    sin_b = abs(math.sin(math.radians(g.de_centric_deg)))
    a_eq = PLANETS[Planet.SATURN].equatorial_radius_km
    radii = sorted({r for ring in SATURN_RINGS for r in (ring.inner_km, ring.outer_km)})
    names: dict[float, str] = {}
    for ring in SATURN_RINGS:
        names.setdefault(ring.inner_km, f"{ring.name} inner")
        names[ring.outer_km] = f"{ring.name} outer"
    edges = []
    for r in radii:
        major = math.atan(r / delta_km) * ARCSEC_PER_RAD
        edges.append(RingEllipse(names[r], r, major, major * sin_b, r / a_eq))
    return RingGeometry(
        b_earth_deg=g.de_centric_deg,
        b_sun_deg=g.ds_centric_deg,
        major_axis_pa_deg=(g.pole_pa_deg + 90.0) % 180.0,
        edges=edges,
    )
