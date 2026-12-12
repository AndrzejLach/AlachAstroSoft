"""Mutual events of Jupiter's Galilean moons (Ephemeris E5, docs/design/ephemeris-visual.md §4):
one moon occulting another as seen from Earth, and one moon eclipsing another (its shadow on it).

They happen in seasons around Jupiter's equinox (2026-2027), when the moons' orbits are seen and
lit edge-on. IMCCE's PHEMU convention is used:

- **occultation**: begins and ends when the two discs touch as seen from Earth (apparent
  directions, light-time and aberration per moon); greatest = closest approach.
- **eclipse**: begins and ends when the eclipsing moon's *penumbra* touches the eclipsed moon's
  disc (the Sun's finite disc); "penumbral" when the umbra misses it, "total" / "annular" /
  "partial" by the umbra. The geometry is that of the eclipsed moon at the time its light leaves
  for Earth, with the Sun seen from it (light-time) and the eclipsing moon at that same instant.

How: the separation over the sum of the radii (``ratio`` < 1 = in progress) on a 2-minute grid;
every local minimum below 1.5 is refined (golden section), and when it is below 1, both contacts
are bisected to 1 s. All candidates are evaluated together (vectorised), so even events shorter
than the grid are found.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from derot.core.ephem import kernels
from derot.core.ephem.bodies import MOONS, PLANETS, Planet
from derot.core.ephem.geometry import satellite_segment

Arr = NDArray[np.float64]

SUN_RADIUS_KM = 695_700.0  # IAU 2015 nominal
GRID_MIN = 5.0
REFINE_S = 1.0
CHUNK_DAYS = 16.0
PAD_DAYS = 0.1
CANDIDATE_RATIO = 3.0  # minima below this are refined (30 km/s for 2.5 min = 2.2 sums of radii)


@dataclass(frozen=True)
class _Pair:
    kind: str  # "occultation" | "eclipse"
    front: str  # occulting / eclipsing moon
    back: str  # occulted / eclipsed moon


@dataclass
class MutualEvent:
    kind: str  # "occultation" | "eclipse"
    front: str
    back: str
    start_tt: float
    peak_tt: float
    end_tt: float
    ratio: float  # separation / (sum of radii) at the peak: 0 = central
    type: str  # total | annular | partial | penumbral
    hidden: tuple[bool, bool, bool] = (False, False, False)  # start, peak, end cannot be seen


def _moons(planet: Planet) -> list[Any]:
    return [m for m in MOONS.get(planet, []) if satellite_segment(planet, m.naif_id) is not None]


def _vectors(planet: Planet, jd_tt: Arr) -> dict[str, dict[str, Arr]]:
    """Per moon: apparent unit vector and distance from Earth; at the moon's emission time its
    position (barycentric, km) and the direction / distance to the Sun seen from it; and every
    other moon's position at that same instant."""
    ts = kernels.timescale()
    eph = kernels.load_planetary()
    data = PLANETS[planet]
    t = ts.tt_jd(jd_tt)
    moons = _moons(planet)
    vf = {m.name: eph[data.barycenter_id] + satellite_segment(planet, m.naif_id) for m in moons}
    out: dict[str, dict[str, Arr]] = {}
    for m in moons:
        astro = eph["earth"].at(t).observe(vf[m.name])
        app = np.asarray(astro.apparent().position.km, dtype=float)
        tau = np.asarray(astro.light_time, dtype=float)
        t_emit = ts.tdb_jd(np.asarray(t.tdb, dtype=float) - tau)
        at = vf[m.name].at(t_emit)
        sun = at.observe(eph["sun"]).apparent()
        sun_vec = np.asarray(sun.position.km, dtype=float)
        row: dict[str, Arr] = {
            "u": app / np.linalg.norm(app, axis=0),
            "d": np.linalg.norm(app, axis=0),
            "pos": np.asarray(at.position.km, dtype=float),
            "sun_u": sun_vec / np.linalg.norm(sun_vec, axis=0),
            "sun_d": np.linalg.norm(sun_vec, axis=0),
        }
        for o in moons:
            if o.name != m.name:
                row["at:" + o.name] = np.asarray(vf[o.name].at(t_emit).position.km, dtype=float)
        out[m.name] = row
    return out


def _radius(planet: Planet, name: str) -> float:
    return float(next(m.radius_km for m in MOONS[planet] if m.name == name))


def _pairs(planet: Planet) -> list[_Pair]:
    names = [m.name for m in _moons(planet)]
    out = []
    for a in names:
        for b in names:
            if a != b:
                out.append(_Pair("occultation", a, b))
                out.append(_Pair("eclipse", a, b))
    return out


