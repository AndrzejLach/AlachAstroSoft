"""Flat, display-ready rows for the CLI and the UI ephemeris table."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from astropy.time import Time, TimeDelta

from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import PlanetGeometry, Site, planet_geometry
from derot.core.ephem.moons import MoonPosition, moon_positions
from derot.core.ephem.rings import saturn_rings
from derot.core.ephem.rotation import LongitudeSystem

_STEP = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd])\s*$")
_UNIT_S = {"s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}


def parse_step(text: str) -> TimeDelta:
    m = _STEP.match(text)
    if not m:
        raise ValueError(f"bad step {text!r}; use e.g. 30s, 10m, 1h, 2d")
    return TimeDelta(float(m.group(1)) * _UNIT_S[m.group(2)], format="sec")


def time_range(start: Time, end: Time, step: TimeDelta, limit: int = 100_000) -> Iterator[Time]:
    if step.sec <= 0:
        raise ValueError("step must be positive")
    # small epsilon: (end - start).sec carries float noise (e.g. 3599.9999999 for one hour)
    n = int((end - start).sec / step.sec + 1e-6)
    if n > limit:
        raise ValueError(f"{n + 1} epochs requested; maximum is {limit}")
    for i in range(n + 1):
        yield start + i * step


def guess_planet(path: Path) -> Planet | None:
    """Planet named in a file name or any parent folder name (e.g. '...-Saturn_conv.tif')."""
    for part in [path.name, *reversed(path.parent.parts)]:
        low = part.lower()
        for p in Planet:
            if p.value in low:
                return p
    return None


def geometry_row(g: PlanetGeometry) -> dict[str, Any]:
    row: dict[str, Any] = {
        "planet": g.planet.value,
        "utc": str(g.time.utc.isot)[:19],
    }
    for name, cm in g.cm_deg.items():
        row[f"CM {name}" if name != "IAU" else "CM"] = round(cm, 3)
    row.update(
        {
            "P": round(g.pole_pa_deg, 3),
            "De": round(g.de_centric_deg, 3),
            "De (graphic)": round(g.de_graphic_deg, 3),
            "Ds": round(g.ds_centric_deg, 3),
            'diam eq"': round(g.eq_diameter_arcsec, 3),
            'diam pol"': round(g.polar_diameter_arcsec, 3),
            "phase": round(g.phase_angle_deg, 3),
            "illum": round(g.illuminated_fraction, 5),
            "limb PA": round(g.bright_limb_pa_deg, 2),
            "dist AU": round(g.distance_au, 6),
            "light min": round(g.light_time_s / 60.0, 3),
        }
    )
    if g.planet is Planet.SATURN:
        r = saturn_rings(g)
        row["ring B"] = round(r.b_earth_deg, 3)
        row["ring B'"] = round(r.b_sun_deg, 3)
        row['ring A a"'] = round(r.edges[-1].semi_major_arcsec, 3)
        row['ring A b"'] = round(r.edges[-1].semi_minor_arcsec, 3)
    return row


def moon_row(g: PlanetGeometry, m: MoonPosition) -> dict[str, Any]:
    state = []
    if m.in_transit:
        state.append("transit")
    if m.occulted:
        state.append("occulted")
    if m.eclipsed:
        state.append("eclipsed")
    row: dict[str, Any] = {
        "utc": str(g.time.utc.isot)[:19],
        "moon": m.name,
        'east"': round(m.offset.east_arcsec, 2),
        'north"': round(m.offset.north_arcsec, 2),
        "x (R)": round(m.offset.x_radii, 3),
        "y (R)": round(m.offset.y_radii, 3),
        "state": ",".join(state),
        "shadow x": round(m.shadow.x_radii, 3) if m.shadow else "",
        "shadow y": round(m.shadow.y_radii, 3) if m.shadow else "",
    }
    return row


def ephemeris_rows(
    planet: Planet,
    times: list[Time],
    site: Site | None = None,
    systems: list[LongitudeSystem] | None = None,
    with_moons: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    mrows: list[dict[str, Any]] = []
    for t in times:
        if with_moons:
            g, moons = moon_positions(planet, t, site)
            if systems is not None:
                g = planet_geometry(planet, t, site, systems)
            mrows.extend(moon_row(g, m) for m in moons)
        else:
            g = planet_geometry(planet, t, site, systems)
        rows.append(geometry_row(g))
    return rows, mrows
