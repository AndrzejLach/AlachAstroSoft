"""Ephemeris packs for the web page (docs/design/ephemeris-web.md).

A pack holds, for one planet over a span of UTC Julian dates, Chebyshev fits of every quantity the
page needs that does not depend on the observer's site (geocentric, from the Horizons-tested core):
the planet's apparent RA/Dec of date and distance, diameters, CM in every longitude system, P,
De, Ds, phase, bright limb, Saturn's ring tilt; the Sun's apparent RA/Dec of date; GAST minus the
IAU 1982 GMST formula of UTC (so the browser gets sidereal time exactly as Skyfield has it); and
each moon's offset from the planet (x along the equator +east, y along the projected pole +north,
depth = farther than the planet, all in equatorial radii). The moon events of the span (core
event finder, exact contacts) ride along as a list. The browser adds only the site.

Format: ``<stem>.json`` (header, quantities with their segment layout, events) and ``<stem>.bin``
(little-endian float32 coefficients). Segment i of a quantity covers
[start + i*seg, start + (i+1)*seg) and holds ``ncoef`` Chebyshev coefficients (c0 not halved).
Angles that wrap are unwrapped within a segment; the browser takes them mod 360.
"""

from __future__ import annotations

import json
import math
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.ephem import kernels
from derot.core.ephem.bodies import MOONS, PLANETS, SATURN_RINGS, Planet
from derot.core.ephem.events import double_shadows, moon_events, moon_offsets
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.rings import saturn_rings

Arr = NDArray[np.float64]
PACK_VERSION = 1

GEOM_SEG_DAYS = 1.0
GEOM_NCOEF = 10
MOON_NCOEF = 12

# Orbital periods (days), only to choose segment lengths: P/6, between 1/8 and 2 days.
MOON_PERIOD_D = {
    "Io": 1.769, "Europa": 3.551, "Ganymede": 7.155, "Callisto": 16.689,
    "Mimas": 0.942, "Enceladus": 1.370, "Tethys": 1.888, "Dione": 2.737, "Rhea": 4.518,
    "Titan": 15.945, "Hyperion": 21.28, "Iapetus": 79.32,
    "Phobos": 0.319, "Deimos": 1.262,
    "Miranda": 1.413, "Ariel": 2.520, "Umbriel": 4.144, "Titania": 8.706, "Oberon": 13.463,
    "Triton": 5.877,
}  # fmt: skip

# Planets whose moons go into the packs (the page's disc and moon chart).
MOON_PLANETS = (Planet.MARS, Planet.JUPITER, Planet.SATURN, Planet.URANUS, Planet.NEPTUNE)
# Planets with moon events (transits, shadows, occultations, eclipses): all with moons. Uranus' and
# Neptune's moons only pass the planet near its equinoxes (none 2025-2028), so their lists are empty.
EVENT_PLANETS = MOON_PLANETS


def gmst_formula_hours(jd_utc: Arr) -> Arr:
    """The page's sidereal time formula (IAU 1982, linear part), fed with UTC."""
    out: Arr = (18.697374558 + 24.06570982441908 * (jd_utc - 2451545.0)) % 24.0
    return out


def cheb_nodes(n: int) -> Arr:
    out: Arr = np.cos(np.pi * (np.arange(n) + 0.5) / n)
    return out


def cheb_fit(values: Arr) -> Arr:
    """Coefficients from values at ``cheb_nodes(n)`` (rows = segments, columns = nodes)."""
    n = values.shape[-1]
    k = np.arange(n) + 0.5
    basis = np.cos(np.pi * np.outer(np.arange(n), k) / n)  # (j, k)
    c: Arr = 2.0 / n * values @ basis.T
    c[..., 0] /= 2.0
    return c


def cheb_eval(coefs: Arr, x: float) -> float:
    """Clenshaw, x in [-1, 1] (the browser does the same)."""
    b1 = b2 = 0.0
    for c in coefs[:0:-1]:
        b1, b2 = 2.0 * x * b1 - b2 + float(c), b1
    return x * b1 - b2 + float(coefs[0])


@dataclass
class Quantity:
    name: str
    seg_days: float
    ncoef: int
    coefs: Arr  # (nseg, ncoef)
    wrap: bool = False

    def header(self, offset: int) -> dict[str, Any]:
        return {
            "seg": self.seg_days,
            "n": self.ncoef,
            "nseg": int(self.coefs.shape[0]),
            "offset": offset,
            "wrap": self.wrap,
        }


def _node_times(start: float, end: float, seg: float, n: int) -> tuple[Arr, int]:
    nseg = max(1, math.ceil((end - start) / seg - 1e-9))
    mids = start + (np.arange(nseg) + 0.5) * seg
    t: Arr = mids[:, None] + cheb_nodes(n)[None, :] * seg / 2.0
    return t, nseg


