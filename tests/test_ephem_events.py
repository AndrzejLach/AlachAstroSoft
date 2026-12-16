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
    MUTUAL_KINDS,
    RING_KINDS,
    Event,
    EventEnd,
    EventKind,
    GrsSetting,
    cm_ii,
    double_shadows,
    find_events,
    grs_transits,
    moon_events,
    mutual_events,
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
    "8 0219 I OC D",
    "8 0544.5 I EC R",
    "8 1916 III OC D",
    "8 2234 III OC R",
    "8 2328 I TR I",
    "8 2353.0 III EC D",
    "9 0036 I SH I",
    "9 0143 I TR E",
    "9 0252 I SH E",
    "9 0317.3 III EC R",
    "9 0934 IV OC D",
    "9 1228 II TR I",
    "9 1331 IV OC R",
    "9 1444 II SH I",
    "9 1517 II TR E",
    "9 1734 II SH E",
    "9 2022.8 IV EC D",
    "9 2047 I OC D",
    "10 0013.3 I EC R",
    "10 0038.4 IV EC R",
    "10 1755 I TR I",
    "10 1905 I SH I",
    "10 2011 I TR E",
    "10 2121 I SH E",
    "11 0634 II OC D",
    "11 1149.8 II EC R",
    "11 1515 I OC D",
    "11 1842.0 I EC R",
]
# Ganymede and Callisto over the season (all four kinds, both years):
IMCCE_2026_06 = [
    "1 0617 IV OC D",
    "1 1039 IV OC R",
    "1 1439.8 IV EC D",
    "1 1916.7 IV EC R",
    "2 2349.1 III EC D",
    "3 0321.0 III EC R",
    "6 1357 III SH I",
    "6 1728 III SH E",
    "18 0843.1 IV EC D",
    "18 1323.2 IV EC R",
    "26 1430 IV TR I",
    "27 0005 IV SH E",
]
IMCCE_2027_01 = [
    "5 0847.2 IV EC D",
    "5 1339.3 IV EC R",
    "5 1641 IV OC D",
    "5 2121 IV OC R",
    "13 1915 IV SH I",
    "14 0002 IV SH E",
    "14 1941 III TR I",
    "14 2317 III TR E",
    "22 0247.3 IV EC D",
    "25 1059.1 III EC D",
    "25 1616 III OC R",
    "29 0439 III SH E",
]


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
    assert kinds == set(EventKind) - set(RING_KINDS)  # Jupiter has no rings to speak of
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
    from datetime import date

    assert s["grs_checked"] == date.today().isoformat()  # saving a value counts as a check
    config.save_grs({"grs_checked": "2026-12-20"})
    assert config.grs_settings()["grs_checked"] == "2026-12-20"
    with pytest.raises(ValueError):
        config.save_grs({"grs_epoch": "soon"})
    with pytest.raises(ValueError):
        config.save_grs({"grs_drift_deg_per_month": 50})
    with pytest.raises(ValueError):
        config.save_grs({"colour": 1})


# -- Saturn (E4) -------------------------------------------------------------------------------

# IMCCE's Saturn phenomena (opale.imcce.fr satellite phenomena, UTC, their default theories: TASS /
# NOE / SAI). "greatest" = the moon's (or shadow's) centre on the limb, our convention. A handful
# typed in by hand; the full comparison (250 contacts over 7 windows) is in
# docs/validation/ephemeris-visual.md.
SATURN_IMCCE = [
    ("Titan", "shadow", "start", "2025-01-07T16:36:18"),
    ("Titan", "shadow", "end", "2025-01-07T21:24:34"),
    ("Titan", "shadow", "start", "2025-01-23T15:38:38"),
    ("Titan", "transit", "start", "2025-09-20T04:48:08"),
    ("Titan", "shadow", "start", "2025-09-20T04:54:51"),
    ("Titan", "shadow", "end", "2025-09-20T07:47:18"),
    ("Titan", "transit", "end", "2025-09-20T08:24:03"),
    ("Rhea", "transit", "start", "2025-01-08T05:08:24"),
    ("Rhea", "shadow", "end", "2025-01-08T09:41:33"),
    ("Rhea", "occultation", "start", "2025-01-24T00:48:22"),
    ("Rhea", "eclipse", "end", "2025-01-24T05:20:54"),
    ("Dione", "shadow", "start", "2025-01-07T00:23:06"),
    ("Dione", "occultation", "end", "2025-09-20T02:34:16"),
    ("Tethys", "eclipse", "start", "2025-09-20T09:25:56"),
    ("Tethys", "occultation", "end", "2025-09-20T12:24:03"),
    ("Enceladus", "eclipse", "start", "2025-09-20T21:12:12"),
    ("Enceladus", "occultation", "end", "2025-09-20T23:52:30"),
    ("Mimas", "eclipse", "start", "2025-09-20T20:21:40"),
    ("Mimas", "occultation", "end", "2025-09-20T00:06:07"),
]


