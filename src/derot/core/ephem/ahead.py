"""Which night, and which planet: the Ephemeris views "Coming nights" and "All planets"
(docs/design/ephemeris-from-web.md). A row per night of one planet, or per planet of one night,
each made from the same night plan as the planner, so opening a row shows the same numbers.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from astropy.time import Time

from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import Site, planet_geometry
from derot.core.ephem.night import (
    Interval,
    _below_intervals,
    _intersect,
    best_points,
    iso,
    night_bounds,
)
from derot.core.ephem.sky import SUN, crossings, horizon_deg, transits

MAX_NIGHTS = 120
STARS = 3
STAR_GAP = 5  # nights between two starred ones: real alternatives (weather), not one run
ENOUGH_MIN = 120.0  # observable time that is worth a night


def star(scores: list[float]) -> set[int]:
    """The best nights (at most ``STARS``, at least ``STAR_GAP`` apart); none without a choice."""
    good = [i for i, s in enumerate(scores) if s > 0]
    if len(good) <= STARS:
        return set()
    picked: list[int] = []
    for i in sorted(good, key=lambda i: -scores[i]):
        if all(abs(i - k) >= STAR_GAP for k in picked):
            picked.append(i)
        if len(picked) == STARS:
            break
    return set(picked)


def coming_nights(
    planet: Planet,
    first: date,
    nights: int,
    site: Site,
    sun_limit_deg: float | None = None,
    min_alt_deg: float | None = None,
) -> list[dict[str, Any]]:
    """A row per night from ``first``; the best ones carry ``star``."""
    from derot.core.config import observing_limits

    if not 1 <= nights <= MAX_NIGHTS:
        raise ValueError(f"nights must be 1-{MAX_NIGHTS}")
    dsun, dalt = observing_limits(planet.value)
    sun = dsun if sun_limit_deg is None else sun_limit_deg
    low = dalt if min_alt_deg is None else min_alt_deg
    # one pass over the whole span, on the night plan's own grids (45 nights cost about one plan)
    a, _ = night_bounds(first, site)
    b = a + nights
    horizon = crossings(SUN, site, a, b, horizon_deg(SUN))
    dark_all = _below_intervals(SUN, site, sun, a, b, below=True)
    seen_all = _intersect(dark_all, _below_intervals(planet, site, low, a, b, below=False))
    culm = transits(planet, site, a, b)
    spans = [Interval(a + k, a + k + 1) for k in range(nights)]
    observable = [_intersect(seen_all, [n]) for n in spans]
    transit = [next((t for t in culm if n.start_jd <= t < n.end_jd), None) for n in spans]
    best = best_points(planet, site, list(zip(observable, transit, strict=True)))
    rows, scores = [], []
    for k, n in enumerate(spans):
        dark = max(_intersect(dark_all, [n]), key=lambda i: i.minutes, default=None)
        minutes, top = sum(i.minutes for i in observable[k]), best[k]
        at = top[0] if top is not None else transit[k] or n.start_jd + 0.5
        g = planet_geometry(planet, Time(at, format="jd", scale="utc"), site)

        def first_sun(rising: bool, n: Interval = n) -> str | None:
            hits = (c.jd_utc for c in horizon if c.rising is rising)
            return iso(next((j for j in hits if n.start_jd <= j < n.end_jd), None))

        rows.append(
            {
                "planet": planet.value,
                "night": (first + timedelta(days=k)).isoformat(),
                "start": iso(n.start_jd),
                "end": iso(n.end_jd),
                "sunset": first_sun(False),
                "sunrise": first_sun(True),
                "dark": None if dark is None else [iso(dark.start_jd), iso(dark.end_jd)],
                "observable": [[iso(i.start_jd), iso(i.end_jd)] for i in observable[k]],
                "observable_minutes": round(minutes, 1),
                "best_time": None if top is None else iso(top[0]),
                "best_alt_deg": None if top is None else round(top[1], 1),
                "diameter_arcsec": round(g.eq_diameter_arcsec, 2),
                "illuminated": round(g.illuminated_fraction, 3),
                "star": False,
            }
        )
        # high (the air), large, and long enough
        high = 0.0 if top is None else math.sin(math.radians(top[1]))
        scores.append(high * g.eq_diameter_arcsec * min(1.0, minutes / ENOUGH_MIN))
    for i in star(scores):
        rows[i]["star"] = True
    return rows


def all_planets(night: date, site: Site) -> list[dict[str, Any]]:
    """A row per planet for one night, each with its own observing limits."""
    return [coming_nights(p, night, 1, site)[0] for p in Planet]


__all__ = ["MAX_NIGHTS", "all_planets", "coming_nights", "star"]
