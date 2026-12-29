"""One night at a site for one planet: the night planner of the Ephemeris view.

A "night of D" runs from local mean noon on D to local mean noon on D + 1 (the site's longitude,
no time zones), so a night is never cut at midnight. Inside it: sunset, twilight, sunrise, the
planet's rising, transit and setting, its highest point, the stretches when it can be observed
(Sun below the Sun limit and planet above the altitude limit), and a sampled timeline.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np
from astropy.time import Time

from derot.core.ephem.bodies import MOONS, Planet
from derot.core.ephem.geometry import Site, planet_geometry
from derot.core.ephem.sky import (
    SUN,
    TWILIGHT_DEG,
    airmass,
    altaz,
    crossings,
    horizon_deg,
    transits,
)

DAY_STEP_MIN = 5.0
GEOMETRY_STEP_MIN = 60.0  # geometry every hour; CM and diameter are interpolated between


@dataclass(frozen=True)
class Interval:
    start_jd: float
    end_jd: float

    @property
    def minutes(self) -> float:
        return (self.end_jd - self.start_jd) * 1440.0


@dataclass(frozen=True)
class NightPlan:
    planet: Planet
    site: Site
    night: date
    sun_limit_deg: float
    min_alt_deg: float
    start_jd: float  # local mean noon (UTC JD)
    end_jd: float
    sunset_jd: float | None
    sunrise_jd: float | None
    twilight: dict[str, tuple[float | None, float | None]]  # kind -> (dusk, dawn)
    dark: Interval | None  # Sun below the Sun limit
    planet_rise_jd: float | None
    planet_transit_jd: float | None
    planet_set_jd: float | None
    max_alt_deg: float
    max_alt_jd: float
    observable: list[Interval]
    samples: dict[str, Any] = field(repr=False)  # jd, alt, az, sun_alt, diameter, cm {system: []}

    @property
    def observable_minutes(self) -> float:
        return sum(i.minutes for i in self.observable)

    def best(self) -> tuple[float, float] | None:
        """(UTC JD, altitude) of the highest observable point, None with nothing observable."""
        nights = [(self.observable, self.planet_transit_jd)]
        return best_points(self.planet, self.site, nights)[0]


def best_points(
    planet: Planet, site: Site, nights: list[tuple[list[Interval], float | None]]
) -> list[tuple[float, float] | None]:
    """Per night (observable stretches, transit) its highest observable point: the transit when
    it can be observed, else the higher end of a stretch; (UTC JD, altitude)."""
    cand: list[list[float]] = []
    for observable, t in nights:
        if t is not None and any(i.start_jd <= t <= i.end_jd for i in observable):
            cand.append([t])
        else:
            cand.append([j for i in observable for j in (i.start_jd, i.end_jd)])
    flat = [j for c in cand for j in c]
    alt = iter(altaz(planet, np.array(flat), site)[0].tolist() if flat else [])
    return [max(((j, next(alt)) for j in c), key=lambda x: x[1]) if c else None for c in cand]


def night_bounds(night: date, site: Site) -> tuple[float, float]:
    """UTC JDs of local mean noon on ``night`` and on the next day."""
    noon = Time(f"{night.isoformat()}T12:00:00", scale="utc").jd - site.lon_deg / 360.0
    return float(noon), float(noon + 1.0)


def night_of(t: Time, site: Site) -> date:
    """The night (its evening date) that a moment belongs to."""
    local = t.utc.jd + site.lon_deg / 360.0  # JD days start at noon: here at local mean noon
    d: date = Time(math.floor(local), format="jd", scale="utc").to_datetime().date()
    return d


def _first(xs: list[float]) -> float | None:
    return xs[0] if xs else None


def _below_intervals(
    body: Any, site: Site, level: float, a: float, b: float, below: bool
) -> list[Interval]:
    """Stretches of [a, b] where the body is below (or above) ``level``."""
    cuts = [c.jd_utc for c in crossings(body, site, a, b, level)]
    edges = [a, *cuts, b]
    mids = np.array([(x + y) / 2 for x, y in itertools.pairwise(edges)])
    alt = altaz(body, mids, site)[0]
    keep = (alt < level) if below else (alt > level)
    out: list[Interval] = []
    for (x, y), k in zip(itertools.pairwise(edges), keep, strict=True):
        if not k:
            continue
        if out and abs(out[-1].end_jd - x) < 1e-9:
            out[-1] = Interval(out[-1].start_jd, y)
        else:
            out.append(Interval(x, y))
    return out


def _intersect(xs: list[Interval], ys: list[Interval]) -> list[Interval]:
    out = []
    for x in xs:
        for y in ys:
            a, b = max(x.start_jd, y.start_jd), min(x.end_jd, y.end_jd)
            if b - a > 1e-6:
                out.append(Interval(a, b))
    return sorted(out, key=lambda i: i.start_jd)


def _unwrapped(values: list[float]) -> np.ndarray:
    return np.rad2deg(np.unwrap(np.deg2rad(np.asarray(values, dtype=float))))


def night_plan(
    planet: Planet,
    night: date,
    site: Site,
    sun_limit_deg: float | None = None,
    min_alt_deg: float | None = None,
    step_min: float = DAY_STEP_MIN,
) -> NightPlan:
    from derot.core.config import observing_limits

    dsun, dalt = observing_limits(planet.value)
    sun_limit = dsun if sun_limit_deg is None else sun_limit_deg
    min_alt = dalt if min_alt_deg is None else min_alt_deg
    a, b = night_bounds(night, site)

    sun_cross = crossings(SUN, site, a, b, horizon_deg(SUN))
    sunset = _first([c.jd_utc for c in sun_cross if not c.rising])
    sunrise = _first([c.jd_utc for c in sun_cross if c.rising])
    twilight: dict[str, tuple[float | None, float | None]] = {}
    for kind, lvl in TWILIGHT_DEG.items():
        cs = crossings(SUN, site, a, b, lvl)
        twilight[kind] = (
            _first([c.jd_utc for c in cs if not c.rising]),
            _first([c.jd_utc for c in cs if c.rising]),
        )
    dark_list = _below_intervals(SUN, site, sun_limit, a, b, below=True)
    dark = max(dark_list, key=lambda i: i.minutes) if dark_list else None

    p_cross = crossings(planet, site, a, b, horizon_deg(planet))
    rise = _first([c.jd_utc for c in p_cross if c.rising])
    pset = _first([c.jd_utc for c in p_cross if not c.rising])
    transit = _first(transits(planet, site, a, b))
    high = _below_intervals(planet, site, min_alt, a, b, below=False)
    observable = _intersect(dark_list, high)

    n = round((b - a) * 1440.0 / step_min) + 1
    jd = np.linspace(a, b, n)
    alt, az = altaz(planet, jd, site)
    sun_alt = altaz(SUN, jd, site)[0]
    # the highest point: the transit if it is in the window, else an end of it
    if transit is not None:
        max_jd = transit
        max_alt = float(altaz(planet, transit, site)[0][0])
    else:
        i = int(np.argmax(alt))
        max_jd, max_alt = float(jd[i]), float(alt[i])

    gj = np.linspace(a, b, round((b - a) * 1440.0 / GEOMETRY_STEP_MIN) + 1)
    geos = [planet_geometry(planet, Time(j, format="jd", scale="utc"), site) for j in gj]
    systems = list(geos[0].cm_deg)
    cm = {
        s: (np.interp(jd, gj, _unwrapped([g.cm_deg[s] for g in geos])) % 360.0).tolist()
        for s in systems
    }
    diam = np.interp(jd, gj, [g.eq_diameter_arcsec for g in geos])
    samples = {
        "jd": jd.tolist(),
        "alt": alt.tolist(),
        "az": az.tolist(),
        "sun_alt": sun_alt.tolist(),
        "diameter": diam.tolist(),
        "cm": cm,
    }
    return NightPlan(
        planet, site, night, sun_limit, min_alt, a, b, sunset, sunrise, twilight, dark,
        rise, transit, pset, max_alt, max_jd, observable, samples,
    )  # fmt: skip


def iso(jd: float | None) -> str | None:
    """UTC ISO time to the second with a Z, or None."""
    if jd is None:
        return None
    return str(Time(jd, format="jd", scale="utc").isot)[:19] + "Z"


def plan_dict(p: NightPlan) -> dict[str, Any]:
    """JSON-ready night plan (times as UTC ISO strings). The red-blue dispersion at an altitude
    is ``dispersion_45_arcsec`` / tan(altitude)."""
    from derot.core.capture.equipment import dispersion_arcsec

    def iv(i: Interval | None) -> dict[str, Any] | None:
        return None if i is None else {"start": iso(i.start_jd), "end": iso(i.end_jd),
                                       "minutes": round(i.minutes, 1)}  # fmt: skip

    s = p.samples
    best = p.best()
    return {
        "planet": p.planet.value,
        "night": p.night.isoformat(),
        "site": {"lat": p.site.lat_deg, "lon": p.site.lon_deg, "elevation_m": p.site.elevation_m},
        "sun_limit_deg": p.sun_limit_deg,
        "min_alt_deg": p.min_alt_deg,
        "start": iso(p.start_jd),
        "end": iso(p.end_jd),
        "sunset": iso(p.sunset_jd),
        "sunrise": iso(p.sunrise_jd),
        "twilight": {k: {"dusk": iso(v[0]), "dawn": iso(v[1])} for k, v in p.twilight.items()},
        "dark": iv(p.dark),
        "planet_rise": iso(p.planet_rise_jd),
        "planet_transit": iso(p.planet_transit_jd),
        "planet_set": iso(p.planet_set_jd),
        "max_alt_deg": round(p.max_alt_deg, 2),
        "max_alt_time": iso(p.max_alt_jd),
        "best": None if best is None else {"time": iso(best[0]), "alt_deg": round(best[1], 2)},
        "dispersion_45_arcsec": round(dispersion_arcsec(45.0, elevation_m=p.site.elevation_m), 4),
        "observable": [iv(i) for i in p.observable],
        "observable_minutes": round(p.observable_minutes, 1),
        "samples": {
            "time": [iso(j) for j in s["jd"]],
            "alt": [round(x, 3) for x in s["alt"]],
            "az": [round(x, 2) for x in s["az"]],
            "sun_alt": [round(x, 3) for x in s["sun_alt"]],
            "diameter": [round(x, 3) for x in s["diameter"]],
            "cm": {k: [round(x, 2) for x in v] for k, v in s["cm"].items()},
        },
    }


def moment(planet: Planet, t: Time, site: Site | None) -> dict[str, Any]:
    """Facts for one moment: geometry, sky position (with a site), the Sun, and moon states."""
    from derot.core.ephem.facts import facts, sky_map
    from derot.core.ephem.moons import moon_positions
    from derot.core.ephem.sky import hour_angle
    from derot.core.ephem.table import geometry_row, moon_row

    if planet in MOONS:
        g, moons = moon_positions(planet, t, site)
    else:
        g, moons = planet_geometry(planet, t, site), []
    out: dict[str, Any] = {
        "planet": planet.value,
        "time": iso(float(t.utc.jd)),
        "geometry": geometry_row(g),
        "moons": [moon_row(g, m) for m in moons],
        "sky": None,
    }
    alt: float | None = None
    if site is not None:
        jd = float(t.utc.jd)
        alt, az = (float(x[0]) for x in altaz(planet, jd, site))
        sun_alt = float(altaz(SUN, jd, site)[0][0])
        ha = math.radians(float(hour_angle(planet, jd, site)[0]))
        lat, dec = math.radians(site.lat_deg), math.radians(g.dec_deg)
        q = math.degrees(
            math.atan2(math.sin(ha), math.tan(lat) * math.cos(dec) - math.sin(dec) * math.cos(ha))
        )
        am = airmass(alt)
        out["sky"] = {
            "alt_deg": round(alt, 2),
            "az_deg": round(az, 2),
            "airmass": None if am is None else round(am, 3),
            "parallactic_deg": round(q, 2),
            "sun_alt_deg": round(sun_alt, 2),
            "night": night_of(t, site).isoformat(),
        }
    out["facts"] = facts(planet, t, site, alt)
    out["sky_map"] = [] if site is None else sky_map(t, site)
    return out


def next_night(night: date) -> date:
    return night + timedelta(days=1)


__all__ = [
    "Interval", "NightPlan", "iso", "moment", "night_bounds", "night_of", "night_plan", "plan_dict",
]  # fmt: skip