def test_saturn_contacts_match_imcce() -> None:
    ev = moon_events(Planet.SATURN, Time("2025-01-06").jd, Time("2025-01-25").jd)
    ev += moon_events(Planet.SATURN, Time("2025-09-19").jd, Time("2025-09-22").jd)
    for moon, kind, which, iso in SATURN_IMCCE:
        t = Time(iso, scale="utc").jd
        ends = [getattr(e, which) for e in ev if e.moons == (moon,) and e.kind.value == kind]
        d = min(((x.jd_utc - t) * 86400 for x in ends), key=abs)
        # Titan's shadow crosses the limb obliquely and slowly; the rest agree within seconds
        assert abs(d) < (30 if moon == "Titan" else 15), (moon, kind, which, iso, d)


def _behind_rings(jd: float, name: str) -> bool:
    """Independent of events.py: the moon's sky offset inside the projected ring annulus and
    farther than the ring plane there (rings.py's projection, moon_positions' offsets)."""
    import math

    from derot.core.ephem.bodies import PLANETS, SATURN_RINGS
    from derot.core.ephem.moons import to_planet_frame

    a = PLANETS[Planet.SATURN].equatorial_radius_km
    g, ms = moon_positions(Planet.SATURN, Time(jd, format="jd", scale="utc"))
    m = next(m for m in ms if m.name == name)
    x, y = to_planet_frame(m.offset.east_arcsec, m.offset.north_arcsec, g)
    b = math.radians(g.de_centric_deg)
    r = math.hypot(x, y / math.sin(b))
    ring_depth = y * math.cos(b) / math.sin(b)
    inside = SATURN_RINGS[0].inner_km / a < r < SATURN_RINGS[-1].outer_km / a
    return inside and m.distance_diff_km / a > ring_depth and not m.occulted


def test_saturn_moons_behind_the_rings() -> None:
    a = Time("2026-01-01").jd
    ev = [e for e in moon_events(Planet.SATURN, a, a + 12) if e.kind is EventKind.RING_OCCULTATION]
    assert len(ev) >= 8 and {e.moons[0] for e in ev} == {"Mimas", "Tethys"}
    for e in ev:
        mid = (e.start.jd_utc + e.end.jd_utc) / 2
        assert _behind_rings(mid, e.moons[0]), e.id
        # both edges within 40 s of the independent geometry
        for t, inside in (
            (e.start.jd_utc + 40 / 86400, True),
            (e.start.jd_utc - 40 / 86400, False),
            (e.end.jd_utc - 40 / 86400, True),
            (e.end.jd_utc + 40 / 86400, False),
        ):
            assert _behind_rings(t, e.moons[0]) is inside, (e.id, t)
        assert e.note.startswith(("behind the", "seen through the"))
    # with the rings open (2027-06) no moon can pass behind them
    b = Time("2027-06-01").jd
    assert not [e for e in moon_events(Planet.SATURN, b, b + 20) if e.kind in RING_KINDS]


