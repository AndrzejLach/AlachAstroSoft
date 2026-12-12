"""Moon events of a planet (docs/design/ephemeris-visual.md §4): transits, shadow transits,
occultations and eclipses, double shadow transits, and Jupiter's Great Red Spot on the CM.

How the times are found:

1. A vectorised state model on a 2-minute grid (one Skyfield call per moon for all epochs). It is
   the same geometry as ``moons.moon_positions`` (light-time, aberration, the planet's spheroid,
   the Sun seen from the planet at emission time with its aberration), written for arrays.
2. Every change of state is bisected with the same model to 1 s, for all edges at once.

Conventions (IMCCE's, owner's decisions): contacts are the moon's (or the umbra's) centre on the
limb; a point Sun casts the shadow (its edge = the middle of the penumbra); times are UTC here
(IMCCE prints TT). A contact hidden by another phenomenon (an eclipse starting while the moon is
behind the planet) is kept but marked ``hidden``: IMCCE lists only the visible ones.

Event times do not depend on the site (topocentric parallax moves planet and moons alike, well
under 0.01"); altitudes and visibility do.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.ephem import kernels
from derot.core.ephem.bodies import MOONS, PLANETS, SATURN_RINGS, Planet
from derot.core.ephem.geometry import (
    C_KM_S,
    J2000_TDB_JD,
    Site,
    body_matrix,
    planet_vector,
    satellite_segment,
)
from derot.core.ephem.rotation import JUPITER_II, iau_pole_w

Arr = NDArray[np.float64]
Mask = NDArray[np.bool_]

GRID_MIN = 2.0  # coarse grid; the shortest Galilean events last tens of minutes
REFINE_S = 1.0
CHUNK_DAYS = 16.0  # the pole is taken as fixed within a chunk (moves < 1e-4 deg)
PAD_DAYS = 0.75  # scan beyond the window so events in progress at its ends are whole


class EventKind(StrEnum):
    TRANSIT = "transit"
    SHADOW = "shadow"
    OCCULTATION = "occultation"
    ECLIPSE = "eclipse"
    DOUBLE_SHADOW = "double-shadow"
    GRS = "grs"
    RING_OCCULTATION = "ring-occultation"  # Saturn: the moon behind (or seen through) the rings
    RING_SHADOW = "ring-shadow"  # Saturn: the moon's shadow on the rings
    MUTUAL_OCCULTATION = "mutual-occultation"  # Jupiter: one moon in front of another
    MUTUAL_ECLIPSE = "mutual-eclipse"  # Jupiter: one moon's shadow on another


# IMCCE's codes (start, end) for the moon events
IMCCE_CODES = {
    EventKind.TRANSIT: ("TR I", "TR E"),
    EventKind.SHADOW: ("SH I", "SH E"),
    EventKind.OCCULTATION: ("OC D", "OC R"),
    EventKind.ECLIPSE: ("EC D", "EC R"),
}
MOON_KINDS = (EventKind.TRANSIT, EventKind.SHADOW, EventKind.OCCULTATION, EventKind.ECLIPSE)
RING_KINDS = (EventKind.RING_OCCULTATION, EventKind.RING_SHADOW)
MUTUAL_KINDS = (EventKind.MUTUAL_OCCULTATION, EventKind.MUTUAL_ECLIPSE)
RING_MIN_OPENING_DEG = 1.0  # rings closer to edge-on (from Earth / the Sun) hide and catch nothing


@dataclass
class EventEnd:
    jd_utc: float
    hidden: bool = False  # the contact cannot be seen (behind the planet / in its shadow)
    planet_alt_deg: float | None = None
    sun_alt_deg: float | None = None
    observable: bool | None = None  # None: no site

    @property
    def time(self) -> Time:
        return Time(self.jd_utc, format="jd", scale="utc")


@dataclass
class Event:
    planet: Planet
    kind: EventKind
    moons: tuple[str, ...]  # one moon; two or more for a double shadow; none for the GRS
    start: EventEnd
    end: EventEnd
    observable: str = "unknown"  # all | part | none | unknown (no site)
    mid_cm_deg: dict[str, float] = field(default_factory=dict)
    note: str = ""
    peak_jd_utc: float | None = None  # mutual events: greatest phase

    @property
    def id(self) -> str:
        who = "+".join(self.moons) or "GRS"
        t = Time(self.start.jd_utc, format="jd", scale="utc").isot[:16]
        return f"{self.planet.value}:{who}:{self.kind.value}:{t}"

    @property
    def minutes(self) -> float:
        return (self.end.jd_utc - self.start.jd_utc) * 1440.0


# -- the vectorised state model ----------------------------------------------------------------


@dataclass
class _Frame:
    """Planet-side vectors for an array of observation times (ICRF, km)."""

    jd_tt: Arr
    t: Any  # Skyfield Time (observation)
    t_emit: Any
    u_app: Arr  # (3, N) observer -> planet, apparent
    u_geo: Arr  # (3, N) light-time only
    dist: Arr  # (N,) km
    planet_emit: Arr  # (3, N) planet at emission (barycentric)
    sun_rel: Arr  # (3, N) Sun from the planet, at emission, with aberration
    pole: Arr  # (3,)
    m0: Arr  # ICRF -> pole frame with W = 0
    d_emit: Arr


def _unit(v: Arr) -> Arr:
    out: Arr = v / np.linalg.norm(v, axis=0)
    return out


def _frame(planet: Planet, jd_tt: Arr) -> _Frame:
    ts = kernels.timescale()
    eph = kernels.load_planetary()
    t = ts.tt_jd(jd_tt)
    pvf = planet_vector(planet)
    astro = eph["earth"].at(t).observe(pvf)
    app = astro.apparent()
    tau = np.asarray(astro.light_time, dtype=float)
    t_emit = ts.tdb_jd(np.asarray(t.tdb, dtype=float) - tau)
    p_at = pvf.at(t_emit)
    sun_vec = np.asarray(p_at.observe(eph["sun"]).position.km, dtype=float)
    v = np.asarray(p_at.velocity.km_per_s, dtype=float)
    sun_rel = (_unit(sun_vec) + v / C_KM_S) * np.linalg.norm(sun_vec, axis=0)
    d_emit = np.asarray(t_emit.tdb, dtype=float) - J2000_TDB_JD
    pw = iau_pole_w(planet, float(np.median(d_emit)))
    ra, dec = math.radians(pw.ra_deg), math.radians(pw.dec_deg)
    pole = np.array([math.cos(dec) * math.cos(ra), math.cos(dec) * math.sin(ra), math.sin(dec)])
    return _Frame(
        jd_tt,
        t,
        t_emit,
        _unit(np.asarray(app.position.km, dtype=float)),
        _unit(np.asarray(astro.position.km, dtype=float)),
        np.asarray(astro.distance().km, dtype=float),
        np.asarray(p_at.position.km, dtype=float),
        sun_rel,
        pole,
        np.asarray(body_matrix(pw.ra_deg, pw.dec_deg, 0.0), dtype=float),
        d_emit,
    )


def _ray_hits(origin: Arr, direction: Arr, pole: Arr, a: float, c: float) -> tuple[Mask, Arr]:
    """Rays (3, N) against the spheroid: hit (forward) and the first hit point (km)."""
    k = 1.0 / c - 1.0 / a

    def scale(x: Arr) -> Arr:
        out: Arr = x / a + k * (pole @ x) * pole[:, None]
        return out

    o, d = scale(origin), scale(direction)
    qa = np.einsum("ij,ij->j", d, d)
    qb = 2.0 * np.einsum("ij,ij->j", o, d)
    qc = np.einsum("ij,ij->j", o, o) - 1.0
    disc = qb * qb - 4 * qa * qc
    lam = (-qb - np.sqrt(np.clip(disc, 0.0, None))) / (2 * qa)
    hit = (disc >= 0) & (lam > 0)
    return hit, origin + lam * direction


def _plane_hit(origin: Arr, direction: Arr, pole: Arr) -> tuple[Arr, Arr]:
    """Rays (3, N) against the equatorial (ring) plane: distance along the ray, hit point (km)."""
    with np.errstate(divide="ignore", invalid="ignore"):
        lam = -(pole @ origin) / (pole @ direction)
    return lam, origin + lam * direction


def _ring_states(
    rel: Arr, away: Arr, inside: Mask, f: _Frame, a: float, c: float
) -> tuple[dict[EventKind, Mask], dict[EventKind, Arr]]:
    """The moon behind the rings / its shadow on the rings, and the ring radius (km) where."""
    lo, hi = SATURN_RINGS[0].inner_km, SATURN_RINGS[-1].outer_km
    min_sin = math.sin(math.radians(RING_MIN_OPENING_DEG))
    open_earth = np.abs(f.pole @ f.u_geo) > min_sin
    open_sun = np.abs(f.pole @ _unit(f.sun_rel)) > min_sin
    # behind: the line of sight from the moon to Earth crosses the ring plane within the rings
    lam, p = _plane_hit(rel, -f.u_geo, f.pole)
    r_occ = np.linalg.norm(p, axis=0)
    occ = open_earth & (lam > 0) & (r_occ > lo) & (r_occ < hi) & ~inside
    # shadow: the anti-Sun ray from the moon reaches the rings before the globe, where the rings are
    # seen (not behind the globe) and sunlit (not in the globe's shadow)
    lam_s, q = _plane_hit(rel, away, f.pole)
    r_sh = np.linalg.norm(q, axis=0)
    globe_hit, gpt = _ray_hits(rel, away, f.pole, a, c)
    first = ~globe_hit | (lam_s < np.linalg.norm(gpt - rel, axis=0))
    hidden, _ = _ray_hits(q, -f.u_geo, f.pole, a, c)
    dark, _ = _ray_hits(q, _unit(f.sun_rel), f.pole, a, c)
    sh = open_earth & open_sun & (lam_s > 0) & (r_sh > lo) & (r_sh < hi) & first & ~hidden & ~dark
    return (
        {EventKind.RING_OCCULTATION: occ, EventKind.RING_SHADOW: sh},
        {EventKind.RING_OCCULTATION: r_occ, EventKind.RING_SHADOW: r_sh},
    )


def ring_name(radius_km: float) -> str:
    for ring in SATURN_RINGS:
        if ring.inner_km <= radius_km < ring.outer_km:
            return ring.name
    return ""


def _moon_states(
    planet: Planet, f: _Frame, radii: dict[str, dict[EventKind, Arr]] | None = None
) -> dict[str, dict[EventKind, Mask]]:
    """In transit / occulted / shadow on the visible disc / eclipsed, per moon, at f's times;
    for Saturn also behind the rings and shadow on the rings (ring radii into ``radii``)."""
    eph = kernels.load_planetary()
    data = PLANETS[planet]
    a, c = data.equatorial_radius_km, data.polar_radius_km
    e2 = 1.0 - (c / a) ** 2
    # the planet frame on the sky: projected pole, and the apparent flattening (from De)
    npole = f.pole[:, None] - (f.pole @ f.u_app) * f.u_app
    npole = _unit(npole)
    eq = np.cross(npole.T, f.u_app.T).T
    sin_de = f.pole @ (-f.u_geo)
    ratio = np.sqrt(1.0 - e2 * (1.0 - sin_de**2))
    r_ang = np.arcsin(a / f.dist)
    out: dict[str, dict[EventKind, Mask]] = {}
    for moon in MOONS.get(planet, []):
        seg = satellite_segment(planet, moon.naif_id)
        if seg is None:
            continue
        mvf = eph[data.barycenter_id] + seg
        m_astro = eph["earth"].at(f.t).observe(mvf)
        um = _unit(np.asarray(m_astro.apparent().position.km, dtype=float))
        # gnomonic offset about the planet's apparent centre, in radians
        off = um / np.einsum("ij,ij->j", um, f.u_app) - f.u_app
        x = np.einsum("ij,ij->j", off, eq) / np.tan(r_ang)
        y = np.einsum("ij,ij->j", off, npole) / np.tan(r_ang)
        # moons.py compares arcsec offsets with the radius in arcsec: tan(r) ~ r to 1e-9
        inside = x**2 + (y / ratio) ** 2 < 1.0
        behind = np.asarray(m_astro.distance().km, dtype=float) > f.dist
        rel = np.asarray(mvf.at(f.t_emit).position.km, dtype=float) - f.planet_emit
        away = _unit(rel - f.sun_rel)
        eclipsed, _ = _ray_hits(rel, -away, f.pole, a, c)
        shadow_hit, pt = _ray_hits(rel, away, f.pole, a, c)
        facing = np.einsum("ij,ij->j", pt, -f.u_geo) > 0
        out[moon.name] = {
            EventKind.TRANSIT: inside & ~behind,
            EventKind.OCCULTATION: inside & behind,
            EventKind.SHADOW: shadow_hit & facing,
            EventKind.ECLIPSE: eclipsed,
        }
        if planet is Planet.SATURN:
            states, r = _ring_states(rel, away, inside, f, a, c)
            out[moon.name].update(states)
            if radii is not None:
                radii[moon.name] = r
    return out


def moon_offsets(planet: Planet, jd_utc: Arr) -> dict[str, dict[str, Arr]]:
    """Every moon's offset from the planet over an array of times (the moon strip, E4), in
    equatorial radii: ``x`` along the planet's equator (+ = east), ``y`` along its projected pole
    (+ = north), ``east`` / ``north`` on the sky; ``behind`` (farther than the planet) and
    ``hidden`` (behind the disc, or eclipsed by the planet)."""
    jd_tt = np.array([_utc_to_tt(float(t)) for t in jd_utc[:1]]) + (jd_utc - jd_utc[0])
    f = _frame(planet, jd_tt)
    eph = kernels.load_planetary()
    data = PLANETS[planet]
    a, c = data.equatorial_radius_km, data.polar_radius_km
    e2 = 1.0 - (c / a) ** 2
    npole = _unit(f.pole[:, None] - (f.pole @ f.u_app) * f.u_app)
    eq = np.cross(npole.T, f.u_app.T).T
    # sky north (true of date, as P is measured) and east at the planet
    z = np.asarray(f.t.M, dtype=float)[2]  # the date's pole in ICRF, (3, N)
    north = _unit(z - np.einsum("ij,ij->j", z, f.u_app) * f.u_app)
    east = np.cross(north.T, f.u_app.T).T
    sin_de = f.pole @ (-f.u_geo)
    ratio = np.sqrt(1.0 - e2 * (1.0 - sin_de**2))
    tan_r = np.tan(np.arcsin(a / f.dist))
    out: dict[str, dict[str, Arr]] = {}
    for moon in MOONS.get(planet, []):
        seg = satellite_segment(planet, moon.naif_id)
        if seg is None:
            continue
        mvf = eph[data.barycenter_id] + seg
        m_astro = eph["earth"].at(f.t).observe(mvf)
        um = _unit(np.asarray(m_astro.apparent().position.km, dtype=float))
        off = um / np.einsum("ij,ij->j", um, f.u_app) - f.u_app
        x = np.einsum("ij,ij->j", off, eq) / tan_r
        y = np.einsum("ij,ij->j", off, npole) / tan_r
        behind = np.asarray(m_astro.distance().km, dtype=float) > f.dist
        rel = np.asarray(mvf.at(f.t_emit).position.km, dtype=float) - f.planet_emit
        eclipsed, _ = _ray_hits(rel, -_unit(rel - f.sun_rel), f.pole, a, c)
        out[moon.name] = {
            "x": x,
            "y": y,
            "east": np.einsum("ij,ij->j", off, east) / tan_r,
            "north": np.einsum("ij,ij->j", off, north) / tan_r,
            "behind": behind.astype(float),
            "hidden": ((x**2 + (y / ratio) ** 2 < 1.0) & behind | eclipsed).astype(float),
        }
    return out


def strip_report(
    planet: Planet, start_utc: float, end_utc: float, step_min: float = 5.0
) -> dict[str, Any]:
    """The moon strip of a night, JSON-ready (offsets rounded to 0.001 radii)."""
    jd = np.arange(start_utc, end_utc + 1e-9, step_min / 1440.0)
    offs = moon_offsets(planet, jd)
    data = PLANETS[planet]
    ring = (
        SATURN_RINGS[-1].outer_km / data.equatorial_radius_km if planet is Planet.SATURN else None
    )
    return {
        "planet": planet.value,
        "times": [Time(t, format="jd", scale="utc").isot[:19] + "Z" for t in jd],
        "step_min": step_min,
        "ring_outer_radii": ring,
        "polar_ratio": data.polar_radius_km / data.equatorial_radius_km,
        "moons": [
            {"name": name, **{k: [round(float(v), 3) for v in arr] for k, arr in o.items()}}
            for name, o in offs.items()
        ],
    }


def _states_at(planet: Planet, jd_tt: Arr) -> dict[str, dict[EventKind, Mask]]:
    return _moon_states(planet, _frame(planet, jd_tt))


@dataclass
class _Edge:
    moon: str
    kind: EventKind
    rising: bool  # the state turns on
    lo: float  # TT JD, state as before
    hi: float  # TT JD, state as after


def _refine(planet: Planet, edges: list[_Edge]) -> None:
    """Bisect every edge to REFINE_S with the same model, all edges at once."""
    if not edges:
        return
    lo = np.array([e.lo for e in edges])
    hi = np.array([e.hi for e in edges])
    while float(np.max(hi - lo)) * 86400.0 > REFINE_S:
        mid = (lo + hi) / 2
        st = _states_at(planet, mid)
        on = np.array([st[e.moon][e.kind][i] for i, e in enumerate(edges)])
        rising = np.array([e.rising for e in edges])
        after = on == rising  # mid is already past the change
        hi = np.where(after, mid, hi)
        lo = np.where(after, lo, mid)
    for e, a, b in zip(edges, lo, hi, strict=True):
        e.lo, e.hi = float(a), float(b)


def _tt_to_utc(jd_tt: float) -> float:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return float(Time(jd_tt, format="jd", scale="tt").utc.jd)


def _utc_to_tt(jd_utc: float) -> float:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return float(Time(jd_utc, format="jd", scale="utc").tt.jd)


def moon_events(planet: Planet, start_utc: float, end_utc: float) -> list[Event]:
    """Transits, shadow transits, occultations and eclipses that overlap [start, end] (UTC JD)."""
    if planet not in MOONS:
        return []
    t0, t1 = _utc_to_tt(start_utc) - PAD_DAYS, _utc_to_tt(end_utc) + PAD_DAYS
    step = GRID_MIN / 1440.0
    edges: list[_Edge] = []
    first: dict[tuple[str, EventKind], bool] = {}
    c0 = t0
    while c0 < t1:
        c1 = min(c0 + CHUNK_DAYS, t1)
        jd = np.arange(c0, c1 + step / 2, step)
        st = _states_at(planet, jd)
        for moon, kinds in st.items():
            for kind, on in kinds.items():
                first.setdefault((moon, kind), bool(on[0]))
                for i in np.nonzero(on[1:] != on[:-1])[0]:
                    edges.append(_Edge(moon, kind, bool(on[i + 1]), float(jd[i]), float(jd[i + 1])))
        c0 = c1  # the next chunk starts on this one's last epoch, so no change is lost
    # chunks share their boundary epoch: drop duplicates
    uniq = {(e.moon, e.kind, round(e.lo * 1440)): e for e in edges}
    edges = sorted(uniq.values(), key=lambda e: e.lo)
    _refine(planet, edges)
    # pair edges into intervals per moon and kind
    events: list[Event] = []
    by: dict[tuple[str, EventKind], list[_Edge]] = {}
    for e in edges:
        by.setdefault((e.moon, e.kind), []).append(e)
    for (moon, kind), es in by.items():
        open_at: float | None = None
        for e in es:
            if e.rising:
                open_at = e.hi
            elif open_at is not None:
                events.append(
                    Event(
                        planet,
                        kind,
                        (moon,),
                        EventEnd(_tt_to_utc(open_at)),
                        EventEnd(_tt_to_utc(e.hi)),
                    )
                )
                open_at = None
    events = [e for e in events if e.end.jd_utc >= start_utc and e.start.jd_utc <= end_utc]
    _ring_notes(planet, events)
    _mark_hidden(planet, events)
    events.sort(key=lambda e: e.start.jd_utc)
    return events


def _ring_notes(planet: Planet, events: list[Event]) -> None:
    """Which ring a moon is behind (or its shadow falls on) at the event's middle."""
    ring = [e for e in events if e.kind in RING_KINDS]
    if not ring:
        return
    mid = np.array([_utc_to_tt((e.start.jd_utc + e.end.jd_utc) / 2) for e in ring])
    radii: dict[str, dict[EventKind, Arr]] = {}
    _moon_states(planet, _frame(planet, mid), radii)
    for i, e in enumerate(ring):
        name = ring_name(float(radii[e.moons[0]][e.kind][i]))
        if e.kind is EventKind.RING_OCCULTATION:
            # C ring and Cassini Division are thin: the moon shows through them
            seen = name in ("C", "Cassini Division")
            where = name + (" ring" if len(name) == 1 else "")
            e.note = f"{'seen through' if seen else 'behind'} the {where}"
        else:
            e.note = "on the " + name + (" ring" if len(name) == 1 else "")


