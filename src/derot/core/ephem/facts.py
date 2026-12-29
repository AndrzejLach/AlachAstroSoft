"""Facts for imagers at a moment, beside the geometry: brightness, constellation, elongation, the
Moon, what the air does to the picture (refraction, colour dispersion), Mars' season and the next
half phase of Venus and Mercury. From the AlachPlanets page (docs/design/ephemeris-from-web.md)."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

import numpy as np
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import Site
from derot.core.ephem.sky import Arr, _observer, _times

INNER = (Planet.MERCURY, Planet.VENUS)
DICHOTOMY_DAYS = 600  # longer than Venus' synodic period
_SKYFIELD_NAME = {Planet.MERCURY: "mercury", Planet.VENUS: "venus", Planet.MARS: "mars barycenter"}


def _planet(planet: Planet) -> Any:
    name = _SKYFIELD_NAME.get(planet, f"{planet.value} barycenter")
    return kernels.load_planetary()[name]


def _earth(site: Site | None) -> Any:
    return kernels.load_planetary()["earth"] if site is None else _observer(site)


def refraction_arcmin(alt_deg: float) -> float:
    """How much the air lifts a body at an airless altitude: Saemundsson (1986), 10 C, 1010 hPa."""
    if alt_deg < -1.5:
        return 0.0
    return 1.02 / math.tan(math.radians(alt_deg + 10.3 / (alt_deg + 5.11)))


def mars_ls(jd: float) -> float:
    """Mars' areocentric solar longitude (deg): Allison & McEwen (2000), good to ~0.01 deg."""
    t = jd - 2451545.0
    m = math.radians(19.3871 + 0.52402073 * t)
    fms = 270.3871 + 0.524038496 * t
    amp = (0.0071, 0.0057, 0.0039, 0.0037, 0.0021, 0.0020, 0.0018)
    tau = (2.2353, 2.7543, 1.1177, 15.7866, 2.1354, 2.4694, 32.8493)
    phi = (49.409, 168.173, 191.837, 21.736, 15.704, 95.528, 49.095)
    pbs = sum(
        a * math.cos(math.radians(0.985626 * t / p + f))
        for a, p, f in zip(amp, tau, phi, strict=True)
    )
    eq = (
        (10.691 + 3.0e-7 * t) * math.sin(m)
        + 0.623 * math.sin(2 * m)
        + 0.050 * math.sin(3 * m)
        + 0.005 * math.sin(4 * m)
        + 0.0005 * math.sin(5 * m)
        + pbs
    )
    return (fms + eq) % 360.0


