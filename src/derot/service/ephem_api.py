"""Ephemeris tab API: the same table the Qt tab shows (``core/ephem/table.py``)."""

from __future__ import annotations

import csv
import io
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


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "GET" and path == "/api/ephem/defaults":
        return defaults()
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
