"""Coming nights and All planets: the same numbers as the night planner, row by row."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.ahead import all_planets, coming_nights, star
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import Site
from derot.core.ephem.night import night_plan, plan_dict
from derot.core.ephem.sky import altaz
from derot.service.api import ApiError
from derot.service.ephem_api import routes

SITE = Site(50.0, 10.0, 0.0)
try:
    kernels.load_planetary()
    HAVE = True
except kernels.KernelMissing:
    HAVE = False
needs_kernels = pytest.mark.skipif(not HAVE, reason="JPL kernels not downloaded")


def test_stars_are_apart_and_need_a_choice() -> None:
    assert star([1.0, 2.0, 0.0, 3.0]) == set()  # three good nights: nothing to choose
    s = star([float(i) for i in range(1, 21)])
    assert s == {19, 14, 9}
    assert star([0.0] * 10) == set()


@needs_kernels
def test_rows_equal_the_night_plan() -> None:
    first = date(2026, 12, 20)
    rows = coming_nights(Planet.SATURN, first, 30, SITE)
    assert [r["night"] for r in rows] == [
        (first + timedelta(days=k)).isoformat() for k in range(30)
    ]
    assert 1 <= sum(r["star"] for r in rows) <= 3
    for k in (0, 13, 29):
        p = plan_dict(night_plan(Planet.SATURN, first + timedelta(days=k), SITE))
        r = rows[k]
        assert r["observable"] == [[i["start"], i["end"]] for i in p["observable"]]
        assert r["observable_minutes"] == p["observable_minutes"]
        assert (r["best_time"], r["sunset"]) == (p["best"]["time"], p["sunset"])
        assert r["best_alt_deg"] == pytest.approx(p["best"]["alt_deg"], abs=0.06)


@needs_kernels
@pytest.mark.parametrize("planet", [Planet.JUPITER, Planet.SATURN, Planet.VENUS])
def test_best_is_the_highest_observable_point(planet: Planet) -> None:
    p = night_plan(planet, date(2026, 12, 28), SITE, step_min=2.0)
    best = p.best()
    if not p.observable:
        assert best is None
        return
    assert best is not None
    seen = [
        a
        for j, a in zip(p.samples["jd"], p.samples["alt"], strict=True)
        if any(i.start_jd <= j <= i.end_jd for i in p.observable)
    ]
    assert best[1] >= max(seen) - 0.01
    assert altaz(planet, best[0], SITE)[0][0] == pytest.approx(best[1])


@needs_kernels
def test_all_planets_each_with_its_limits() -> None:
    rows = all_planets(date(2026, 12, 28), SITE)
    assert [r["planet"] for r in rows] == [p.value for p in Planet]
    for r in rows:
        p = night_plan(Planet(r["planet"]), date(2026, 12, 28), SITE)
        assert r["observable_minutes"] == round(p.observable_minutes, 1)


@needs_kernels
def test_service() -> None:
    q = {"planet": "saturn", "from": "2026-12-20", "nights": "3", "site": "50,10,0"}
    out = routes("GET", "/api/ephem/ahead", q, {})
    assert len(out["rows"]) == 3 and out["from"] == "2026-12-20" and out["tonight"]
    t = routes("GET", "/api/ephem/tonight", {"date": "2026-12-28", "site": "50,10,0"}, {})
    assert len(t["rows"]) == 7 and t["planet"] is None
    assert routes("GET", "/api/ephem/ahead", {"site": "geo"}, {})["needs_site"] is True
    for bad in ({"nights": "9999"}, {"from": "soon"}, {"planet": "pluto"}):
        with pytest.raises(ApiError):
            routes("GET", "/api/ephem/ahead", {**q, **bad}, {})


@needs_kernels
def test_grs_checked_follows_a_save(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from derot.core import config

    monkeypatch.setattr(config, "config_path", lambda: tmp_path / "config.toml")
    assert config.grs_settings()["grs_checked"] == config.GRS_DEFAULTS["grs_checked"]
    config.save_grs({"grs_lon_ii": 95.0})
    assert config.grs_settings()["grs_checked"] == str(Time.now().to_datetime().date())
