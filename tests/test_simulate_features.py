"""Named features on the moment's disc (Ephemeris "Names") and the disc zoom."""

from __future__ import annotations

import numpy as np
import pytest
from astropy.time import Time

from derot.core.ephem.bodies import Planet
from derot.core.simulate.features import catalogue, on_disc
from derot.core.simulate.moment import MomentSpec, moment_measurement

try:
    from derot.core.ephem import kernels

    kernels.load_planetary()
except kernels.KernelMissing:  # CI runs without the JPL kernels
    pytest.skip("kernels missing", allow_module_level=True)


def _geo(planet: Planet, iso: str, system: str | None = None) -> tuple[object, dict[str, object]]:
    from derot.core.derotate.project import frame_geometry
    from derot.core.ephem.geometry import planet_geometry
    from derot.core.ephem.rotation import default_systems

    m = moment_measurement(MomentSpec(planet, Time(iso), 400))
    systems = default_systems(planet)
    sys = next(s for s in systems if s.name == system) if system else systems[0]
    fg = frame_geometry(m, sys)
    g = planet_geometry(planet, m.time)
    from derot.core.maps.build import _sun_body

    geo = {"_fg": fg, "_k": fg.k, "system": sys.name, "cm": g.cm_deg[sys.name],
           "_sun": _sun_body(m, fg.body), "rings": "off"}  # fmt: skip
    return m, geo


def test_every_planet_has_its_poles_and_jupiter_its_belts() -> None:
    for p in Planet:
        names = {f.name for f in catalogue(p)}
        assert {"N", "S"} <= names
    assert {"NEB", "SEB", "EZ"} <= {f.name for f in catalogue(Planet.JUPITER)}
    assert "Olympus Mons" in {f.name for f in catalogue(Planet.MARS)}


def test_a_feature_lands_on_its_longitude_and_latitude() -> None:
    from derot.core.derotate.project import body_lonlat, pixels_to_body

    m, geo = _geo(Planet.MARS, "2027-02-19T22:00:00")
    feats = {f["name"]: f for f in on_disc(m, geo, m.time.utc.jd)}
    om = feats["Olympus Mons"]
    b, ok, _ = pixels_to_body(geo["_fg"], np.array([om["x"]]), np.array([om["y"]]))  # type: ignore[arg-type]
    assert ok[0]
    lon, lat = body_lonlat(b, east_positive=True)
    assert float(lon[0]) == pytest.approx(226.2, abs=0.3)  # 226.2 E (133.8 W)
    assert float(lat[0]) == pytest.approx(18.65, abs=0.3)


def test_grs_is_at_the_same_place_in_system_ii_and_iii() -> None:
    m, g2 = _geo(Planet.JUPITER, "2026-03-09T19:42:00", "II")
    _, g3 = _geo(Planet.JUPITER, "2026-03-09T19:42:00", "III")
    a = next(f for f in on_disc(m, g2, m.time.utc.jd) if f["name"] == "GRS")
    b = next(f for f in on_disc(m, g3, m.time.utc.jd) if f["name"] == "GRS")
    assert a["x"] == pytest.approx(b["x"], abs=0.5) and a["y"] == pytest.approx(b["y"], abs=0.5)
    assert a["y"] > 200  # south of the centre (axis up)


def test_night_side_features_get_no_name() -> None:
    # Mercury as a crescent: Rachmaninoff and Rembrandt face us but are in the dark
    m, geo = _geo(Planet.MERCURY, "2026-05-27T18:39:00")
    names = {f["name"] for f in on_disc(m, geo, m.time.utc.jd)}
    assert "Caloris" in names and not {"Rachmaninoff", "Rembrandt"} & names


def test_zoom_scales_the_planet_in_the_same_picture() -> None:
    a = moment_measurement(MomentSpec(Planet.JUPITER, Time("2026-03-09T19:42:00"), 560))
    b = moment_measurement(MomentSpec(Planet.JUPITER, Time("2026-03-09T19:42:00"), 560, zoom=0.25))
    assert b.eq_radius_px == pytest.approx(a.eq_radius_px * 0.25) and b.image_size == (560, 560)
    with pytest.raises(ValueError):
        moment_measurement(MomentSpec(Planet.JUPITER, Time("2026-03-09T19:42:00"), 560, zoom=50))
