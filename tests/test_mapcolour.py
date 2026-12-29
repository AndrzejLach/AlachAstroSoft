"""Natural colours of the reference maps (docs/design/ephemeris-from-web.md, step 1)."""

from __future__ import annotations

import numpy as np

from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.maps.build import MapOptions, PlanetMap, map_grid
from derot.core.simulate.mapcolour import LUMA, fill_unseen, natural_look, ring_level
from derot.core.simulate.rings import ENCKE_GAP_KM, nominal_rings


def _map(planet: Planet, log: dict[str, object]) -> PlanetMap:
    lon, lat = map_grid(MapOptions(res_deg=1.0, lat_limit=90.0))
    band = 1.0 + 0.3 * np.cos(np.radians(lat * 6))
    band[np.abs(lat) < 4] = 1.9  # a burnt-out equatorial zone
    img = band[:, None, None] * np.array([0.7, 1.0, 0.8]) * np.ones((1, len(lon), 1)) * 30000
    img[:, :, 0] *= (1.0 + 0.3 * np.sin(np.radians(lat * 9)))[:, None]  # a hue per band
    img[(lat > 8) & (lat < 14)] = 0  # behind the rings
    img[lat > 75] = 0  # a cap never seen
    seen = (img.max(axis=2) > 0).astype(np.float32)
    return PlanetMap(img.astype(np.float32), seen, lon, lat, "III", planet, dict(log))


def test_saturn_is_warm_unclipped_and_whole() -> None:
    m = _map(Planet.SATURN, {"refmap_id": "x"})
    out = natural_look(m)
    r, g, b = out.image.mean(axis=(0, 1))
    assert r > g > b
    lum = out.image @ LUMA
    assert lum.max() < 0.99 and out.seen.all()
    # no dark row where the map had no data, and no step into it
    assert lum.min() > 0.2
    assert np.abs(np.diff(lum[(m.lat > 5) & (m.lat < 20)].mean(axis=1))).max() < 0.05
    # the band detail is still there
    south = lum[(m.lat > -70) & (m.lat < -10)].mean(axis=1)
    assert south.max() / south.min() > 1.25


def test_own_maps_and_true_colour_maps_are_not_touched() -> None:
    own = _map(Planet.SATURN, {})
    assert natural_look(own) is own
    jup = _map(Planet.JUPITER, {"refmap_id": "x"})
    assert natural_look(jup) is jup
    lvl = np.array([1.0, 2.0, 3.0])
    assert ring_level(own, lvl) is lvl


def test_partly_seen_rows_take_their_own_mean() -> None:
    img = np.ones((180, 360, 3), np.float32)
    seen = np.ones((180, 360), bool)
    seen[90, :100] = False
    img[90, :100] = 0
    assert np.allclose(fill_unseen(img, seen), 1.0)


def test_rings_are_cream_with_the_encke_gap() -> None:
    m = natural_look(_map(Planet.SATURN, {"refmap_id": "x"}))
    level = np.median(m.image[m.seen], axis=0).astype(np.float64)
    cream = ring_level(m, level)
    assert np.isclose(cream @ LUMA, level @ LUMA)  # the fitted ring brightness is kept
    assert cream[0] / cream[2] < level[0] / level[2]  # paler than the globe
    rt = nominal_rings(-7.0, cream, -8.0)
    a = PLANETS[Planet.SATURN].equatorial_radius_km
    gap = float(np.interp(sum(ENCKE_GAP_KM) / 2 / a, rt.r, rt.alpha))
    assert gap < 0.2 < 0.9 < float(np.interp(2.15, rt.r, rt.alpha))
