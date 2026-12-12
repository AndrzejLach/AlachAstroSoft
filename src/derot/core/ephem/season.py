"""The season strip (Ephemeris E6, docs/design/ephemeris-visual.md §3.1 item 5): night by night
over months, how big the planet is, how high it gets in the dark and for how long, and (Saturn)
how open the rings are, to choose which weeks to image.

One vectorised pass over the whole span gives the altitudes of the planet and the Sun on a
10-minute grid; each night (local mean noon to noon, like the night planner) is read from it. The
geometry (diameter, phase, ring tilt, elongation) is computed once per night, at the planet's
transit, so its values are exactly the ephemeris table's at that moment.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import numpy as np
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import Site, planet_geometry, planet_vector
from derot.core.ephem.night import night_bounds
from derot.core.ephem.sky import SUN, altaz, transits

GRID_MIN = 10.0
MAX_DAYS = 800


@dataclass
class SeasonNight:
    night: date
    transit_jd: float | None  # upper culmination in the night window
    transit_alt_deg: float | None
    best_alt_deg: float | None  # highest altitude while the Sun is below the limit
    observable_h: float  # Sun below the limit and the planet above the altitude limit
    dark_h: float  # Sun below the limit
    diameter_arcsec: float
    phase_deg: float
    illuminated: float
    ring_b_deg: float | None  # Saturn: B, planetocentric sub-Earth latitude
    elongation_deg: float  # angle Sun-Earth-planet (east +, west -)
    magnitude: float | None = None


def _elongation(planet: Planet, jd_utc: float) -> float:
    """Signed solar elongation (deg): + = east of the Sun (evening sky)."""
    ts = kernels.timescale()
    eph = kernels.load_planetary()
    t = ts.tt_jd(float(Time(jd_utc, format="jd", scale="utc").tt.jd))
    e = eph["earth"].at(t)
    p = e.observe(planet_vector(planet)).apparent()
    s = e.observe(eph["sun"]).apparent()
    sep = float(p.separation_from(s).degrees)
    ra_p = float(p.radec("date")[0].hours) * 15.0
    ra_s = float(s.radec("date")[0].hours) * 15.0
    east = ((ra_p - ra_s + 540.0) % 360.0) - 180.0 > 0
    return sep if east else -sep


def season(
    planet: Planet,
    first: date,
    days: int,
    site: Site,
    sun_limit_deg: float | None = None,
    min_alt_deg: float | None = None,
) -> list[SeasonNight]:
    """``days`` nights from ``first`` at ``site``."""
    from derot.core.config import observing_limits

    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f"days must be 1-{MAX_DAYS}")
    dsun, dalt = observing_limits(planet.value)
    sun_limit = dsun if sun_limit_deg is None else sun_limit_deg
    min_alt = dalt if min_alt_deg is None else min_alt_deg
    a, _ = night_bounds(first, site)
    b = a + days
    per = round(1440.0 / GRID_MIN)
    jd = (a + (np.arange(days * per) + 0.5) * (GRID_MIN / 1440.0)).astype(
        np.float64
    )  # cell centres
    alt = altaz(planet, jd, site)[0].reshape(days, per)
    sun = altaz(SUN, jd, site)[0].reshape(days, per)
    dark = sun < sun_limit
    obs = dark & (alt > min_alt)
    culm = transits(planet, site, a, b)
    out = []
    for k in range(days):
        n0 = a + k
        tr = next((t for t in culm if n0 <= t < n0 + 1), None)
        when = tr if tr is not None else n0 + 0.5  # local mean midnight
        g = planet_geometry(planet, Time(when, format="jd", scale="utc"), site)
        t_alt = float(altaz(planet, tr, site)[0][0]) if tr is not None else None
        best = float(np.max(np.where(dark[k], alt[k], -90.0))) if dark[k].any() else None
        out.append(
            SeasonNight(
                night=first + timedelta(days=k),
                transit_jd=tr,
                transit_alt_deg=t_alt,
                best_alt_deg=best,
                observable_h=float(obs[k].sum()) * GRID_MIN / 60.0,
                dark_h=float(dark[k].sum()) * GRID_MIN / 60.0,
                diameter_arcsec=g.eq_diameter_arcsec,
                phase_deg=g.phase_angle_deg,
                illuminated=g.illuminated_fraction,
                ring_b_deg=g.de_centric_deg if planet is Planet.SATURN else None,
                elongation_deg=_elongation(planet, when),
            )
        )
    return out


def season_report(
    planet: Planet,
    first: date,
    days: int,
    site: Site,
    sun_limit_deg: float | None = None,
    min_alt_deg: float | None = None,
) -> dict[str, Any]:
    """JSON-ready season strip, rounded like the ephemeris table (diameter 0.01", angles 0.01)."""
    from derot.core.config import observing_limits

    dsun, dalt = observing_limits(planet.value)
    nights = season(planet, first, days, site, sun_limit_deg, min_alt_deg)

    def r(x: float | None, n: int) -> float | None:
        return None if x is None or math.isnan(x) else round(x, n)

    rows = [
        {
            "night": s.night.isoformat(),
            "transit": None
            if s.transit_jd is None
            else Time(s.transit_jd, format="jd", scale="utc").isot[:19] + "Z",
            "transit_alt_deg": r(s.transit_alt_deg, 2),
            "best_alt_deg": r(s.best_alt_deg, 1),
            "observable_h": round(s.observable_h, 2),
            "dark_h": round(s.dark_h, 2),
            "diameter_arcsec": round(s.diameter_arcsec, 2),
            "phase_deg": round(s.phase_deg, 2),
            "illuminated": round(s.illuminated, 4),
            "ring_b_deg": r(s.ring_b_deg, 2),
            "elongation_deg": round(s.elongation_deg, 1),
        }
        for s in nights
    ]
    return {
        "planet": planet.value,
        "from": first.isoformat(),
        "days": days,
        "site": {"lat": site.lat_deg, "lon": site.lon_deg, "elevation_m": site.elevation_m},
        "sun_limit_deg": dsun if sun_limit_deg is None else sun_limit_deg,
        "min_alt_deg": dalt if min_alt_deg is None else min_alt_deg,
        "grid_min": GRID_MIN,
        "nights": rows,
    }


__all__ = ["MAX_DAYS", "SeasonNight", "season", "season_report"]
