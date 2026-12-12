"""Ephemeris night planner (E1): altitudes, twilight, rising/transit/setting against JPL Horizons.

Fixtures: ``scripts/fetch_horizons.py --sky`` (made-up sea-level sites, airless apparent az/el,
the solar-presence flag every minute kept at its changes, and TVH rise/transit/set rows).
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import Site, planet_geometry
from derot.core.ephem.sky import SUN, TWILIGHT_DEG, altaz, crossings, horizon_deg, transits

DATA = Path(__file__).parent / "data" / "horizons"
SITES = {"n50": Site(50.0, 10.0, 0.0), "s33": Site(-33.0, 151.0, 0.0), "n62": Site(62.0, 25.0, 0.0)}
BODIES = {
    "10": SUN, "199": Planet.MERCURY, "299": Planet.VENUS, "499": Planet.MARS,
    "599": Planet.JUPITER, "699": Planet.SATURN, "799": Planet.URANUS, "899": Planet.NEPTUNE,
}  # fmt: skip
# Horizons' solar-presence flag -> the Sun altitude that separates it from the next darker one
FLAG_LEVEL = {"*": horizon_deg(SUN), "C": TWILIGHT_DEG["civil"], "N": TWILIGHT_DEG["nautical"],
              "A": TWILIGHT_DEG["astronomical"]}  # fmt: skip
DARKER = {"*": "C", "C": "N", "N": "A", "A": "-"}


def _kernels() -> None:
    try:
        kernels.load_planetary()
    except kernels.KernelMissing:
        pytest.skip("JPL kernels not downloaded")


def rows(name: str) -> list[dict[str, str]]:
    with (DATA / f"{name}.csv").open() as fh:
        return list(csv.DictReader(fh))


def jd(text: str) -> float:
    return float(Time(text, scale="utc").jd)


@pytest.mark.parametrize("key", list(SITES))
def test_altitude_and_azimuth_match_horizons(key: str) -> None:
    _kernels()
    site = SITES[key]
    rs = rows(f"sky_{key}_altaz")
    for body in set(r["body"] for r in rs):
        sel = [r for r in rs if r["body"] == body]
        alt, az = altaz(BODIES[body], np.array([float(r["jd_ut"]) for r in sel]), site)
        el = np.array([float(r["el"]) for r in sel])
        daz = (az - np.array([float(r["az"]) for r in sel]) + 180.0) % 360.0 - 180.0
        assert np.max(np.abs(alt - el)) < 0.01, body  # acceptance 0.1 deg; we get ~0.001
        assert np.max(np.abs(daz * np.cos(np.radians(el)))) < 0.01, body


def _levels(frm: str, to: str) -> tuple[float, bool]:
    """Sun altitude crossed between two flags, and whether the Sun is rising."""
    if DARKER.get(frm) == to:
        return FLAG_LEVEL[frm], False
    assert DARKER.get(to) == frm, (frm, to)
    return FLAG_LEVEL[to], True


@pytest.mark.parametrize("key", list(SITES))
def test_twilight_and_sun_rise_set_match_horizons(key: str) -> None:
    _kernels()
    site = SITES[key]
    for r in rows(f"sky_{key}_twilight"):
        level, rising = _levels(r["from"], r["to"])
        before, after = jd(r["before"]), jd(r["after"])
        found = [
            c
            for c in crossings(SUN, site, before - 0.02, after + 0.02, level)
            if c.rising == rising
        ]
        assert len(found) == 1, r
        # Horizons' flag changes between two whole minutes: ours must lie within that minute
        # (+-30 s of slack for its minute grid), i.e. within 1 min of Horizons
        assert before - 30 / 86400 <= found[0].jd_utc <= after + 30 / 86400, (r, found)


@pytest.mark.parametrize("key", list(SITES))
def test_rise_transit_set_match_horizons(key: str) -> None:
    _kernels()
    site = SITES[key]
    worst = 0.0
    for r in rows(f"sky_{key}_rts"):
        if r["event"] not in ("r", "t", "s"):
            continue  # other Horizons markers (e.g. "e") are not rise/transit/set
        body, t = BODIES[r["body"]], jd(r["utc"])
        a, b = t - 0.02, t + 0.02
        if r["event"] == "t":
            got = transits(body, site, a, b, step_min=10.0)
        else:
            got = [
                c.jd_utc
                for c in crossings(body, site, a, b, horizon_deg(body))
                if c.rising == (r["event"] == "r")
            ]
        assert len(got) == 1, r
        # Horizons prints the first whole minute after the event: ours lies in the minute before
        worst = max(worst, abs((got[0] - t) * 86400.0 + 30.0))
    assert worst < 35.0, worst


def test_night_plan_mid_latitude_winter() -> None:
    from derot.core.ephem.night import night_plan

    _kernels()
    site = SITES["n50"]
    p = night_plan(Planet.JUPITER, date(2027, 1, 18), site, sun_limit_deg=-12, min_alt_deg=20)
    assert p.sunset_jd is not None and p.sunrise_jd is not None
    assert p.start_jd < p.sunset_jd < p.twilight["nautical"][0] < p.twilight["nautical"][1]  # type: ignore[operator]
    assert p.dark is not None
    assert abs(p.dark.start_jd - p.twilight["nautical"][0]) < 1e-6  # type: ignore[operator]
    assert p.planet_rise_jd and p.planet_transit_jd and p.planet_set_jd
    assert p.planet_rise_jd < p.planet_transit_jd < p.planet_set_jd
    # every observable stretch: Sun below the limit and Jupiter above 20 deg inside, not outside
    assert p.observable
    for i in p.observable:
        inside = np.linspace(i.start_jd, i.end_jd, 30)[1:-1]
        assert np.all(altaz(SUN, inside, site)[0] < -12)
        assert np.all(altaz(Planet.JUPITER, inside, site)[0] > 20)
    first = p.observable[0].start_jd
    sun, jup = (
        altaz(SUN, first - 2 / 1440, site)[0][0],
        altaz(Planet.JUPITER, first - 2 / 1440, site)[0][0],
    )
    assert sun > -12 or jup < 20
    # highest point = the transit
    assert abs(p.max_alt_jd - p.planet_transit_jd) < 1e-9
    assert p.max_alt_deg >= max(p.samples["alt"]) - 1e-6


def test_night_plan_interpolated_cm_and_diameter_are_exact_enough() -> None:
    from derot.core.ephem.night import night_plan

    _kernels()
    site = SITES["n50"]
    p = night_plan(Planet.JUPITER, date(2027, 1, 18), site)
    for i in (7, 101, 222):
        j = p.samples["jd"][i]
        g = planet_geometry(Planet.JUPITER, Time(j, format="jd", scale="utc"), site)
        for s, v in g.cm_deg.items():
            assert abs((p.samples["cm"][s][i] - v + 180) % 360 - 180) < 0.02, s
        assert abs(p.samples["diameter"][i] - g.eq_diameter_arcsec) < 0.001


def test_white_nights_have_no_dark_and_twilight_planets_use_the_horizon() -> None:
    from derot.core.ephem.night import night_plan

    _kernels()
    site = SITES["n62"]
    p = night_plan(Planet.SATURN, date(2027, 6, 21), site, sun_limit_deg=-12)
    assert p.dark is None and p.observable == []
    assert p.twilight["astronomical"] == (None, None)
    assert p.sunset_jd is not None  # the Sun still sets at 62 N
    v = night_plan(Planet.VENUS, date(2027, 1, 18), SITES["n50"])
    assert v.sun_limit_deg == 0.0  # owner: Venus and Mercury are imaged in twilight


def test_night_of_a_moment_and_its_bounds() -> None:
    from derot.core.ephem.night import night_bounds, night_of

    site = SITES["n50"]  # 10 E: local mean noon = 11:20 UT
    a, b = night_bounds(date(2027, 1, 18), site)
    assert Time(a, format="jd").isot.startswith("2027-01-18T11:20")
    assert b - a == pytest.approx(1.0)
    assert night_of(Time("2027-01-19T03:00:00"), site) == date(2027, 1, 18)
    assert night_of(Time("2027-01-18T12:00:00"), site) == date(2027, 1, 18)
    assert night_of(Time("2027-01-18T11:00:00"), site) == date(2027, 1, 17)
    west = Site(40.0, -120.0, 0.0)  # local noon 20:00 UT
    assert night_of(Time("2027-01-19T06:00:00"), west) == date(2027, 1, 18)


def test_moment_facts() -> None:
    from derot.core.ephem.night import moment

    _kernels()
    m = moment(Planet.JUPITER, Time("2027-01-18T22:00:00"), SITES["n50"])
    assert m["sky"]["night"] == "2027-01-18"
    alt = altaz(Planet.JUPITER, jd("2027-01-18T22:00:00"), SITES["n50"])[0][0]
    assert m["sky"]["alt_deg"] == pytest.approx(alt, abs=0.01)
    assert m["sky"]["sun_alt_deg"] < -18
    assert 1.0 < m["sky"]["airmass"] < 2.0
    assert len(m["moons"]) == 4 and "CM II" in m["geometry"]
    g = moment(Planet.MARS, Time("2027-01-18T22:00:00"), None)
    assert g["sky"] is None and g["moons"] == []


def test_observing_limits_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from derot.core import config

    monkeypatch.setenv("DEROT_CONFIG", str(tmp_path / "config.toml"))
    assert config.observing_limits("jupiter") == (-12.0, 20.0)
    assert config.observing_limits("venus") == (0.0, 20.0)
    assert config.observing_limits("mercury")[0] == 0.0
    config.save_observing({"sun_limit_deg": -15, "min_altitude_deg": 25, "sun_limit_mars_deg": -6})
    assert config.observing_limits("jupiter") == (-15.0, 25.0)
    assert config.observing_limits("mars") == (-6.0, 25.0)
    assert config.observing_limits("venus")[0] == 0.0
    with pytest.raises(ValueError):
        config.save_observing({"sun_limit_deg": 5})
    with pytest.raises(ValueError):
        config.save_observing({"colour": 1})


def test_night_plan_speed() -> None:
    import time

    from derot.core.ephem.night import night_plan

    _kernels()
    night_plan(Planet.SATURN, date(2027, 1, 18), SITES["n50"])  # warm the kernels
    t0 = time.perf_counter()
    night_plan(Planet.JUPITER, date(2027, 1, 19), SITES["n50"])
    assert time.perf_counter() - t0 < 0.5


def test_cli_night(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from typer.testing import CliRunner

    from derot.cli.main import app

    _kernels()
    monkeypatch.setenv("DEROT_CONFIG", str(tmp_path / "config.toml"))
    r = CliRunner().invoke(
        app, ["ephem", "jupiter", "--night", "2027-01-18", "--site", "50,10", "--step", "1h"]
    )
    assert r.exit_code == 0, r.output
    assert "transit 01:17" in r.output and "Observable" in r.output and "20:16-05:53" in r.output
    j = CliRunner().invoke(
        app, ["ephem", "jupiter", "--night", "2027-01-18", "--site", "50,10", "-f", "json"]
    )
    assert json.loads(j.output)["planet_transit"].startswith("2027-01-19T01:17")
    bad = CliRunner().invoke(app, ["ephem", "jupiter", "--night", "2027-01-18", "--site", "geo"])
    assert bad.exit_code != 0


# -- season strip (E6) ---------------------------------------------------------------------------


def test_season_matches_the_night_planner_and_the_table() -> None:
    """Each night of the strip: transit time and altitude as the night planner's, observable hours
    within the 10-minute grid, and diameter / phase / B exactly the ephemeris table's at the
    transit (to its rounding)."""
    import time as _time

    from derot.core.ephem.night import night_plan
    from derot.core.ephem.season import season, season_report

    _kernels()
    site = SITES["n50"]
    first = date(2026, 9, 1)
    t0 = _time.perf_counter()
    rep = season_report(Planet.SATURN, first, 120, site)
    assert _time.perf_counter() - t0 < 5.0
    nights = rep["nights"]
    assert len(nights) == 120 and nights[0]["night"] == "2026-09-01"
    raw = season(Planet.SATURN, first, 120, site)
    for k in (0, 37, 119):
        r, s = nights[k], raw[k]
        plan = night_plan(Planet.SATURN, s.night, site, step_min=10)
        assert s.transit_jd is not None and plan.planet_transit_jd is not None
        assert abs(s.transit_jd - plan.planet_transit_jd) * 86400 < 1
        assert abs(r["transit_alt_deg"] - plan.max_alt_deg) < 0.006
        assert abs(r["observable_h"] - plan.observable_minutes / 60) <= 2 * 10 / 60
        g = planet_geometry(Planet.SATURN, Time(s.transit_jd, format="jd", scale="utc"), site)
        assert r["diameter_arcsec"] == round(g.eq_diameter_arcsec, 2)
        assert r["phase_deg"] == round(g.phase_angle_deg, 2)
        assert r["ring_b_deg"] == round(g.de_centric_deg, 2)
    # Saturn's 2026 opposition (4 Oct): smallest phase and the elongation through +-180
    best = min(nights, key=lambda r: r["phase_deg"])
    assert best["night"] in ("2026-10-03", "2026-10-04")
    assert nights[0]["elongation_deg"] < -90 < 90 < nights[-1]["elongation_deg"]


def test_season_without_rings_and_limits() -> None:
    from derot.core.ephem.season import season

    _kernels()
    s = season(Planet.JUPITER, date(2027, 1, 1), 3, SITES["n50"])
    assert all(n.ring_b_deg is None for n in s)
    assert all(0 < n.observable_h <= n.dark_h <= 24 for n in s)
    with pytest.raises(ValueError):
        season(Planet.JUPITER, date(2027, 1, 1), 0, SITES["n50"])
