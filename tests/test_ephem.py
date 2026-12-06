"""Phase 1 acceptance: geometry vs JPL Horizons (tests/data/horizons, fetched by
scripts/fetch_horizons.py), 1990-2040, all planets.

Required: CM within 0.1 deg; P, De, Ds within 0.01 deg; moon offsets within 0.1 arcsec.
Tolerances below are tighter where we actually do better, to catch regressions.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import pytest
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import MOONS, PLANETS, Planet
from derot.core.ephem.geometry import Site, centric_to_graphic, planet_geometry
from derot.core.ephem.moons import gnomonic, moon_positions
from derot.core.ephem.rings import saturn_rings
from derot.core.ephem.rotation import (
    JUPITER_I,
    JUPITER_II,
    JUPITER_III,
    feature_system,
    iau_pole_w,
)

HORIZONS = Path(__file__).parent / "data" / "horizons"
JD = "Date_________JDUT"

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
pytestmark = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing: derot kernels download")


def rows(name: str) -> list[dict[str, str]]:
    with (HORIZONS / f"{name}.csv").open() as fh:
        return list(csv.DictReader(fh))


def dang(a: float, b: float) -> float:
    return (a - b + 180.0) % 360.0 - 180.0


def t_of(row: dict[str, str]) -> Time:
    return Time(float(row[JD]), format="jd", scale="utc")


def _main(lons: dict[str, float]) -> float:  # System III for the giants, IAU otherwise
    return lons["IAU"] if "IAU" in lons else list(lons.values())[-1]


def _main_cm(g) -> float:  # System III for the giants, IAU otherwise (Venus: not the clouds)
    return g.cm_deg["IAU"] if "IAU" in g.cm_deg else list(g.cm_deg.values())[-1]


@pytest.mark.parametrize("planet", list(Planet), ids=lambda p: p.value)
def test_geometry_vs_horizons(planet: Planet) -> None:
    data = rows(planet.value)
    assert len(data) == 41
    for r in data:
        g = planet_geometry(planet, t_of(r))
        when = r[JD]
        assert abs(dang(_main_cm(g), float(r["ObsSub-LON"]))) < 0.01, when
        assert abs(g.de_graphic_deg - float(r["ObsSub-LAT"])) < 0.001, when
        assert abs(dang(_main(g.sub_solar_lon_deg), float(r["SunSub-LON"]))) < 0.01
        assert abs(g.ds_graphic_deg - float(r["SunSub-LAT"])) < 0.001, when
        assert abs(dang(g.pole_pa_deg, float(r["NP.ang"]))) < 0.001, when
        assert abs(g.eq_diameter_arcsec - float(r["Ang-diam"])) < 0.001, when
        assert abs(100 * g.illuminated_fraction - float(r["Illu%"])) < 0.001, when
        # Horizons' S-T-O includes the observer's annual aberration (~0.0057 deg); we report
        # the geometric phase angle consistent with the illuminated fraction above.
        assert abs(g.phase_angle_deg - float(r["S-T-O"])) < 0.01, when
        # Uranus/Neptune: Horizons uses DE441 + newer satellite solutions; distances differ by
        # up to ~800 km (2e-5 AU ~ 0.0006 arcsec on the sky at 19 AU: irrelevant for imaging)
        dist_tol = 2e-5 if planet in (Planet.URANUS, Planet.NEPTUNE) else 1e-8
        assert abs(g.distance_au - float(r["delta"])) < dist_tol, when
        assert abs(g.sun_distance_au - float(r["r"])) < 1e-4, when  # informational only


def test_topocentric_vs_horizons() -> None:
    site = Site(19.8260847, 204.5278 - 360.0, 4210.24)  # Mauna Kea, as used by Horizons (568)
    for r in rows("jupiter_topo568"):
        g = planet_geometry(Planet.JUPITER, t_of(r), site)
        assert abs(dang(_main_cm(g), float(r["ObsSub-LON"]))) < 0.01
        assert abs(g.de_graphic_deg - float(r["ObsSub-LAT"])) < 0.001
        assert abs(dang(g.pole_pa_deg, float(r["NP.ang"]))) < 0.001
        assert abs(g.distance_au - float(r["delta"])) < 1e-8


@pytest.mark.parametrize("planet", list(MOONS), ids=lambda p: p.value)
def test_moon_offsets_vs_horizons(planet: Planet) -> None:
    prow = {r[JD]: r for r in rows(planet.value)}
    per_moon = {
        m.naif_id: {r[JD]: r for r in rows(f"{planet.value}_moon_{m.naif_id}")}
        for m in MOONS[planet]
    }
    epochs = list(next(iter(per_moon.values())))
    assert len(epochs) == 21
    for jd in epochs:
        _, moons = moon_positions(planet, Time(float(jd), format="jd", scale="utc"))
        p = prow[jd]
        ra0, dec0 = math.radians(float(p["R.A.__(a-app)"])), math.radians(float(p["DEC___(a-app)"]))
        for m in moons:
            h = per_moon[m.naif_id][jd]
            xi, eta = gnomonic(
                ra0,
                dec0,
                math.radians(float(h["R.A.__(a-app)"])),
                math.radians(float(h["DEC___(a-app)"])),
            )
            err = math.hypot(m.offset.east_arcsec - xi, m.offset.north_arcsec - eta)
            assert err < 0.1, f"{m.name} {jd}: {err:.3f} arcsec"


def test_planet_frame_axes() -> None:
    """A point on the projected north pole maps to y = +polar radius, x = 0."""
    from derot.core.ephem.moons import to_planet_frame

    g = planet_geometry(Planet.JUPITER, Time("2026-01-10T00:00:00", scale="utc"))
    p = math.radians(g.pole_pa_deg)
    r = g.eq_radius_arcsec
    x, y = to_planet_frame(r * math.sin(p), r * math.cos(p), g)
    assert x == pytest.approx(0.0, abs=1e-12)
    assert y == pytest.approx(1.0)


def test_jupiter_systems_relation() -> None:
    """CM(I) - CM(III) must equal W_I - W_III at the emission epoch (west longitudes)."""
    g = planet_geometry(
        Planet.JUPITER,
        Time("2026-01-10T00:00:00", scale="utc"),
        systems=[JUPITER_I, JUPITER_II, JUPITER_III],
    )
    d = (g.time.tdb.jd - g.light_time_s / 86400.0) - 2451545.0
    w3 = iau_pole_w(Planet.JUPITER, d).w_deg
    assert dang(g.cm_deg["I"] - g.cm_deg["III"], (67.1 + 877.900 * d) - w3) == pytest.approx(
        0.0, abs=1e-6
    )
    assert dang(g.cm_deg["II"] - g.cm_deg["III"], (43.3 + 870.270 * d) - w3) == pytest.approx(
        0.0, abs=1e-6
    )


def test_feature_system_follows_drifting_feature() -> None:
    t = Time("2026-01-10T00:00:00", scale="utc")
    g = planet_geometry(Planet.JUPITER, t, systems=[JUPITER_II])
    d = (g.time.tdb.jd - g.light_time_s / 86400.0) - 2451545.0
    grs = feature_system("GRS", JUPITER_II, feature_lon_deg=70.0, epoch_d=d, drift_deg_per_day=0.05)
    g2 = planet_geometry(Planet.JUPITER, t, systems=[JUPITER_II, grs])
    assert dang(g2.cm_deg["GRS"], g2.cm_deg["II"] - 70.0) == pytest.approx(0.0, abs=1e-6)
    later = planet_geometry(Planet.JUPITER, t + 100, systems=[JUPITER_II, grs])  # 100 days on
    expected = later.cm_deg["II"] - (70.0 + 0.05 * 100)
    assert dang(later.cm_deg["GRS"], expected) == pytest.approx(0.0, abs=1e-3)


def test_saturn_session_vs_winjupos_and_horizons() -> None:
    """Owner session 2026-11-08 20:45:50 UT, site used by WinJUPOS (15 E, 50 N)."""
    t = Time(2461353.36516, format="jd", scale="utc")
    g = planet_geometry(Planet.SATURN, t, Site(50.0, 15.0))
    # WinJUPOS XML: CM1 250.48, CM3 103.78, De -6.39 (planetocentric).
    assert g.de_centric_deg == pytest.approx(-6.39, abs=0.005)
    # WinJUPOS CMs are 0.06 deg below ours; ours match Horizons (103.8407) to < 0.003 deg.
    assert g.cm_deg["III"] == pytest.approx(103.8407, abs=0.003)
    assert dang(g.cm_deg["III"], 103.78) == pytest.approx(0.06, abs=0.01)
    assert dang(g.cm_deg["I"], 250.48) == pytest.approx(0.06, abs=0.01)


def test_saturn_rings() -> None:
    g = planet_geometry(Planet.SATURN, Time(2461353.36516, format="jd", scale="utc"))
    r = saturn_rings(g)
    assert r.b_earth_deg == pytest.approx(g.de_centric_deg)
    a_outer = r.edges[-1]
    assert a_outer.semi_major_radii == pytest.approx(136780 / 60268)
    assert a_outer.semi_minor_arcsec == pytest.approx(
        a_outer.semi_major_arcsec * abs(math.sin(math.radians(r.b_earth_deg)))
    )
    assert r.lit_face_visible  # 2026-11: Earth and Sun both south of the ring plane
    with pytest.raises(ValueError):
        saturn_rings(planet_geometry(Planet.JUPITER, g.time))


def test_session_titan_explains_mirrored_stacks() -> None:
    """Titan is east-north of Saturn at 20:45 UT, i.e. upper-LEFT in a north-up sky view.
    In the owner's stacks it is upper-RIGHT, so the stacks are mirrored E-W."""
    _, moons = moon_positions(Planet.SATURN, Time(2461353.36516, format="jd", scale="utc"))
    titan = next(m for m in moons if m.name == "Titan")
    assert titan.offset.east_arcsec == pytest.approx(32.6, abs=0.2)
    assert titan.offset.north_arcsec == pytest.approx(20.7, abs=0.2)


