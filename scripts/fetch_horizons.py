"""Fetch JPL Horizons reference values into tests/data/horizons/ (run once; results are committed).

Only body ids, epochs and public observer locations (geocentre, MPC observatory 568 Mauna Kea)
are sent. Usage: uv run python scripts/fetch_horizons.py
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
    main()