def _mark_hidden(planet: Planet, events: list[Event]) -> None:
    """A contact is hidden when the moon is then behind the planet (eclipse contacts) or in its
    shadow (occultation contacts): the moon cannot be seen to disappear or reappear."""
    pairs = {EventKind.ECLIPSE: EventKind.OCCULTATION, EventKind.OCCULTATION: EventKind.ECLIPSE}
    for e in events:
        other = pairs.get(e.kind)
        if other is None:
            continue
        for end in (e.start, e.end):
            for o in events:
                if o.kind is other and o.moons == e.moons:
                    if o.start.jd_utc < end.jd_utc < o.end.jd_utc:
                        end.hidden = True


def double_shadows(events: list[Event]) -> list[Event]:
    """Times when two or more moons' shadows are on the disc together."""
    sh = [e for e in events if e.kind is EventKind.SHADOW]
    marks = sorted(
        [(e.start.jd_utc, 1, e.moons[0]) for e in sh] + [(e.end.jd_utc, -1, e.moons[0]) for e in sh]
    )
    out: list[Event] = []
    on: set[str] = set()
    began: float | None = None
    who: set[str] = set()
    for jd, d, moon in marks:
        if d > 0:
            on.add(moon)
        else:
            on.discard(moon)
        if len(on) >= 2 and began is None:
            began, who = jd, set(on)
        elif len(on) >= 2:
            who |= on
        elif began is not None:
            if sh:
                out.append(
                    Event(
                        sh[0].planet,
                        EventKind.DOUBLE_SHADOW,
                        tuple(sorted(who)),
                        EventEnd(began),
                        EventEnd(jd),
                        note="triple" if len(who) >= 3 else "",
                    )
                )
            began = None
    return out