def test_io_cycle_has_transit_shadow_occultation_eclipse() -> None:
    """Over one Io orbit (1.77 d) Io must transit, cast a shadow on the disc, be occulted
    and be eclipsed; shadows always fall inside the disc."""
    start = Time("2026-01-10T00:00:00", scale="utc")
    seen = {"transit": False, "shadow": False, "occulted": False, "eclipsed": False}
    for k in range(int(1.8 * 24 * 6) + 1):
        g, moons = moon_positions(Planet.JUPITER, start + k * 600 / 86400)
        io = moons[0]
        seen["transit"] |= io.in_transit
        seen["occulted"] |= io.occulted
        seen["eclipsed"] |= io.eclipsed
        if io.shadow is not None:
            seen["shadow"] = True
            s = io.shadow
            assert s.x_radii**2 + (s.y_radii / (1 - g.apparent_flattening)) ** 2 <= 1.0 + 1e-6
    assert all(seen.values()), seen


def test_centric_graphic_conversion() -> None:
    f = PLANETS[Planet.SATURN].flattening
    assert centric_to_graphic(-6.38995, f) == pytest.approx(-7.8367, abs=1e-3)  # Horizons
    assert centric_to_graphic(0.0, f) == 0.0
    assert centric_to_graphic(10.0, 0.0) == 10.0


