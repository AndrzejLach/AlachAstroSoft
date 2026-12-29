"""Fetch JPL Horizons reference values into tests/data/horizons/ (run once; results are committed).

Only body ids, epochs and public observer locations (geocentre, MPC observatory 568 Mauna Kea,
and the made-up sea-level sites in SKY_SITES) are sent.
Usage: uv run python scripts/fetch_horizons.py [--sky | --facts]
(``--sky`` fetches only the night-planner fixtures: alt/az, twilight, rise/transit/set).
"""

from __future__ import annotations

import csv
import io
import json
import ssl
import time
import urllib.parse
import urllib.request
from pathlib import Path

import certifi
import numpy as np

API = "https://ssd.jpl.nasa.gov/api/horizons.api"
OUT = Path(__file__).resolve().parent.parent / "tests" / "data" / "horizons"
CTX = ssl.create_default_context(cafile=certifi.where())

PLANETS = {
    "mercury": "199",
    "venus": "299",
    "mars": "499",
    "jupiter": "599",
    "saturn": "699",
    "uranus": "799",
    "neptune": "899",
}
MOONS = {
    "jupiter": ["501", "502", "503", "504"],
    "saturn": ["601", "602", "603", "604", "605", "606", "607", "608"],
    "uranus": ["701", "702", "703", "704", "705"],
    "neptune": ["801"],
}
# 1 astrometric RA/Dec, 2 apparent RA/Dec, 10 illuminated fraction, 13 angular diameter,
# 14 observer sub-lon/lat, 15 Sun sub-lon/lat, 17 north pole PA & distance, 19 r, 20 delta,
# 24 Sun-Target-Observer angle (phase angle)
PLANET_QUANTITIES = "1,2,10,13,14,15,17,19,20,24"
MOON_QUANTITIES = "1,2"

JD_START = 2447892.5  # 1990-01-01
JD_END = 2466154.5  # 2040-12-31
SESSION_JD = 2461353.36516  # Saturn 2026-11-08 20:45:50 UT (owner test data)


def epochs(seed: int, n: int = 40) -> list[float]:
    rng = np.random.default_rng(seed)
    jds = sorted(float(round(x, 6)) for x in rng.uniform(JD_START, JD_END, n))
    return [*jds, SESSION_JD]


def query(command: str, center: str, quantities: str, jds: list[float]) -> list[dict[str, str]]:
    params = {
        "format": "json",
        "COMMAND": f"'{command}'",
        "OBJ_DATA": "NO",
        "MAKE_EPHEM": "YES",
        "EPHEM_TYPE": "OBSERVER",
        "CENTER": f"'{center}'",
        "TLIST": " ".join(f"'{jd}'" for jd in jds),
        "TLIST_TYPE": "JD",
        "TIME_TYPE": "UT",
        "TIME_DIGITS": "FRACSEC",
        "QUANTITIES": f"'{quantities}'",
        "ANG_FORMAT": "DEG",
        "EXTRA_PREC": "YES",
        "CSV_FORMAT": "YES",
        "CAL_FORMAT": "JD",
    }
    url = API + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, context=CTX, timeout=120) as resp:
        result = json.load(resp)["result"]
    if "$$SOE" not in result:
        raise RuntimeError(f"Horizons error for {command}:\n{result[:2000]}")
    header_block, rest = result.split("$$SOE", 1)
    body = rest.split("$$EOE", 1)[0].strip()
    header_line = [ln for ln in header_block.strip().splitlines() if ln.strip()][-2]
    if not header_line.lstrip().startswith("Date"):
        header_line = next(ln for ln in header_block.splitlines() if ln.lstrip().startswith("Date"))
    names = [h.strip() for h in header_line.split(",")]
    rows = []
    for rec in csv.reader(io.StringIO(body)):
        rows.append({n: v.strip() for n, v in zip(names, rec, strict=False) if n})
    return rows


def save(name: str, rows: list[dict[str, str]]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{name}.csv"
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"{path.relative_to(OUT.parent.parent.parent)}: {len(rows)} rows")


# Night planner (Ephemeris E1): made-up sea-level sites (no horizon dip in Horizons' TVH rise/set)
SKY_SITES = {
    "n50": (50.0, 10.0),  # mid-northern
    "s33": (-33.0, 151.0),  # southern
    "n62": (62.0, 25.0),  # no astronomical darkness in summer
}
SKY_NIGHTS = ["2027-01-18", "2027-04-02", "2027-06-21", "2027-10-05"]