# -- the Great Red Spot on the central meridian -------------------------------------------------


@dataclass(frozen=True)
class GrsSetting:
    lon_ii_deg: float
    epoch_jd_utc: float
    drift_deg_per_month: float
    source: str = ""

    def lon_at(self, jd_utc: Arr | float) -> Arr:
        months = (np.asarray(jd_utc, dtype=float) - self.epoch_jd_utc) / (365.25 / 12)
        out: Arr = (self.lon_ii_deg + self.drift_deg_per_month * months) % 360.0
        return out


def cm_ii(jd_utc: Arr) -> Arr:
    """Jupiter's System II central meridian (deg, as planet_geometry gives it), vectorised."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        jd_tt = np.asarray(Time(jd_utc, format="jd", scale="utc").tt.jd, dtype=float)
    f = _frame(Planet.JUPITER, np.atleast_1d(jd_tt))
    v = f.m0 @ (-f.u_geo)
    phi = np.degrees(np.arctan2(v[1], v[0]))
    assert JUPITER_II.w0 is not None and JUPITER_II.rate_deg_per_day is not None
    w2 = JUPITER_II.w0 + JUPITER_II.rate_deg_per_day * f.d_emit
    out: Arr = (w2 - phi) % 360.0
    return out


def grs_transits(grs: GrsSetting, start_utc: float, end_utc: float) -> list[Event]:
    """Times when the GRS (at its configured System II longitude) is on the central meridian."""
    step = 10.0 / 1440.0  # CM II turns ~6 deg in 10 min
    jd = np.arange(start_utc, end_utc + step, step)
    d = (cm_ii(jd) - grs.lon_at(jd) + 180.0) % 360.0 - 180.0
    idx = np.nonzero((d[:-1] < 0) & (d[1:] >= 0))[0]
    lo, hi = jd[idx], jd[idx + 1]
    for _ in range(12):  # all crossings at once: 10 min / 2^12 < 0.2 s
        mid = (lo + hi) / 2
        dm = (cm_ii(mid) - grs.lon_at(mid) + 180.0) % 360.0 - 180.0
        lo, hi = np.where(dm >= 0, lo, mid), np.where(dm >= 0, mid, hi)
    out = []
    for t in ((lo + hi) / 2).tolist():
        out.append(
            Event(
                Planet.JUPITER,
                EventKind.GRS,
                (),
                EventEnd(t),
                EventEnd(t),
                note=f"GRS at L2 {float(grs.lon_at(t)):.0f} deg",
            )
        )
    return out


# -- the site: altitudes and what can be seen -----------------------------------------------------


def apply_visibility(
    events: list[Event], planet: Planet, site: Site, sun_limit: float, min_alt: float
) -> None:
    """Planet and Sun altitudes at each end, and whether any / all of each event is observable
    (Sun below its limit and the planet above its altitude)."""
    from derot.core.ephem.sky import SUN, altaz

    if not events:
        return
    samples: list[float] = []
    spans: list[tuple[int, int]] = []
    for e in events:
        n = max(2, math.ceil(e.minutes / 5.0) + 1)
        i0 = len(samples)
        samples.extend(np.linspace(e.start.jd_utc, e.end.jd_utc, n).tolist())
        spans.append((i0, len(samples)))
    jd = np.array(samples)
    p_alt = altaz(planet, jd, site)[0]
    s_alt = altaz(SUN, jd, site)[0]
    ok = (s_alt < sun_limit) & (p_alt > min_alt)
    for e, (i0, i1) in zip(events, spans, strict=True):
        for end, i in ((e.start, i0), (e.end, i1 - 1)):
            end.planet_alt_deg = float(p_alt[i])
            end.sun_alt_deg = float(s_alt[i])
            end.observable = bool(ok[i])
        part = ok[i0:i1]
        e.observable = "all" if part.all() else "part" if part.any() else "none"


def mid_cm(events: list[Event], planet: Planet) -> None:
    """The central meridian (every system) at each event's middle."""
    from derot.core.ephem.geometry import planet_geometry

    for e in events:
        mid = (e.start.jd_utc + e.end.jd_utc) / 2
        g = planet_geometry(planet, Time(mid, format="jd", scale="utc"))
        e.mid_cm_deg = {k: round(v, 1) for k, v in g.cm_deg.items()}