def test_range_error_outside_kernels() -> None:
    from skyfield.errors import EphemerisRangeError

    with pytest.raises(EphemerisRangeError):
        moon_positions(Planet.SATURN, Time("2045-01-01T00:00:00", scale="utc"))


def test_time_range_includes_end_and_parses_steps() -> None:
    from derot.core.ephem.table import guess_planet, parse_step, time_range

    s, e = Time("2026-11-08T20:00:00", scale="utc"), Time("2026-11-08T21:00:00", scale="utc")
    assert len(list(time_range(s, e, parse_step("30m")))) == 3
    assert len(list(time_range(s, e, parse_step("10m")))) == 7
    assert parse_step("1.5h").sec == 5400
    with pytest.raises(ValueError):
        parse_step("10 minutes")
    assert guess_planet(Path("/x/2026-11-08-2044_8-Saturn_conv.tif")) is Planet.SATURN
    assert guess_planet(Path("/obs/jupiter/2026/cap.ser")) is Planet.JUPITER
    assert guess_planet(Path("/x/frame.png")) is None


def test_venus_cloud_system_turns_in_four_days() -> None:
    """Venus' UV cloud tops: retrograde like the body, one turn in 4.0 days; the default for
    derotation and maps (the 243-day IAU spin barely moves in a night)."""
    from derot.core.derotate.engine import default_derotation_system
    from derot.core.ephem.rotation import VENUS_CLOUDS, default_systems

    assert default_derotation_system(Planet.VENUS) is VENUS_CLOUDS
    assert [s.name for s in default_systems(Planet.VENUS)] == ["IAU", "Clouds"]
    w0, w4 = VENUS_CLOUDS.w(0.0, 1000.0), VENUS_CLOUDS.w(0.0, 1004.0)
    assert math.remainder(w4 - w0, 360) == pytest.approx(0.0, abs=1e-9)
    assert VENUS_CLOUDS.w(0.0, 1.0) - VENUS_CLOUDS.w(0.0, 0.0) == pytest.approx(-90.0)
    assert VENUS_CLOUDS.w(0.0, 0.0) == pytest.approx(160.20)  # IAU W at J2000