def sky_query(command: str, site: tuple[float, float], **kw: str) -> list[list[str]]:
    """Raw CSV rows of an airless apparent az/el table from a site (quantity 4)."""
    lat, lon = site
    params = {
        "format": "json",
        "COMMAND": f"'{command}'",
        "OBJ_DATA": "NO",
        "MAKE_EPHEM": "YES",
        "EPHEM_TYPE": "OBSERVER",
        "CENTER": "'coord@399'",
        "COORD_TYPE": "GEODETIC",
        "SITE_COORD": f"'{lon},{lat},0'",
        "QUANTITIES": "'4'",
        "ANG_FORMAT": "DEG",
        "EXTRA_PREC": "YES",
        "CSV_FORMAT": "YES",
        "TIME_DIGITS": "MINUTES",
        **kw,
    }
    url = API + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, context=CTX, timeout=120) as resp:
        result = json.load(resp)["result"]
    if "$$SOE" not in result:
        raise RuntimeError(f"Horizons error for {command}:\n{result[:2000]}")
    body = result.split("$$SOE", 1)[1].split("$$EOE", 1)[0].strip()
    return [[c.strip() for c in rec] for rec in csv.reader(io.StringIO(body))]


def _utc(text: str) -> str:
    from datetime import datetime

    return datetime.strptime(text, "%Y-%b-%d %H:%M").strftime("%Y-%m-%dT%H:%M")


def main_sky() -> None:
    from datetime import date, timedelta

    rng = np.random.default_rng(4242)
    for key, site in SKY_SITES.items():
        # 1) alt/az of the Sun and every planet at random epochs (TLIST, UT)
        altaz: list[dict[str, str]] = []
        for body in ["10", *PLANETS.values()]:
            jds = sorted(float(round(x, 6)) for x in rng.uniform(JD_START, JD_END, 12))
            recs = sky_query(
                body, site, TLIST=" ".join(f"'{j}'" for j in jds), TLIST_TYPE="JD",
                TIME_TYPE="UT", CAL_FORMAT="JD", TIME_DIGITS="FRACSEC",
            )  # fmt: skip
            for rec in recs:
                altaz.append({"body": body, "jd_ut": rec[0], "az": rec[3], "el": rec[4]})
            time.sleep(0.5)
        save(f"sky_{key}_altaz", altaz)
        # 2) twilight: the solar-presence flag every minute over each night, kept at its changes
        twi: list[dict[str, str]] = []
        rts: list[dict[str, str]] = []
        for night in SKY_NIGHTS:
            d0 = date.fromisoformat(night)
            start, stop = f"{d0} 00:00", f"{d0 + timedelta(days=2)} 00:00"
            recs = sky_query(
                "10", site, START_TIME=f"'{start}'", STOP_TIME=f"'{stop}'", STEP_SIZE="'1 m'"
            )
            prev = None
            for rec in recs:
                flag = rec[1] or "-"
                if prev is not None and flag != prev[1]:
                    twi.append({"night": night, "before": _utc(prev[0]), "after": _utc(rec[0]),
                                "from": prev[1], "to": flag, "el_after": rec[4]})  # fmt: skip
                prev = (rec[0], flag)
            time.sleep(0.5)
            # 3) rise / transit / set (true visual horizon, sea level) of the Sun and four planets
            for body in ["10", "299", "499", "599", "699"]:
                recs = sky_query(
                    body, site, START_TIME=f"'{start}'", STOP_TIME=f"'{stop}'",
                    STEP_SIZE="'1 m'", R_T_S_ONLY="'TVH'",
                )  # fmt: skip
                for rec in recs:
                    rts.append({"night": night, "body": body, "utc": _utc(rec[0]), "event": rec[2],
                                "az": rec[3], "el": rec[4]})  # fmt: skip
                time.sleep(0.5)
        save(f"sky_{key}_twilight", twi)
        save(f"sky_{key}_rts", rts)


def main_facts() -> None:
    """Facts for imagers (core/ephem/facts.py): magnitude, elongation, constellation, Mars' Ls."""
    out: list[dict[str, str]] = []
    for i, (planet, pid) in enumerate(PLANETS.items()):
        for r in query(pid, "500@399", "9,23,29,44", epochs(seed=700 + i, n=15)[:-1]):
            out.append({"planet": planet, **r})
        time.sleep(1)
    save("facts", out)
    save("moon", query("301", "500@399", "2,10", epochs(seed=800, n=15)[:-1]))


def main() -> None:
    for i, (planet, pid) in enumerate(PLANETS.items()):
        jds = epochs(seed=100 + i)
        save(planet, query(pid, "500@399", PLANET_QUANTITIES, jds))
        time.sleep(1)
        for mid in MOONS.get(planet, []):
            save(f"{planet}_moon_{mid}", query(mid, "500@399", MOON_QUANTITIES, jds[::2]))
            time.sleep(1)
    # Topocentric check: Jupiter from Mauna Kea (MPC 568)
    save("jupiter_topo568", query("599", "568@399", PLANET_QUANTITIES, epochs(seed=999, n=10)))


if __name__ == "__main__":
    import sys

    if "--sky" in sys.argv:
        main_sky()
    elif "--facts" in sys.argv:
        main_facts()
    else:
        main()