def _fit(name: str, t: Arr, values: Arr, seg: float, wrap: bool = False) -> Quantity:
    v = np.asarray(values, dtype=float).reshape(t.shape)
    if wrap:  # nodes run from the segment's end to its start (cos): unwrap in time order
        v = np.rad2deg(np.unwrap(np.deg2rad(v[:, ::-1]), axis=1))[:, ::-1]
    return Quantity(name, seg, t.shape[1], cheb_fit(v), wrap)


def _sun_and_sidereal(jd: Arr) -> dict[str, Arr]:
    """The Sun's geocentric apparent RA/Dec of date (deg) and GAST - formula (seconds)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        t = kernels.timescale().from_astropy(Time(jd, format="jd", scale="utc"))
    eph = kernels.load_planetary()
    app = eph["earth"].at(t).observe(eph["sun"]).apparent()
    ra, dec, dist = app.radec(epoch="date")
    gast = np.asarray(t.gast, dtype=float)
    d = (gast - gmst_formula_hours(jd) + 12.0) % 24.0 - 12.0
    return {
        "sun_ra": np.asarray(ra.hours, dtype=float) * 15.0,
        "sun_dec": np.asarray(dec.degrees, dtype=float),
        "sun_dist": np.asarray(dist.au, dtype=float),
        "dgast": d * 3600.0,
    }


GEOM_FIELDS: dict[str, tuple[Callable[[Any], float], bool]] = {
    "ra": (lambda g: g.ra_deg, True),
    "dec": (lambda g: g.dec_deg, False),
    "dist": (lambda g: g.distance_au, False),
    "sundist": (lambda g: g.sun_distance_au, False),
    "eqd": (lambda g: g.eq_diameter_arcsec, False),
    "pold": (lambda g: g.polar_diameter_arcsec, False),
    "P": (lambda g: g.pole_pa_deg, True),
    "De": (lambda g: g.de_graphic_deg, False),
    "Ds": (lambda g: g.ds_graphic_deg, False),
    "phase": (lambda g: g.phase_angle_deg, False),
    "illum": (lambda g: g.illuminated_fraction, False),
    "blimb": (lambda g: g.bright_limb_pa_deg, True),
}


def geometry_quantities(
    planet: Planet, start: float, end: float, progress: Callable[[str], None] | None = None
) -> list[Quantity]:
    t, _ = _node_times(start, end, GEOM_SEG_DAYS, GEOM_NCOEF)
    flat = t.ravel()
    rows: dict[str, list[float]] = {k: [] for k in GEOM_FIELDS}
    cms: dict[str, list[float]] = {}
    ring_b: list[float] = []
    for i, jd in enumerate(flat):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            g = planet_geometry(planet, Time(float(jd), format="jd", scale="utc"))
        for k, (get, _wrap) in GEOM_FIELDS.items():
            rows[k].append(float(get(g)))
        for s, v in g.cm_deg.items():
            cms.setdefault(s, []).append(float(v))
        if planet is Planet.SATURN:
            ring_b.append(float(saturn_rings(g).b_earth_deg))
        if progress and i % 500 == 0:
            progress(f"{planet.value} geometry {i}/{flat.size}")
    out = [
        _fit(k, t, np.array(rows[k]), GEOM_SEG_DAYS, wrap) for k, (_g, wrap) in GEOM_FIELDS.items()
    ]
    out += [_fit(f"cm_{s}", t, np.array(v), GEOM_SEG_DAYS, True) for s, v in cms.items()]
    if ring_b:
        out.append(_fit("ringB", t, np.array(ring_b), GEOM_SEG_DAYS))
    sun = _sun_and_sidereal(flat)
    for name, arr in sun.items():
        out.append(_fit(name, t, arr, GEOM_SEG_DAYS, wrap=(name == "sun_ra")))
    return out


def moon_depth(planet: Planet, jd_utc: Arr) -> dict[str, Arr]:
    """Each moon's distance beyond the planet (equatorial radii, + = farther), light-time
    corrected like ``moon_offsets``' ``behind`` flag."""
    from derot.core.ephem.geometry import planet_vector, satellite_segment

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        t = kernels.timescale().from_astropy(Time(jd_utc, format="jd", scale="utc"))
    eph = kernels.load_planetary()
    earth = eph["earth"].at(t)
    pd = np.asarray(earth.observe(planet_vector(planet)).distance().km, dtype=float)
    data = PLANETS[planet]
    out: dict[str, Arr] = {}
    for moon in MOONS.get(planet, []):
        seg = satellite_segment(planet, moon.naif_id)
        if seg is None:
            continue
        md = np.asarray(earth.observe(eph[data.barycenter_id] + seg).distance().km, dtype=float)
        out[moon.name] = (md - pd) / data.equatorial_radius_km
    return out