def find_events(
    planet: Planet,
    start_utc: float,
    end_utc: float,
    site: Site | None = None,
    sun_limit: float = -12.0,
    min_alt: float = 20.0,
    kinds: set[EventKind] | None = None,
    grs: GrsSetting | None = None,
) -> list[Event]:
    """Every event in [start, end] (UTC JD), with altitudes and visibility when a site is given."""
    kinds = kinds or set(EventKind)
    moon = moon_events(planet, start_utc, end_utc)
    out = [e for e in moon if e.kind in kinds]
    if EventKind.DOUBLE_SHADOW in kinds:
        out += double_shadows(moon)
    if planet is Planet.JUPITER and kinds & set(MUTUAL_KINDS):
        out += [e for e in mutual_events(planet, start_utc, end_utc) if e.kind in kinds]
    if planet is Planet.JUPITER and grs is not None and EventKind.GRS in kinds:
        out += grs_transits(grs, start_utc, end_utc)
    if site is not None:
        apply_visibility(out, planet, site, sun_limit, min_alt)
    out.sort(key=lambda e: (e.start.jd_utc, e.kind.value))
    return out


def mutual_events(planet: Planet, start_utc: float, end_utc: float) -> list[Event]:
    """Mutual occultations and eclipses of the moons (mutual.py), as events: moons = (front,
    back), note = total / annular / partial / penumbral, peak = greatest phase."""
    from derot.core.ephem.mutual import mutual_events_tt

    kinds = {"occultation": EventKind.MUTUAL_OCCULTATION, "eclipse": EventKind.MUTUAL_ECLIPSE}
    out = []
    for m in mutual_events_tt(planet, _utc_to_tt(start_utc), _utc_to_tt(end_utc)):
        out.append(
            Event(
                planet,
                kinds[m.kind],
                (m.front, m.back),
                EventEnd(_tt_to_utc(m.start_tt), hidden=m.hidden[0]),
                EventEnd(_tt_to_utc(m.end_tt), hidden=m.hidden[2]),
                note=m.type,
                peak_jd_utc=_tt_to_utc(m.peak_tt),
            )
        )
    return out