def _measure(planet: Planet, v: dict[str, dict[str, Arr]], p: _Pair) -> tuple[Arr, Arr]:
    """(separation / sum of radii, type code) for one ordered pair; inf when it cannot happen
    (the 'front' moon farther from Earth, or not on the Sun's side).
    Type codes: 0 penumbral, 1 partial, 2 annular, 3 total."""
    ra, rb = _radius(planet, p.front), _radius(planet, p.back)
    a, b = v[p.front], v[p.back]
    if p.kind == "occultation":
        cos = np.clip(np.einsum("ij,ij->j", a["u"], b["u"]), -1.0, 1.0)
        theta = np.arccos(cos)
        rho_a, rho_b = ra / a["d"], rb / b["d"]
        ratio = np.where(a["d"] < b["d"], theta / (rho_a + rho_b), np.inf)
        code = np.where(rho_a >= theta + rho_b, 3, np.where(rho_b >= theta + rho_a, 2, 1)).astype(
            float
        )
        return ratio, code
    r = b["at:" + p.front] - b["pos"]  # front moon from the back moon, at the back moon's emission
    x = np.einsum("ij,ij->j", r, b["sun_u"])  # toward the Sun
    perp = np.linalg.norm(r - x * b["sun_u"], axis=0)
    pen = ra + x * (SUN_RADIUS_KM + ra) / b["sun_d"]
    umb = ra - x * (SUN_RADIUS_KM - ra) / b["sun_d"]
    ratio = np.where(x > 0, perp / (pen + rb), np.inf)
    code = np.where(
        umb >= perp + rb,
        3,
        np.where((umb > 0) & (perp + umb <= rb), 2, np.where(perp >= umb + rb, 0, 1)),
    ).astype(float)
    return ratio, code


def _ratios(planet: Planet, jd_tt: Arr, pairs: list[_Pair]) -> tuple[Arr, Arr]:
    v = _vectors(planet, jd_tt)
    rs, cs = zip(*(_measure(planet, v, p) for p in pairs), strict=True)
    return np.vstack(rs), np.vstack(cs)


def _at(planet: Planet, jd_tt: Arr, which: list[int], pairs: list[_Pair]) -> tuple[Arr, Arr]:
    """Ratio and type code of pair ``which[k]`` at ``jd_tt[k]``."""
    r, c = _ratios(planet, jd_tt, pairs)
    k = np.arange(len(jd_tt))
    idx = np.asarray(which)
    return r[idx, k], c[idx, k]


TYPES = {0: "penumbral", 1: "partial", 2: "annular", 3: "total"}


