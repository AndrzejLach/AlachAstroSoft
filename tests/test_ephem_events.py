"""Moon events and GRS transits (Ephemeris E3, docs/design/ephemeris-visual.md §4)."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.events import (
    IMCCE_CODES,
    Event,
    EventEnd,
    EventKind,
    GrsSetting,
    cm_ii,
    double_shadows,
    find_events,
    grs_transits,
    moon_events,
)
from derot.core.ephem.geometry import Site, planet_geometry
from derot.core.ephem.moons import moon_positions

try:
    kernels.load_planetary()
    kernels.load_satellites(Planet.JUPITER)
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
pytestmark = pytest.mark.skipif(not HAVE_KERNELS, reason="JPL kernels not downloaded")

SAT = {"I": "Io", "II": "Europa", "III": "Ganymede", "IV": "Callisto"}

# IMCCE's predictions of the Galilean phenomena (ftp.imcce.fr/pub/ephem/satel/phenjupiter,
# phenE.2026 / phenE.2027, Lainey's theory), TT, as printed: "day hhmm satellite code". Contacts
# are the centre on the limb; eclipses are printed to 0.1 min, the rest to the whole minute
# (truncated: our times average +33 s later, as truncation predicts). Only these instants are kept.
# Every IMCCE contact from 2026-03-08 00:00 to 2026-03-12 00:00 TT (none left out):
IMCCE_2026_03_08_11 = [
    "8 0219 I OC D", "8 0544.5 I EC R", "8 1916 III OC D", "8 2234 III OC R",
    "8 2328 I TR I", "8 2353.0 III EC D", "9 0036 I SH I", "9 0143 I TR E", "9 0252 I SH E",
    "9 0317.3 III EC R", "9 0934 IV OC D", "9 1228 II TR I", "9 1331 IV OC R", "9 1444 II SH I",
    "9 1517 II TR E", "9 1734 II SH E", "9 2022.8 IV EC D", "9 2047 I OC D", "10 0013.3 I EC R",
    "10 0038.4 IV EC R", "10 1755 I TR I", "10 1905 I SH I", "10 2011 I TR E", "10 2121 I SH E",
    "11 0634 II OC D", "11 1149.8 II EC R", "11 1515 I OC D", "11 1842.0 I EC R",
]  # fmt: skip
# Ganymede and Callisto over the season (all four kinds, both years):
IMCCE_2026_06 = [
    "1 0617 IV OC D", "1 1039 IV OC R", "1 1439.8 IV EC D", "1 1916.7 IV EC R",
    "2 2349.1 III EC D", "3 0321.0 III EC R", "6 1357 III SH I", "6 1728 III SH E",
    "18 0843.1 IV EC D", "18 1323.2 IV EC R", "26 1430 IV TR I", "27 0005 IV SH E",
]  # fmt: skip
IMCCE_2027_01 = [
    "5 0847.2 IV EC D", "5 1339.3 IV EC R", "5 1641 IV OC D", "5 2121 IV OC R",
    "13 1915 IV SH I", "14 0002 IV SH E", "14 1941 III TR I", "14 2317 III TR E",
    "22 0247.3 IV EC D", "25 1059.1 III EC D", "25 1616 III OC R", "29 0439 III SH E",
]  # fmt: skip


def _parse(month: str, lines: list[str]) -> list[tuple[float, str, str, bool]]:
    out = []
    for ln in lines:
        d, hm, sat, a, b = ln.split()
        h, m = int(hm[:2]), float(hm[2:])
        jd = Time(f"{month}-{int(d):02d}T00:00:00", scale="tt").jd + (h * 60 + m) / 1440
        out.append((jd, SAT[sat], f"{a} {b}", "." in hm))
    return out


def _contacts(events: list[Event]) -> list[tuple[float, str, str, bool]]:
    """(TT JD, moon, IMCCE code, hidden) of our moon events."""
    out = []
    for e in events:
        if e.kind not in IMCCE_CODES:
            continue
        for end, code in zip((e.start, e.end), IMCCE_CODES[e.kind], strict=True):
            out.append((float(end.time.tt.jd), e.moons[0], code, end.hidden))
    return out


def _check(
    ref: list[tuple[float, str, str, bool]], ours: list[tuple[float, str, str, bool]]
) -> list[float]:
    diffs = []
    for jd, moon, code, tenth in ref:
        near = [o for o in ours if o[1] == moon and o[2] == code and abs(o[0] - jd) * 1440 < 10]
        assert near, f"IMCCE {moon} {code} {Time(jd, format='jd', scale='tt').isot} not found"
        o = min(near, key=lambda o: abs(o[0] - jd))
        assert not o[3], f"{moon} {code} is listed by IMCCE but marked hidden"
        d = (o[0] - jd) * 86400
        # eclipses (0.1 min): within 15 s; whole minutes (truncated): -60..+90 s
        assert (abs(d) < 15) if tenth else (-60 < d < 90), (moon, code, d)
        diffs.append(d)
    return diffs


def test_every_imcce_contact_of_four_days_and_no_other() -> None:
    ref = _parse("2026-03", IMCCE_2026_03_08_11)
    lo, hi = Time("2026-03-08", scale="tt"), Time("2026-03-12", scale="tt")
    ours = _contacts(moon_events(Planet.JUPITER, lo.utc.jd, hi.utc.jd))
    diffs = _check(ref, ours)
    assert 0 < float(np.mean(diffs)) < 45  # truncated minutes: about +30 s on average
    seen = [o for o in ours if not o[3] and lo.jd <= o[0] < hi.jd]
    assert len(seen) == len(ref)  # nothing IMCCE does not list (hidden contacts left out)


@pytest.mark.parametrize(
    ("month", "lines"), [("2026-06", IMCCE_2026_06), ("2027-01", IMCCE_2027_01)]
)
def test_ganymede_and_callisto_over_the_season(month: str, lines: list[str]) -> None:
    ref = _parse(month, lines)
    lo = min(r[0] for r in ref) - 1
    hi = max(r[0] for r in ref) + 1
    _check(ref, _contacts(moon_events(Planet.JUPITER, lo, hi)))
    kinds = {r[2][:2] for r in ref}
    assert kinds >= ({"EC", "OC", "SH"} if month == "2026-06" else {"EC", "OC", "SH", "TR"})


def _state(t: Time, moon: str, kind: EventKind) -> bool:
    _, pos = moon_positions(Planet.JUPITER, t)
    p = next(q for q in pos if q.name == moon)
    return {
        EventKind.TRANSIT: p.in_transit,
        EventKind.OCCULTATION: p.occulted,
        EventKind.SHADOW: p.shadow is not None,
        EventKind.ECLIPSE: p.eclipsed,
    }[kind]


def test_the_fast_model_agrees_with_moon_positions() -> None:
    """Each contact found by the vectorised model is where moon_positions changes state (2 s)."""
    ev = moon_events(
        Planet.JUPITER, Time("2026-03-09", scale="utc").jd, Time("2026-03-10", scale="utc").jd
    )
    assert len(ev) >= 8
    for e in ev:
        for end, on_after in ((e.start, True), (e.end, False)):
            before = Time(end.jd_utc - 2 / 86400, format="jd", scale="utc")
            after = Time(end.jd_utc + 2 / 86400, format="jd", scale="utc")
            assert _state(before, e.moons[0], e.kind) != on_after, (e.id, end.time.isot)
            assert _state(after, e.moons[0], e.kind) == on_after, (e.id, end.time.isot)


def test_double_shadows() -> None:
    def sh(moon: str, a: float, b: float) -> Event:
        return Event(Planet.JUPITER, EventKind.SHADOW, (moon,), EventEnd(a), EventEnd(b))

    ev = [
        sh("Io", 0.0, 0.1),
        sh("Europa", 0.05, 0.2),
        sh("Ganymede", 0.08, 0.3),
        sh("Io", 0.5, 0.6),
    ]
    d = double_shadows(ev)
    assert len(d) == 1
    assert (d[0].start.jd_utc, d[0].end.jd_utc) == (0.05, 0.2)
    assert d[0].moons == ("Europa", "Ganymede", "Io") and d[0].note == "triple"
    # a real one from the scan: inside both moons' shadow transits
    real = find_events(
        Planet.JUPITER,
        Time("2026-03-01", scale="utc").jd,
        Time("2026-05-01", scale="utc").jd,
        kinds={EventKind.SHADOW, EventKind.DOUBLE_SHADOW},
    )
    doubles = [e for e in real if e.kind is EventKind.DOUBLE_SHADOW]
    assert doubles
    mid = Time((doubles[0].start.jd_utc + doubles[0].end.jd_utc) / 2, format="jd", scale="utc")
    _, pos = moon_positions(Planet.JUPITER, mid)
    assert sum(p.shadow is not None for p in pos) >= 2


def test_cm_ii_and_grs_transits() -> None:
    jd = Time(["2026-03-09T21:00:00", "2027-01-18T03:00:00", "2028-08-01T12:00:00"], scale="utc").jd
    for j, cm in zip(jd, cm_ii(np.asarray(jd)), strict=True):
        ref = planet_geometry(Planet.JUPITER, Time(j, format="jd", scale="utc")).cm_deg["II"]
        assert abs((cm - ref + 180) % 360 - 180) < 0.001
    grs = GrsSetting(91.0, Time("2026-06-01", scale="utc").jd, 1.75)
    tr = grs_transits(grs, Time("2027-01-18", scale="utc").jd, Time("2027-01-21", scale="utc").jd)
    assert len(tr) in (7, 8)  # one every ~9 h 55.5 min
    gaps = np.diff([e.start.jd_utc for e in tr]) * 1440
    assert np.all(np.abs(gaps - 595.6) < 2)
    for e in tr:
        cm = planet_geometry(Planet.JUPITER, e.start.time).cm_deg["II"]
        assert abs((cm - float(grs.lon_at(e.start.jd_utc)) + 180) % 360 - 180) < 0.01  # ~1 s


def test_visibility_and_speed() -> None:
    site = Site(50.0, 10.0, 0.0)
    t0 = time.perf_counter()
    ev = find_events(
        Planet.JUPITER,
        Time("2026-12-01", scale="utc").jd,
        Time("2027-03-01", scale="utc").jd,
        site=site,
        grs=GrsSetting(91.0, Time("2026-06-01", scale="utc").jd, 1.75),
    )
    took = time.perf_counter() - t0
    assert took < 5.0, took  # 90 days of Jupiter, cold (kernels loaded)
    kinds = {e.kind for e in ev}
    assert kinds == set(EventKind)
    assert {e.observable for e in ev} == {"all", "part", "none"}
    for e in ev:
        assert e.start.planet_alt_deg is not None and e.start.sun_alt_deg is not None
        if e.observable == "all":
            assert e.start.observable and e.end.observable
            assert e.start.sun_alt_deg < -12 and e.start.planet_alt_deg > 20


def test_config_grs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from derot.core import config

    monkeypatch.setenv("DEROT_CONFIG", str(tmp_path / "config.toml"))
    s = config.grs_settings()
    assert s["grs_lon_ii"] == 91.0 and s["default"]
    config.save_grs({"grs_lon_ii": 362.5, "grs_epoch": "2026-12-01"})
    s = config.grs_settings()
    assert s["grs_lon_ii"] == 2.5 and s["grs_epoch"] == "2026-12-01" and not s["default"]
    assert s["grs_drift_deg_per_month"] == 1.75
    with pytest.raises(ValueError):
        config.save_grs({"grs_epoch": "soon"})
    with pytest.raises(ValueError):
        config.save_grs({"grs_drift_deg_per_month": 50})
    with pytest.raises(ValueError):
        config.save_grs({"colour": 1})
