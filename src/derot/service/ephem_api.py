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


@lru_cache(maxsize=16)
def _season_cached(
    planet: str, first: date, days: int, site: tuple[float, float, float], sun: float | None,
    alt: float | None, limits: tuple[float, float],
) -> dict[str, Any]:  # fmt: skip
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.geometry import Site
    from derot.core.ephem.season import season_report

    _ = limits  # part of the key: Settings changes make a new strip
    return season_report(Planet.parse(planet), first, days, Site(*site), sun, alt)


def season(q: dict[str, str]) -> dict[str, Any]:
    """The season strip (E6): ``days`` nights from ``from`` (default: tonight) at the site."""
    from astropy.time import Time

    from derot.core.config import observing_limits
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.night import night_of
    from derot.core.ephem.season import MAX_DAYS

    try:
        pl = Planet.parse(q.get("planet", "saturn"))
        days = int(q.get("days", "180"))
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    if not 1 <= days <= MAX_DAYS:
        raise ApiError(400, f"days must be 1-{MAX_DAYS}")
    site = _site(q.get("site"))
    if site is None:
        return {"needs_site": True, "planet": pl.value,
                "note": "The season strip needs an observing site: Settings → Site."}  # fmt: skip
    text = q.get("from", "").strip()
    try:
        d = date.fromisoformat(text) if text else night_of(Time.now(), site)
    except ValueError as e:
        raise ApiError(400, f"bad date {text!r}; use YYYY-MM-DD") from e
    sun, alt = _float(q, "sun_limit"), _float(q, "min_alt")
    try:
        out = _season_cached(
            pl.value, d, days, (site.lat_deg, site.lon_deg, site.elevation_m), sun, alt,
            observing_limits(pl.value),
        )  # fmt: skip
    except ValueError as e:  # outside the kernels' 1990-2040
        raise ApiError(400, str(e)) from e
    return {**out, "needs_site": False}


@lru_cache(maxsize=32)
def _events_cached(
    planet: str, first: date, nights: int, site: tuple[float, float, float] | None,
    sun: float | None, alt: float | None, kinds: str, settings_key: str,
) -> dict[str, Any]:  # fmt: skip
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.events import events_report, parse_kinds
    from derot.core.ephem.geometry import Site

    _ = settings_key  # part of the key: limits and the GRS setting
    obs = Site(*site) if site is not None else None
    return events_report(Planet.parse(planet), first, nights, obs, sun, alt, parse_kinds(kinds))


def events(q: dict[str, str]) -> dict[str, Any]:
    """Moon events + GRS transits of ``nights`` nights from ``from`` (default: tonight).
    Every event comes with ``observable`` (all / part / none); the app filters."""
    import json

    from astropy.time import Time

    from derot.core.config import grs_settings, observing_limits
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.night import night_of

    try:
        pl = Planet.parse(q.get("planet", "jupiter"))
        nights = int(q.get("nights", "30"))
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    if not 1 <= nights <= 400:
        raise ApiError(400, "nights must be 1-400")
    site = _site(q.get("site"))
    text = q.get("from", "").strip()
    try:
        if text:
            first = date.fromisoformat(text)
        elif site is not None:
            first = night_of(Time.now(), site)
        else:
            first = Time.now().to_datetime().date()
    except ValueError as e:
        raise ApiError(400, f"bad date {text!r}; use YYYY-MM-DD") from e
    key = json.dumps([observing_limits(pl.value), grs_settings()], sort_keys=True)
    try:
        return _events_cached(
            pl.value, first, nights,
            None if site is None else (site.lat_deg, site.lon_deg, site.elevation_m),
            _float(q, "sun_limit"), _float(q, "min_alt"), q.get("kinds", ""), key,
        )  # fmt: skip
    except ValueError as e:  # a bad kind, or outside the kernels' span
        raise ApiError(400, str(e)) from e


@lru_cache(maxsize=16)
def _strip_cached(planet: str, start: float, end: float, step: float) -> dict[str, Any]:
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.events import strip_report

    return strip_report(Planet.parse(planet), start, end, step)