def mutual_events_tt(planet: Planet, t0: float, t1: float) -> list[MutualEvent]:
    """Mutual occultations and eclipses whose peak lies in [t0, t1] (TT JD)."""
    pairs = _pairs(planet)
    if not pairs:
        return []
    step = GRID_MIN / 1440.0
    found: list[tuple[int, float, float, float]] = []  # pair, lo, mid-grid, hi
    grid_t: list[Arr] = []
    grid_r: list[Arr] = []
    c0 = t0 - PAD_DAYS
    end = t1 + PAD_DAYS
    while c0 < end:
        c1 = min(c0 + CHUNK_DAYS, end)
        jd = np.arange(c0, c1 + step / 2, step)
        r, _ = _ratios(planet, jd, pairs)
        r = np.where(np.isfinite(r), r, 1e9)
        grid_t.append(jd)
        grid_r.append(r)
        mins = (r[:, 1:-1] <= r[:, :-2]) & (r[:, 1:-1] <= r[:, 2:]) & (r[:, 1:-1] < CANDIDATE_RATIO)
        for p, i in zip(*np.nonzero(mins), strict=True):
            found.append((int(p), float(jd[i]), float(jd[i + 1]), float(jd[i + 2])))
        c0 = c1
    if not found:
        return []
    # chunks share their edge epoch: drop duplicates
    uniq = {(p, round(m * 1440)): (p, lo, m, hi) for p, lo, m, hi in found}
    cand = sorted(uniq.values(), key=lambda x: x[2])
    which = [c[0] for c in cand]
    lo = np.array([c[1] for c in cand])
    hi = np.array([c[3] for c in cand])
    # golden-section search for each minimum, all at once
    g = (math.sqrt(5) - 1) / 2
    x1, x2 = hi - g * (hi - lo), lo + g * (hi - lo)
    f1, _ = _at(planet, x1, which, pairs)
    f2, _ = _at(planet, x2, which, pairs)
    while float(np.max(hi - lo)) * 86400 > REFINE_S / 2:
        left = f1 < f2
        hi = np.where(left, x2, hi)
        lo = np.where(left, lo, x1)
        x2n = np.where(left, x1, lo + g * (hi - lo))
        x1n = np.where(left, hi - g * (hi - lo), x2)
        x1, x2 = x1n, x2n
        f1, f2 = _at(planet, x1, which, pairs)[0], _at(planet, x2, which, pairs)[0]
    peak = (lo + hi) / 2
    f_peak, code = _at(planet, peak, which, pairs)
    keep = (f_peak < 1.0) & (peak >= t0) & (peak <= t1)
    if not np.any(keep):
        return []
    which = [w for w, k in zip(which, keep, strict=True) if k]
    peak, f_peak, code = peak[keep], f_peak[keep], code[keep]
    # brackets for the contacts from the grid: the nearest grid epochs outside the event
    t_all = np.concatenate(grid_t)
    order = np.argsort(t_all, kind="stable")
    t_all = t_all[order]
    r_all = np.concatenate(grid_r, axis=1)[:, order]
    s_out, s_in, e_in, e_out = [], [], [], []
    for w, pk in zip(which, peak, strict=True):
        i = int(np.searchsorted(t_all, pk))
        j = i - 1
        while j > 0 and r_all[w, j] < 1.0:
            j -= 1
        k = i
        while k < len(t_all) - 1 and r_all[w, k] < 1.0:
            k += 1
        s_out.append(t_all[max(j, 0)])
        e_out.append(t_all[min(k, len(t_all) - 1)])
        s_in.append(pk)
        e_in.append(pk)
    a, b = np.array(s_out), np.array(s_in)  # outside, inside
    c, d = np.array(e_in), np.array(e_out)
    while max(float(np.max(b - a)), float(np.max(d - c))) * 86400 > REFINE_S:
        m1, m2 = (a + b) / 2, (c + d) / 2
        r1, _ = _at(planet, m1, which, pairs)
        r2, _ = _at(planet, m2, which, pairs)
        a, b = np.where(r1 < 1, a, m1), np.where(r1 < 1, m1, b)
        c, d = np.where(r2 < 1, m2, c), np.where(r2 < 1, d, m2)
    out: list[MutualEvent] = []
    for n, w in enumerate(which):
        p = pairs[w]
        ev = MutualEvent(
            p.kind, p.front, p.back, float(b[n]), float(peak[n]), float(c[n]),
            float(f_peak[n]), TYPES[int(code[n])],
        )  # fmt: skip
        # one event can dip twice (a long grazing eclipse): keep one, with the deeper peak
        same = [o for o in out if (o.kind, o.front, o.back) == (ev.kind, ev.front, ev.back)]
        twin = next((o for o in same if o.start_tt <= ev.end_tt and ev.start_tt <= o.end_tt), None)
        if twin is None:
            out.append(ev)
            continue
        twin.start_tt, twin.end_tt = min(twin.start_tt, ev.start_tt), max(twin.end_tt, ev.end_tt)
        if ev.ratio < twin.ratio:
            twin.peak_tt, twin.ratio, twin.type = ev.peak_tt, ev.ratio, ev.type
    return _with_planet(planet, out)


def _with_planet(planet: Planet, events: list[MutualEvent]) -> list[MutualEvent]:
    """Jupiter's part: an eclipse is dropped when the eclipsing moon is in Jupiter's shadow (it
    casts none) or the eclipsed one is at the peak (Jupiter is in the way); a contact is hidden
    when the covered / shadowed moon is then behind Jupiter or in its shadow."""
    from derot.core.ephem.events import EventKind, _states_at

    if not events:
        return []
    jd = np.array([t for e in events for t in (e.start_tt, e.peak_tt, e.end_tt)])
    st = _states_at(planet, jd)
    out = []
    for n, e in enumerate(events):
        k = slice(3 * n, 3 * n + 3)
        if e.kind == "eclipse" and (
            bool(np.all(st[e.front][EventKind.ECLIPSE][k]))  # the front moon casts no shadow
            or bool(st[e.back][EventKind.ECLIPSE][3 * n + 1])  # Jupiter already shades the back one
        ):
            continue
        dark = st[e.back][EventKind.OCCULTATION][k] | st[e.back][EventKind.ECLIPSE][k]
        e.hidden = (bool(dark[0]), bool(dark[1]), bool(dark[2]))
        out.append(e)
    return out


__all__ = ["SUN_RADIUS_KM", "TYPES", "MutualEvent", "mutual_events_tt"]