def moon_quantities(planet: Planet, start: float, end: float) -> list[Quantity]:
    out: list[Quantity] = []
    for moon in MOONS.get(planet, []):
        period = MOON_PERIOD_D.get(moon.name)
        if period is None:
            continue
        seg = min(2.0, max(0.125, period / 6.0))
        seg = 1.0 / round(1.0 / seg) if seg < 1 else round(seg)  # whole fractions of a day
        t, _ = _node_times(start, end, seg, MOON_NCOEF)
        flat = t.ravel()
        offs = moon_offsets(planet, flat).get(moon.name)
        if offs is None:
            continue
        depth = moon_depth(planet, flat)[moon.name]
        for axis, v in (("x", offs["x"]), ("y", offs["y"]), ("z", depth)):
            out.append(_fit(f"moon_{moon.name}_{axis}", t, v, seg))
    return out


def event_list(planet: Planet, start: float, end: float) -> list[dict[str, Any]]:
    """Moon events (and double shadows) that start in [start, end), compact."""
    if planet not in EVENT_PLANETS:
        return []
    evs = moon_events(planet, start - 0.5, end + 0.5)
    evs = evs + double_shadows(evs)
    out = []
    for e in sorted(evs, key=lambda e: e.start.jd_utc):
        if not (start <= e.start.jd_utc < end):
            continue
        d: dict[str, Any] = {
            "k": e.kind.value,
            "m": list(e.moons),
            "a": round(e.start.jd_utc, 7),
            "b": round(e.end.jd_utc, 7),
        }
        if e.start.hidden:
            d["ha"] = 1
        if e.end.hidden:
            d["hb"] = 1
        if e.note:
            d["note"] = e.note
        out.append(d)
    return out


def planet_info(planet: Planet) -> dict[str, Any]:
    data = PLANETS[planet]
    info: dict[str, Any] = {
        "name": planet.value,
        "eq_radius_km": data.equatorial_radius_km,
        "polar_radius_km": data.polar_radius_km,
        "moons": [
            {"name": m.name, "radius_km": m.radius_km}
            for m in MOONS.get(planet, [])
            if planet in MOON_PLANETS and m.name in MOON_PERIOD_D
        ],
    }
    if planet is Planet.SATURN:
        info["rings_km"] = {r.name: [r.inner_km, r.outer_km] for r in SATURN_RINGS}
    return info


def build_pack(
    planet: Planet,
    start: float,
    end: float,
    out_dir: Path,
    stem: str,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Write ``<out_dir>/<stem>.json`` + ``.bin`` for [start, end) (UTC JD)."""
    qs = geometry_quantities(planet, start, end, progress)
    if planet in MOON_PLANETS:
        qs += moon_quantities(planet, start, end)
    out_dir.mkdir(parents=True, exist_ok=True)
    offset = 0
    header: dict[str, Any] = {
        "version": PACK_VERSION,
        "planet": planet.value,
        "start": start,
        "end": end,
        "info": planet_info(planet),
        "q": {},
    }
    chunks = []
    for q in qs:
        header["q"][q.name] = q.header(offset)
        flat = q.coefs.astype("<f4").ravel()
        chunks.append(flat.tobytes())
        offset += flat.size
    header["events"] = event_list(planet, start, end)
    (out_dir / f"{stem}.bin").write_bytes(b"".join(chunks))
    path = out_dir / f"{stem}.json"
    path.write_text(json.dumps(header, separators=(",", ":")))
    return path


class Pack:
    """Read a pack back (tests): the same evaluation as the browser's."""

    def __init__(self, json_path: Path) -> None:
        self.h = json.loads(json_path.read_text())
        self.data = np.frombuffer(json_path.with_suffix(".bin").read_bytes(), dtype="<f4")

    def value(self, name: str, jd: float) -> float:
        q = self.h["q"][name]
        start = float(self.h["start"])
        i = min(q["nseg"] - 1, max(0, math.floor((jd - start) / q["seg"])))
        x = 2.0 * (jd - (start + (i + 0.5) * q["seg"])) / q["seg"]
        c = self.data[q["offset"] + i * q["n"] : q["offset"] + (i + 1) * q["n"]].astype(float)
        v = cheb_eval(c, x)
        return v % 360.0 if q["wrap"] else v


def year_bounds(year: int) -> tuple[float, float]:
    a = float(Time(f"{year}-01-01T00:00:00", scale="utc").jd)
    b = float(Time(f"{year + 1}-01-01T00:00:00", scale="utc").jd)
    return a, b


__all__ = [
    "MOON_PLANETS",
    "PACK_VERSION",
    "Pack",
    "build_pack",
    "cheb_eval",
    "cheb_fit",
    "cheb_nodes",
    "event_list",
    "geometry_quantities",
    "gmst_formula_hours",
    "moon_depth",
    "moon_quantities",
    "planet_info",
    "year_bounds",
]
