"""The globe's shading moved to core/maps/render3d.py: its pictures must not change."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.maps.build import MapOptions, PlanetMap, graphic_to_centric, map_grid
from derot.core.maps.globe import GlobeContext, GlobeView, render_globe
from derot.core.maps.ringmap import RingTexture
from derot.core.measure.synth import spotty_texture

BASELINE = Path(__file__).parent / "data" / "globe_baseline.npz"


def globe_cases() -> dict[str, np.ndarray]:
    """Small globe renders (limb, phase, flat; Jupiter and Saturn with rings, part unseen).
    tests/data/globe_baseline.npz holds them as rendered before the split (2026-12-10)."""
    tex = spotty_texture()
    out = {}
    for planet in (Planet.JUPITER, Planet.SATURN):
        k = PLANETS[planet].polar_radius_km / PLANETS[planet].equatorial_radius_km
        lon, lat = map_grid(MapOptions(res_deg=1.0))
        lon2, lat2 = np.meshgrid(lon, lat)
        img = tex(lon2, graphic_to_centric(lat2, k)).astype(np.float32)
        cov = np.ones_like(img)
        cov[:, (lon > 100) & (lon < 160)] = 0
        img = img * cov
        m = PlanetMap(img, cov, lon, lat, "III" if planet is Planet.SATURN else "II", planet, {})
        ctx = GlobeContext(planet, m.system, de=12.0, cm=40.0, sun_dlon=8.0, sun_lat=15.0, ld_k=0.8)
        rings = None
        if planet is Planet.SATURN:
            r = np.linspace(1.2, 2.3, 60)
            th = np.linspace(-179.0, 179.0, 8)
            filled = (np.outer(0.5 + 0.4 * np.sin(r * 7), np.ones(8))).astype(np.float32)
            alpha = np.clip((r - 1.24) * 3, 0, 1).astype(np.float32) * (r < 2.27)
            rings = RingTexture(filled, alpha, r, th, {})
        for shading in ("limb", "phase", "flat"):
            v = GlobeView(cm=40.0, lat=12.0, axis_deg=23.0, size=64, shading=shading)
            for i, a in enumerate(render_globe(m, v, ctx, rings)):
                out[f"{planet.value}_{shading}_{i}"] = a
    return out


def test_globe_pictures_unchanged_by_the_split() -> None:
    now = globe_cases()
    before = np.load(BASELINE)
    assert sorted(before.files) == sorted(now)
    for key in before.files:
        assert np.abs(now[key] - before[key]).max() < 1e-5, key
