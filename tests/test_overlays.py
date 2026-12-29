"""Lines over the Ephemeris disc: axis, grid degrees, moon orbits (core/simulate/overlays.py)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import MOONS, Planet
from derot.core.ephem.facts import sky_map, stars
from derot.core.ephem.geometry import Site
from derot.core.ephem.sky import altaz
from derot.core.simulate.moment import MomentSpec, moment_measurement
from derot.core.simulate.overlays import overlays

T = Time("2026-12-28T18:00:00", scale="utc")
try:
    kernels.load_planetary()
    HAVE = True
except kernels.KernelMissing:
    HAVE = False
needs_kernels = pytest.mark.skipif(not HAVE, reason="JPL kernels not downloaded")


def _distance(line: list[list[float]], x: float, y: float) -> float:
    p = np.array(line)
    a, b = p[:-1], p[1:]
    d = b - a
    q = np.array([x, y])
    f = np.clip(np.einsum("ij,ij->i", q - a, d) / np.maximum((d * d).sum(1), 1e-12), 0, 1)
    return float(np.min(np.hypot(*(a + f[:, None] * d - q).T)))


@needs_kernels
@pytest.mark.parametrize("planet", [Planet.JUPITER, Planet.SATURN, Planet.URANUS, Planet.NEPTUNE])
def test_moons_sit_on_their_orbits(planet: Planet) -> None:
    from derot.core.ephem.moons import moon_positions

    for later in (0.0, 0.3):  # days: the ellipse is the path, not just the point it starts from
        m = moment_measurement(MomentSpec(planet, T, 1000, "sky"))
        paths = {o["name"]: o["front"] + o["back"] for o in overlays(m)["orbits"]}
        assert set(paths) == {x.name for x in MOONS[planet]}
        g, pos = moon_positions(planet, T + later)
        px = m.eq_radius_px / g.eq_radius_arcsec
        for p in pos:
            if p.occulted:
                continue
            x, y = m.sky_to_image(p.offset.east_arcsec, p.offset.north_arcsec, px)
            far = math.hypot(x - m.center_x, y - m.center_y)
            off = min(_distance(line, float(x), float(y)) for line in paths[p.name])
            # on the path within 1 % of its distance (the planet moves on in 0.3 d) or 1.5 px
            assert off < max(1.5, 0.01 * far), (p.name, later, off, far)


@needs_kernels
def test_axis_points_up_and_labels_are_on_the_disc() -> None:
    m = moment_measurement(MomentSpec(Planet.SATURN, T, 600, "axis"))
    o = overlays(m)
    n, s = o["axis"]["ends"]
    assert n["text"] == "N" and n["y"] < m.center_y - m.eq_radius_px * 0.9 < s["y"]
    assert abs(n["x"] - m.center_x) < 0.5 and abs(s["x"] - m.center_x) < 0.5
    texts = {x["text"] for x in o["grid_labels"]}
    assert "+30°" in texts and len(texts) >= 5
    for x in o["grid_labels"]:
        assert math.hypot(x["x"] - m.center_x, x["y"] - m.center_y) < m.eq_radius_px
    assert overlays(moment_measurement(MomentSpec(Planet.VENUS, T, 600)))["orbits"] == []


@needs_kernels
def test_sky_map_and_stars() -> None:
    site = Site(50.0, 10.0, 0.0)
    rows = {r["name"]: r for r in sky_map(T, site)}
    assert len(rows) == 9
    alt, az = altaz(Planet.SATURN, float(T.utc.jd), site)
    assert abs(rows["saturn"]["alt"] - alt[0]) < 0.01 and abs(rows["saturn"]["az"] - az[0]) < 0.01


def test_star_catalogue() -> None:
    s = stars()
    d = s["stars"]
    assert len(d) % 4 == 0 and len(d) // 4 > 4500
    i = next(int(k) for k, v in s["names"].items() if v == "Sirius")
    assert abs(d[4 * i] / 10 - 101.3) < 0.1 and abs(d[4 * i + 1] / 10 + 16.7) < 0.1