def event_dict(e: Event) -> dict[str, Any]:
    def end(x: EventEnd) -> dict[str, Any]:
        return {
            "time": x.time.isot[:19] + "Z",
            "hidden": x.hidden,
            "planet_alt_deg": None if x.planet_alt_deg is None else round(x.planet_alt_deg, 2),
            "sun_alt_deg": None if x.sun_alt_deg is None else round(x.sun_alt_deg, 2),
            "observable": x.observable,
        }

    return {
        "id": e.id,
        "planet": e.planet.value,
        "kind": e.kind.value,
        "moons": list(e.moons),
        "start": end(e.start),
        "end": end(e.end),
        "minutes": round(e.minutes, 1),
        "observable": e.observable,
        "mid_cm_deg": e.mid_cm_deg,
        "note": e.note,
        "peak": None
        if e.peak_jd_utc is None
        else Time(e.peak_jd_utc, format="jd", scale="utc").isot[:19] + "Z",
    }


__all__ = [
    "IMCCE_CODES",
    "MOON_KINDS",
    "MUTUAL_KINDS",
    "RING_KINDS",
    "Event",
    "EventEnd",
    "EventKind",
    "GrsSetting",
    "apply_visibility",
    "cm_ii",
    "double_shadows",
    "event_dict",
    "events_report",
    "find_events",
    "grs_from_config",
    "grs_transits",
    "mid_cm",
    "moon_events",
    "moon_offsets",
    "mutual_events",
    "parse_kinds",
    "strip_report",
]


