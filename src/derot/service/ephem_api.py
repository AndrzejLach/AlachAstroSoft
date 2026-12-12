"""Ephemeris tab API: the table of ``core/ephem/table.py`` and the night planner of
``core/ephem/night.py`` (night timeline, facts at a moment, observing limits)."""

from __future__ import annotations

import csv
import io
from datetime import date
from functools import lru_cache
from typing import Any

from astropy.time import Time

from derot.service.api import ApiError

LIMIT = 5000
NOTE = "De/Ds planetocentric · P from true-of-date north · times UT"


def defaults() -> dict[str, Any]:
    from derot.core.config import default_site
    from derot.core.ephem.bodies import Planet

    site = default_site()
    return {
        "planets": [p.value for p in Planet],
        "planet": "saturn",
        "step": "10m",
        "site": "geo" if site is None else f"{site.lat_deg},{site.lon_deg},{site.elevation_m}",
        "note": NOTE,
    }


def _time(text: str) -> Time:
    try:
        return Time(text.rstrip("Z"), scale="utc")
    except ValueError as e:
        raise ApiError(400, f"bad time {text!r}") from e


def table(
    planet: str, start: str, end: str, step: str, site: str = "geo", moons: bool = True
) -> dict[str, Any]:
    """Geometry rows and moon rows as column lists + value rows (numbers stay numbers)."""
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.geometry import Site
    from derot.core.ephem.table import ephemeris_rows, parse_step, time_range

    try:
        pl = Planet.parse(planet)
        st = None if site.strip().lower() in ("", "geo") else Site.parse(site)
        times = list(time_range(_time(start), _time(end), parse_step(step), limit=LIMIT))
        rows, mrows = ephemeris_rows(pl, times, st, with_moons=moons)
    except ApiError:
        raise
    except (ValueError, KeyError) as e:
        raise ApiError(400, str(e)) from e

    def pack(rs: list[dict[str, Any]]) -> dict[str, Any]:
        cols = list(rs[0]) if rs else []
        return {"columns": cols, "rows": [[r.get(c, "") for c in cols] for r in rs]}

    return {"geometry": pack(rows), "moons": pack(mrows), "note": NOTE}


def to_csv(packed: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(packed["columns"])
    w.writerows(packed["rows"])
    return buf.getvalue()


def _site(text: str | None) -> Any:
    """Site from a query value: missing or "default" = Settings → Site, "geo" = none."""
    from derot.core.config import default_site
    from derot.core.ephem.geometry import Site

    t = (text or "default").strip().lower()
    try:
        if t == "default":
            return default_site()
        return None if t in ("", "geo") else Site.parse(t)
    except ValueError as e:
        raise ApiError(400, f"bad site {text!r}: {e}") from e


def _float(q: dict[str, str], key: str) -> float | None:
    v = q.get(key, "").strip()
    if not v:
        return None
    try:
        return float(v)
    except ValueError as e:
        raise ApiError(400, f"{key} must be a number") from e


@lru_cache(maxsize=64)
def _night_cached(
    planet: str, night: date, site: tuple[float, float, float], sun: float | None,
    alt: float | None, step: float, limits: tuple[float, float],
) -> dict[str, Any]:  # fmt: skip
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.geometry import Site
    from derot.core.ephem.night import night_plan, plan_dict

    _ = limits  # part of the key: Settings changes make a new plan
    return plan_dict(night_plan(Planet.parse(planet), night, Site(*site), sun, alt, step))


def night(q: dict[str, str]) -> dict[str, Any]:
    """The night plan of ``planet`` for the night of ``date`` (default: tonight) at the site."""
    from astropy.time import Time

    from derot.core.config import observing_limits
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.night import night_of
    from derot.core.ephem.table import parse_step

    try:
        pl = Planet.parse(q.get("planet", "saturn"))
        step = parse_step(q.get("step", "5m")).sec / 60.0
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    if not 1.0 <= step <= 30.0:
        raise ApiError(400, "step must be 1-30 minutes")
    site = _site(q.get("site"))
    if site is None:
        return {"needs_site": True, "planet": pl.value,
                "note": "The night planner needs an observing site: Settings → Site."}  # fmt: skip
    text = q.get("date", "").strip()
    try:
        d = date.fromisoformat(text) if text else night_of(Time.now(), site)
    except ValueError as e:
        raise ApiError(400, f"bad date {text!r}; use YYYY-MM-DD") from e
    sun, alt = _float(q, "sun_limit"), _float(q, "min_alt")
    try:
        out = _night_cached(
            pl.value, d, (site.lat_deg, site.lon_deg, site.elevation_m), sun, alt, step,
            observing_limits(pl.value),
        )  # fmt: skip
    except ValueError as e:  # outside the kernels' 1990-2040
        raise ApiError(400, str(e)) from e
    return {**out, "needs_site": False}


def moment(q: dict[str, str]) -> dict[str, Any]:
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.night import moment as facts

    try:
        pl = Planet.parse(q.get("planet", "saturn"))
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    if "time" not in q:
        raise ApiError(400, "time is required")
    try:
        return facts(pl, _time(q["time"]), _site(q.get("site")))
    except ValueError as e:
        raise ApiError(400, str(e)) from e


def observing_state() -> dict[str, Any]:
    from derot.core.config import observing_settings

    return {"settings": observing_settings(), "twilight_planets": ["venus", "mercury"]}


def save_observing_api(body: dict[str, Any]) -> dict[str, Any]:
    from derot.core.config import save_observing

    values = body.get("settings", body)
    if not isinstance(values, dict):
        raise ApiError(400, "settings must be an object")
    try:
        save_observing({str(k): float(v) for k, v in values.items()})
    except (TypeError, ValueError) as e:
        raise ApiError(400, str(e)) from e
    return observing_state()


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "GET" and path == "/api/ephem/defaults":
        return defaults()
    if method == "GET" and path == "/api/ephem/night":
        return night(q)
    if method == "GET" and path == "/api/ephem/moment":
        return moment(q)
    if method == "GET" and path == "/api/observing":
        return observing_state()
    if method == "POST" and path == "/api/observing":
        return save_observing_api(body)
    if method == "GET" and path == "/api/ephem":
        t = table(
            q["planet"], q["start"], q["end"], q.get("step", "10m"), q.get("site", "geo"),
            q.get("moons", "1").lower() in ("1", "true", "yes"),
        )  # fmt: skip
        if q.get("format") == "csv":
            which = q.get("table", "geometry")
            if which not in ("geometry", "moons"):
                raise ApiError(400, "table must be geometry or moons")
            return 200, "text/csv; charset=utf-8", to_csv(t[which]).encode()
        return t
    return None