def test_saturn_shadows_on_the_rings_and_a_year_in_time() -> None:
    a = Time("2025-08-01").jd
    t0 = time.perf_counter()
    ev = moon_events(Planet.SATURN, a, a + 365)
    took = time.perf_counter() - t0
    assert took < 30, took
    sh = [e for e in ev if e.kind is EventKind.RING_SHADOW]
    assert sh and all(e.note.startswith("on the") for e in sh)
    # every ring shadow happens with the Sun more than 1 deg off the ring plane
    for e in sh[:: max(1, len(sh) // 10)]:
        g = planet_geometry(Planet.SATURN, Time((e.start.jd_utc + e.end.jd_utc) / 2, format="jd"))
        assert abs(g.ds_centric_deg) > 1.0 and abs(g.de_centric_deg) > 1.0
    assert {e.moons[0] for e in ev if e.kind is EventKind.SHADOW} >= {"Titan", "Rhea", "Mimas"}


# -- Jupiter mutual events (E5) ------------------------------------------------------------------

# IMCCE (opale.imcce.fr satellite phenomena, UTC; PHEMU convention: occultation = the discs touch,
# eclipse = the penumbra touches): kind, front, back, type, begin, greatest, end. One of each type,
# typed in by hand; the full comparison (59 events over 10 windows) is in the validation note.
MUTUAL_IMCCE = [
    (
        "eclipse",
        "Io",
        "Europa",
        "partial",
        "2026-06-01T13:52:45",
        "2026-06-01T13:57:35",
        "2026-06-01T14:02:20",
    ),
    (
        "occultation",
        "Io",
        "Europa",
        "partial",
        "2026-06-04T13:23:08",
        "2026-06-04T13:40:36",
        "2026-06-04T13:57:13",
    ),
    (
        "eclipse",
        "Io",
        "Europa",
        "penumbral",
        "2026-06-08T16:30:34",
        "2026-06-08T16:34:10",
        "2026-06-08T16:37:43",
    ),
    (
        "eclipse",
        "Europa",
        "Io",
        "annular",
        "2026-10-01T12:11:50",
        "2026-10-01T12:14:46",
        "2026-10-01T12:17:44",
    ),
    (
        "occultation",
        "Callisto",
        "Io",
        "total",
        "2026-10-06T07:39:03",
        "2026-10-06T07:43:19",
        "2026-10-06T07:47:33",
    ),
    (
        "occultation",
        "Europa",
        "Ganymede",
        "annular",
        "2026-10-09T13:46:24",
        "2026-10-09T13:50:38",
        "2026-10-09T13:54:52",
    ),
]


@pytest.mark.parametrize("row", MUTUAL_IMCCE, ids=lambda r: f"{r[0]}-{r[1]}-{r[2]}-{r[3]}")
def test_mutual_events_match_imcce(row: tuple[str, ...]) -> None:
    kind, front, back, typ, begin, greatest, end = row
    t = Time(greatest, scale="utc").jd
    ev = find_events(Planet.JUPITER, t - 0.5, t + 0.5, kinds={EventKind("mutual-" + kind)})
    e = next(e for e in ev if e.moons == (front, back))
    assert e.note == typ
    assert e.peak_jd_utc is not None
    assert abs(e.peak_jd_utc - t) * 86400 < 30
    assert abs(e.start.jd_utc - Time(begin, scale="utc").jd) * 86400 < 60
    assert abs(e.end.jd_utc - Time(end, scale="utc").jd) * 86400 < 60


def test_mutual_events_season_and_speed() -> None:
    a = Time("2026-12-01", scale="utc").jd
    t0 = time.perf_counter()
    ev = mutual_events(Planet.JUPITER, a, a + 90)
    assert time.perf_counter() - t0 < 4.0
    assert len(ev) > 30 and {e.kind for e in ev} == set(MUTUAL_KINDS)
    for e in ev:
        assert e.start.jd_utc <= (e.peak_jd_utc or 0) <= e.end.jd_utc
        assert e.note in ("total", "annular", "partial", "penumbral") and len(e.moons) == 2
    # out of season (Jupiter's moons seen well off their orbital plane) there are none
    b = Time("2030-01-01", scale="utc").jd
    assert mutual_events(Planet.JUPITER, b, b + 30) == []