def grs_from_config() -> GrsSetting:
    from derot.core.config import grs_settings

    s = grs_settings()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        epoch = float(Time(s["grs_epoch"] + "T00:00:00", scale="utc").jd)
    return GrsSetting(s["grs_lon_ii"], epoch, s["grs_drift_deg_per_month"], s["grs_source"])


def parse_kinds(text: str | None) -> set[EventKind] | None:
    """ "shadow,transit,grs" -> kinds; empty / None / "all" -> every kind."""
    if not text or text.strip().lower() == "all":
        return None
    out = set()
    for k in text.split(","):
        k = k.strip().lower()
        try:
            out.add(EventKind(k))
        except ValueError as exc:
            names = ", ".join(x.value for x in EventKind)
            raise ValueError(f"unknown event kind {k!r} (one of {names})") from exc
    return out


def events_report(
    planet: Planet,
    first_night: Any,  # datetime.date
    nights: int,
    site: Site | None,
    sun_limit: float | None = None,
    min_alt: float | None = None,
    kinds: set[EventKind] | None = None,
    observable_only: bool = False,
) -> dict[str, Any]:
    """The events of ``nights`` nights from ``first_night`` (local mean noon to noon at the site;
    UTC days without one), JSON-ready, each with the night it belongs to."""
    from derot.core.config import grs_settings, observing_limits
    from derot.core.ephem.night import night_bounds, night_of

    if not 1 <= nights <= 400:
        raise ValueError("nights must be 1-400")
    d_sun, d_alt = observing_limits(planet.value)
    sun_limit = d_sun if sun_limit is None else sun_limit
    min_alt = d_alt if min_alt is None else min_alt
    if site is not None:
        start, _ = night_bounds(first_night, site)
    else:
        start = float(Time(f"{first_night.isoformat()}T12:00:00", scale="utc").jd)
    end = start + nights
    grs = grs_from_config() if planet is Planet.JUPITER else None
    ev = find_events(planet, start, end, site, sun_limit, min_alt, kinds, grs)
    if observable_only and site is not None:
        ev = [e for e in ev if e.observable in ("all", "part")]
    rows = []
    for e in ev:
        row = event_dict(e)
        mid = Time((e.start.jd_utc + e.end.jd_utc) / 2, format="jd", scale="utc")
        if site is not None:
            row["night"] = night_of(mid, site).isoformat()
        else:
            row["night"] = Time(math.floor(mid.jd), format="jd").to_datetime().date().isoformat()
        rows.append(row)
    g = grs_settings() if planet is Planet.JUPITER else None
    return {
        "planet": planet.value,
        "from": Time(start, format="jd", scale="utc").isot[:19] + "Z",
        "to": Time(end, format="jd", scale="utc").isot[:19] + "Z",
        "nights": nights,
        "site": None if site is None else [site.lat_deg, site.lon_deg, site.elevation_m],
        "sun_limit_deg": sun_limit,
        "min_alt_deg": min_alt,
        "grs": g,
        "events": rows,
        "note": ""
        if site is not None
        else "no site: times are geocentric, visibility needs a site",
    }