def strip(q: dict[str, str]) -> dict[str, Any]:
    """The moon strip of a night (E4): every moon's offset every ``step`` minutes, from the night's
    local noon to noon at the site (noon to noon UTC without one)."""
    from astropy.time import Time

    from derot.core.ephem.bodies import MOONS, Planet
    from derot.core.ephem.night import night_bounds, night_of
    from derot.core.ephem.table import parse_step

    try:
        pl = Planet.parse(q.get("planet", "jupiter"))
        step = parse_step(q.get("step", "5m")).sec / 60.0
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    if not 1.0 <= step <= 30.0:
        raise ApiError(400, "step must be 1-30 minutes")
    if pl not in MOONS:
        return {"planet": pl.value, "times": [], "moons": [], "step_min": step,
                "ring_outer_radii": None, "polar_ratio": 1.0}  # fmt: skip
    site = _site(q.get("site"))
    text = q.get("date", "").strip()
    try:
        if text:
            d = date.fromisoformat(text)
        else:
            d = night_of(Time.now(), site) if site else Time.now().to_datetime().date()
    except ValueError as e:
        raise ApiError(400, f"bad date {text!r}; use YYYY-MM-DD") from e
    if site is not None:
        start, end = night_bounds(d, site)
    else:
        start = float(Time(f"{d.isoformat()}T12:00:00", scale="utc").jd)
        end = start + 1.0
    try:
        out = _strip_cached(pl.value, round(start, 6), round(end, 6), step)
    except ValueError as e:  # outside the kernels' span
        raise ApiError(400, str(e)) from e
    return {**out, "night": d.isoformat()}


@lru_cache(maxsize=32)
def _ahead_cached(
    planet: str | None, first: date, nights: int, site: tuple[float, float, float], limits: str
) -> list[dict[str, Any]]:
    from derot.core.ephem.ahead import all_planets, coming_nights
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.geometry import Site

    _ = limits  # part of the key: Settings changes make new rows
    if planet is None:
        return all_planets(first, Site(*site))
    return coming_nights(Planet.parse(planet), first, nights, Site(*site))


def ahead(q: dict[str, str], planets: bool = False) -> dict[str, Any]:
    """Coming nights of one planet (``planet``, ``from``, ``nights``), or every planet on the
    night of ``date`` (``planets``)."""
    from astropy.time import Time

    from derot.core.config import observing_settings
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.night import night_of

    try:
        pl = None if planets else Planet.parse(q.get("planet", "saturn")).value
        nights = 1 if planets else int(q.get("nights", "45"))
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    site = _site(q.get("site"))
    if site is None:
        return {"needs_site": True, "planet": pl, "from": None, "tonight": None, "rows": []}
    text = q.get("date" if planets else "from", "").strip()
    try:
        tonight = night_of(Time.now(), site)
        d = date.fromisoformat(text) if text else tonight
        key = repr(sorted(observing_settings().items()))
        rows = _ahead_cached(pl, d, nights, (site.lat_deg, site.lon_deg, site.elevation_m), key)
    except ValueError as e:  # a bad date, too many nights, or outside the kernels' 1990-2040
        raise ApiError(400, str(e)) from e
    return {
        "needs_site": False,
        "planet": pl,
        "from": d.isoformat(),
        "tonight": tonight.isoformat(),
        "rows": rows,
    }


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
    from derot.core.config import grs_settings, observing_settings

    return {
        "settings": observing_settings(),
        "twilight_planets": ["venus", "mercury"],
        "grs": grs_settings(),
    }


def save_observing_api(body: dict[str, Any]) -> dict[str, Any]:
    from derot.core.config import save_grs, save_observing

    grs = body.get("grs")
    values = body.get("settings", {} if grs is not None else body)
    if not isinstance(values, dict) or (grs is not None and not isinstance(grs, dict)):
        raise ApiError(400, "settings and grs must be objects")
    try:
        if values:
            save_observing({str(k): float(v) for k, v in values.items()})
        if grs:
            save_grs({str(k): v for k, v in grs.items()})
    except (TypeError, ValueError) as e:
        raise ApiError(400, str(e)) from e
    return observing_state()


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "GET" and path == "/api/ephem/defaults":
        return defaults()
    if method == "GET" and path == "/api/ephem/night":
        return night(q)
    if method == "GET" and path == "/api/ephem/events":
        return events(q)
    if method == "GET" and path == "/api/ephem/season":
        return season(q)
    if method == "GET" and path == "/api/ephem/strip":
        return strip(q)
    if method == "GET" and path == "/api/ephem/ahead":
        return ahead(q)
    if method == "GET" and path == "/api/ephem/stars":
        from derot.core.ephem.facts import stars

        return stars()
    if method == "GET" and path == "/api/ephem/tonight":
        return ahead(q, planets=True)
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