def mars_season(ls_deg: float) -> str:
    name = ("spring", "summer", "autumn", "winter")[int(ls_deg // 90) % 4]
    return f"northern {name}" + (" · dust storm season" if 180 <= ls_deg <= 330 else "")


def _illuminated(planet: Planet, jd: Arr) -> Arr:
    """Illuminated fraction of an inner planet, geocentric."""
    eph = kernels.load_planetary()
    t = _times(jd)
    app = eph["earth"].at(t).observe(_planet(planet)).apparent()
    out: Arr = np.asarray(app.fraction_illuminated(eph["sun"]), dtype=float)
    return out


@lru_cache(maxsize=32)
def next_dichotomy(planet: Planet, day_jd: int) -> float | None:
    """The next moment (UTC JD) after ``day_jd`` when the planet is half lit (geometric phase)."""
    jd = day_jd + np.arange(0.0, DICHOTOMY_DAYS + 1.0, 2.0)
    try:
        f = _illuminated(planet, jd) - 0.5
    except ValueError:  # the kernels end inside the span
        return None
    idx = np.nonzero(np.sign(f[:-1]) * np.sign(f[1:]) < 0)[0]
    if not idx.size:
        return None
    lo, hi = float(jd[idx[0]]), float(jd[idx[0] + 1])
    for _ in range(3):  # to well under a minute
        x = np.linspace(lo, hi, 33)
        fx = _illuminated(planet, x) - 0.5
        k = int(np.nonzero(np.sign(fx[:-1]) * np.sign(fx[1:]) <= 0)[0][0])
        lo, hi = float(x[k]), float(x[k + 1])
    return (lo + hi) / 2


@lru_cache(maxsize=1)
def _constellations() -> Any:
    from skyfield.api import load_constellation_map

    return load_constellation_map()


@lru_cache(maxsize=1)
def _constellation_names() -> dict[str, str]:
    from skyfield.api import load_constellation_names

    return dict(load_constellation_names())


def moon_at(planet: Planet, t: Time, site: Site | None) -> dict[str, float | None]:
    """The Moon: lit fraction, altitude (with a site) and distance from the planet on the sky."""
    eph = kernels.load_planetary()
    ts = _times(float(t.utc.jd))
    obs = _earth(site).at(ts)
    moon = obs.observe(eph["moon"]).apparent()
    alt = None if site is None else float(moon.altaz()[0].degrees[0])
    away = moon.separation_from(obs.observe(_planet(planet)).apparent()).degrees[0]
    return {
        "lit": round(float(moon.fraction_illuminated(eph["sun"])[0]), 3),
        "alt_deg": None if alt is None else round(alt, 1),
        "away_deg": round(float(away), 1),
    }


def sky_map(t: Time, site: Site) -> list[dict[str, Any]]:
    """Airless altitude and azimuth of the Sun, the Moon and every planet (the whole-sky map)."""
    eph = kernels.load_planetary()
    obs = _observer(site).at(_times(float(t.utc.jd)))
    out = []
    bodies = [("sun", eph["sun"]), ("moon", eph["moon"]), *((p.value, _planet(p)) for p in Planet)]
    for name, target in bodies:
        alt, az, _ = obs.observe(target).apparent().altaz()
        out.append(
            {"name": name, "alt": round(float(alt.degrees[0]), 2),
             "az": round(float(az.degrees[0]), 2)}
        )  # fmt: skip
    return out


@lru_cache(maxsize=1)
def stars() -> dict[str, Any]:
    """The brightest stars (J2000), for the backgrounds; see the file's ``source``."""
    import json
    from importlib.resources import files

    text = files("derot.core.ephem").joinpath("stars.json").read_text()
    out: dict[str, Any] = json.loads(text)
    return out


def facts(
    planet: Planet, t: Time, site: Site | None = None, alt_deg: float | None = None
) -> dict[str, Any]:
    """The facts of one moment. ``alt_deg``: the planet's airless altitude, for the air's part."""
    from skyfield.magnitudelib import planetary_magnitude

    from derot.core.capture.equipment import dispersion_arcsec

    eph = kernels.load_planetary()
    jd = float(t.utc.jd)
    e = eph["earth"].at(_times(jd))
    p, sun = e.observe(_planet(planet)), e.observe(eph["sun"]).apparent()
    app = p.apparent()
    with np.errstate(invalid="ignore"):
        mag = float(np.atleast_1d(planetary_magnitude(p))[0])
    abbr = str(np.atleast_1d(_constellations()(app))[0])
    sep = float(app.separation_from(sun).degrees[0])
    ra_p, ra_s = (float(x.radec("date")[0].hours[0]) * 15.0 for x in (app, sun))
    out: dict[str, Any] = {
        "magnitude": None if math.isnan(mag) else round(mag, 2),
        "constellation": _constellation_names().get(abbr, abbr),
        "elongation": {
            "deg": round(sep, 1),
            "side": "east" if (ra_p - ra_s) % 360.0 < 180.0 else "west",
        },
        "moon": moon_at(planet, t, site),
        # J2000, for the stars behind the planet
        "ra_deg": round(float(p.radec()[0].hours[0]) * 15.0, 5),
        "dec_deg": round(float(p.radec()[1].degrees[0]), 5),
        "refraction_arcmin": None,
        "dispersion_arcsec": None,
        "mars": None,
        "dichotomy": None,
    }
    if site is not None and alt_deg is not None and alt_deg > 0:
        out["refraction_arcmin"] = round(refraction_arcmin(alt_deg), 2)
        out["dispersion_arcsec"] = round(
            dispersion_arcsec(alt_deg, elevation_m=site.elevation_m), 2
        )
    if planet is Planet.MARS:
        ls = mars_ls(float(t.tt.jd))
        out["mars"] = {"ls_deg": round(ls, 1), "season": mars_season(ls)}
    if planet in INNER:
        d = next_dichotomy(planet, math.floor(jd))
        if d is not None:
            out["dichotomy"] = str(Time(d, format="jd", scale="utc").isot)[:16] + "Z"
    return out


__all__ = [
    "facts",
    "mars_ls",
    "mars_season",
    "moon_at",
    "next_dichotomy",
    "refraction_arcmin",
    "sky_map",
    "stars",
]
