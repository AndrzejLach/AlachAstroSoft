"""Where the Sun and a planet stand in the sky at a site: altitude, azimuth, rising, setting,
transit and twilight, vectorised over many moments for the night planner.

Altitudes are airless (no refraction), apparent (light-time, aberration, deflection), topocentric
(WGS84), as JPL Horizons' "a-app" elevation. Rising and setting use the usual refracted horizon:
the Sun's centre at -0.8333 deg (34' refraction + 16' semi-diameter), a planet's centre at
-0.5667 deg; sea-level horizon (no dip), like Horizons' "TVH" at elevation 0. Twilight boundaries
are the Sun's centre at -6 / -12 / -18 deg.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import Site, planet_vector

Arr = NDArray[np.float64]
SUN = "sun"
Body = Planet | str  # a Planet or SUN

SUN_HORIZON_DEG = -0.8333
PLANET_HORIZON_DEG = -0.5667
TWILIGHT_DEG = {"civil": -6.0, "nautical": -12.0, "astronomical": -18.0}


def _observer(site: Site) -> Any:
    from skyfield.api import wgs84

    eph = kernels.load_planetary()
    return eph["earth"] + wgs84.latlon(site.lat_deg, site.lon_deg, elevation_m=site.elevation_m)


def _target(body: Body) -> Any:
    if isinstance(body, Planet):
        return planet_vector(body)
    if body == SUN:
        return kernels.load_planetary()["sun"]
    raise ValueError(f"unknown body {body!r}")


def _times(jd_utc: Arr | float) -> Any:
    import warnings

    jd = np.atleast_1d(np.asarray(jd_utc, dtype=float))
    with warnings.catch_warnings():  # astropy: "dubious year" past its leap-second table
        warnings.simplefilter("ignore")
        return kernels.timescale().from_astropy(Time(jd, format="jd", scale="utc"))


def jd_utc(t: Time) -> float:
    return float(t.utc.jd)


def altaz(body: Body, jd_utc_: Arr | float, site: Site) -> tuple[Arr, Arr]:
    """Airless apparent altitude and azimuth (deg) at the given UTC Julian dates."""
    t = _times(jd_utc_)
    app = _observer(site).at(t).observe(_target(body)).apparent()
    alt, az, _ = app.altaz()
    return np.asarray(alt.degrees, dtype=float), np.asarray(az.degrees, dtype=float)


def hour_angle(body: Body, jd_utc_: Arr | float, site: Site) -> Arr:
    """Local hour angle (deg, -180..180) of the body's apparent place."""
    t = _times(jd_utc_)
    app = _observer(site).at(t).observe(_target(body)).apparent()
    ha, _, _ = app.hadec()
    return (np.asarray(ha.hours, dtype=float) * 15.0 + 180.0) % 360.0 - 180.0


def airmass(alt_deg: float) -> float | None:
    """Kasten & Young (1989) airmass; None below the horizon."""
    if alt_deg <= 0:
        return None
    return float(1.0 / (math.sin(math.radians(alt_deg)) + 0.50572 * (alt_deg + 6.07995) ** -1.6364))


@dataclass(frozen=True)
class Crossing:
    jd_utc: float
    rising: bool  # True: the value goes up through the level


def _refine(f: Callable[[Arr], Arr], lo: Arr, hi: Arr, flo: Arr, tol_s: float = 1.0) -> Arr:
    """Bisect every bracket [lo, hi] (f - level changes sign) at once, to ``tol_s`` seconds."""
    lo, hi, flo = lo.copy(), hi.copy(), flo.copy()
    while lo.size and float(np.max(hi - lo)) * 86400.0 > tol_s:
        mid = (lo + hi) / 2.0
        fm = f(mid)
        same = np.sign(fm) == np.sign(flo)
        lo = np.where(same, mid, lo)
        flo = np.where(same, fm, flo)
        hi = np.where(same, hi, mid)
    return (lo + hi) / 2.0


def crossings(
    body: Body, site: Site, start_jd: float, end_jd: float, level_deg: float, step_min: float = 10.0
) -> list[Crossing]:
    """Moments the body's altitude passes ``level_deg`` between two UTC Julian dates."""
    n = max(2, math.ceil((end_jd - start_jd) * 1440.0 / step_min) + 1)
    jd = np.linspace(start_jd, end_jd, n)
    alt = altaz(body, jd, site)[0] - level_deg
    idx = np.nonzero(np.sign(alt[:-1]) * np.sign(alt[1:]) < 0)[0]
    if not idx.size:
        return []
    found = _refine(lambda j: altaz(body, j, site)[0] - level_deg, jd[idx], jd[idx + 1], alt[idx])
    return [Crossing(float(j), bool(alt[i] < 0)) for j, i in zip(found, idx, strict=True)]


def transits(
    body: Body, site: Site, start_jd: float, end_jd: float, step_min: float = 30.0
) -> list[float]:
    """Upper culminations (hour angle 0) between two UTC Julian dates."""
    n = max(2, math.ceil((end_jd - start_jd) * 1440.0 / step_min) + 1)
    jd = np.linspace(start_jd, end_jd, n)
    ha = hour_angle(body, jd, site)
    # hour angle goes up through 0 (not the -180/180 wrap)
    idx = np.nonzero((ha[:-1] < 0) & (ha[1:] >= 0) & (ha[1:] - ha[:-1] < 90))[0]
    if not idx.size:
        return []
    found = _refine(lambda j: hour_angle(body, j, site), jd[idx], jd[idx + 1], ha[idx])
    return [float(j) for j in found]


def horizon_deg(body: Body) -> float:
    return SUN_HORIZON_DEG if body == SUN else PLANET_HORIZON_DEG


__all__ = [
    "SUN",
    "TWILIGHT_DEG",
    "Crossing",
    "airmass",
    "altaz",
    "crossings",
    "horizon_deg",
    "hour_angle",
    "jd_utc",
    "transits",
]
