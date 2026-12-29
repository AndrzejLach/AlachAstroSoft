"""Facts for imagers against JPL Horizons (fixtures: scripts/fetch_horizons.py --facts)."""

from __future__ import annotations

import csv
import math
from pathlib import Path

import pytest
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.facts import (
    _illuminated,
    facts,
    mars_ls,
    mars_season,
    moon_at,
    next_dichotomy,
    refraction_arcmin,
)
from derot.core.ephem.geometry import Site
from derot.core.ephem.night import moment

DATA = Path(__file__).parent / "data" / "horizons"
SITE = Site(50.0, 10.0, 200.0)
try:
    kernels.load_planetary()
    HAVE = True
except kernels.KernelMissing:
    HAVE = False
needs_kernels = pytest.mark.skipif(not HAVE, reason="JPL kernels not downloaded")


def rows(name: str) -> list[dict[str, str]]:
    with (DATA / f"{name}.csv").open() as fh:
        return list(csv.DictReader(fh))


def when(r: dict[str, str]) -> Time:
    return Time(float(next(v for k, v in r.items() if k.startswith("Date"))), format="jd")


@needs_kernels
@pytest.mark.parametrize("planet", list(Planet))
def test_magnitude_elongation_constellation_match_horizons(planet: Planet) -> None:
    from derot.core.ephem.facts import _constellation_names

    # Mallama & Hilton without Mars' rotation terms; Mercury's phase curve is steep
    tol = {Planet.MERCURY: 0.15, Planet.MARS: 0.12}.get(planet, 0.04)
    sel = [r for r in rows("facts") if r["planet"] == planet.value]
    assert len(sel) == 15
    for r in sel:
        f = facts(planet, when(r))
        assert abs(f["magnitude"] - float(r["APmag"])) < tol
        assert abs(f["elongation"]["deg"] - float(r["S-O-T"])) < 0.06
        assert f["elongation"]["side"] == ("east" if r["/r"] == "/T" else "west")
        assert f["constellation"] == _constellation_names()[r["Cnst"]]
        if planet is Planet.MARS:
            d = (f["mars"]["ls_deg"] - float(r["App_Lon_Sun"]) + 180) % 360 - 180
            assert abs(d) < 0.1


@needs_kernels
def test_moon_phase_and_distance_match_horizons() -> None:
    p = Planet.JUPITER
    from derot.core.ephem.geometry import planet_geometry

    for r in rows("moon"):
        t = when(r)
        m = moon_at(p, t, None)
        ra, dec = (float(v) for k, v in r.items() if "a-app" in k)
        g = planet_geometry(p, t)
        a, b = math.radians(dec), math.radians(g.dec_deg)
        c = math.sin(a) * math.sin(b) + math.cos(a) * math.cos(b) * math.cos(
            math.radians(ra - g.ra_deg)
        )
        assert m["away_deg"] is not None and m["lit"] is not None
        assert abs(m["away_deg"] - math.degrees(math.acos(c))) < 0.1
        assert abs(m["lit"] * 100 - float(r["Illu%"])) < 0.1
        assert m["alt_deg"] is None


@needs_kernels
def test_dichotomy_is_half_lit_and_next() -> None:
    d = next_dichotomy(Planet.VENUS, 2461300)
    assert d is not None and d > 2461300
    assert abs(float(_illuminated(Planet.VENUS, d)[0]) - 0.5) < 1e-4  # type: ignore[arg-type]
    assert facts(Planet.JUPITER, Time(2461300.0, format="jd"))["dichotomy"] is None


@needs_kernels
def test_moment_carries_the_facts() -> None:
    f = moment(Planet.SATURN, Time("2026-12-28T18:00:00", scale="utc"), SITE)["facts"]
    assert f["constellation"] == "Cetus" and 0.5 < f["dispersion_arcsec"] < 1.5
    assert 0 < f["refraction_arcmin"] < 3
    below = moment(Planet.SATURN, Time("2026-12-28T04:00:00", scale="utc"), SITE)["facts"]
    assert below["dispersion_arcsec"] is None and below["moon"]["alt_deg"] is not None


def test_air_and_mars_season() -> None:
    assert abs(refraction_arcmin(0.0) - 29.0) < 1.0  # Saemundsson at the horizon
    assert abs(refraction_arcmin(45.0) - 1.0) < 0.05
    assert "dust" in mars_season(250) and "dust" not in mars_season(20)
    assert abs(mars_ls(2451549.50074) - 277.187) < 0.01  # Mars24's worked example, 2000-01-06
