"""The planet at a moment, with no image (Ephemeris E2, docs/design/ephemeris-visual.md)."""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import tifffile
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.moons import moon_positions
from derot.core.measure.model import save_sidecar
from derot.core.simulate import SimOptions, simulate_image
from derot.core.simulate.moment import (
    MomentSpec,
    camera_measurement,
    moment_measurement,
    simulate_moment,
)

try:
    kernels.load_planetary()
    kernels.load_satellites(Planet.JUPITER)
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
pytestmark = pytest.mark.skipif(not HAVE_KERNELS, reason="JPL kernels not downloaded")

T = Time("2026-01-18T20:47:00", scale="utc")  # Europa's shadow on Jupiter (IMCCE)
PLAIN = SimOptions(texture="none")


def test_orientations() -> None:
    ax = moment_measurement(MomentSpec(Planet.JUPITER, T, 400, "axis"))
    assert abs(ax.axis_angle_deg) < 1e-9  # the planet's north up
    sky = moment_measurement(MomentSpec(Planet.JUPITER, T, 400, "sky"))
    assert sky.rotation_deg == 0 and not sky.mirrored
    # sky: celestial north up, east left
    x, y = sky.sky_to_image(10.0, 0.0, 1.0)
    assert x < sky.center_x and abs(y - sky.center_y) < 1e-9
    like = replace(ax, rotation_deg=123.0, mirrored=True)
    cam = moment_measurement(MomentSpec(Planet.JUPITER, T, 400, "camera", like))
    assert (cam.rotation_deg, cam.mirrored) == (123.0, True)
    with pytest.raises(ValueError):
        moment_measurement(MomentSpec(Planet.JUPITER, T, 400, "camera"))
    with pytest.raises(ValueError):
        moment_measurement(MomentSpec(Planet.JUPITER, T, 400, "upside"))
    # Saturn leaves room for the rings
    sat = moment_measurement(MomentSpec(Planet.SATURN, T, 400))
    assert sat.eq_radius_px < 0.5 * ax.eq_radius_px


def test_same_pixels_as_an_image(tmp_path: Path) -> None:
    """A moment renders what /api/simulate renders for a measured image at that moment."""
    spec = MomentSpec(Planet.JUPITER, T, 240, "axis")
    meas, _choice, res = simulate_moment(spec, PLAIN)
    img = tmp_path / "blank.tif"
    tifffile.imwrite(img, np.zeros((240, 240, 3), np.uint16))
    save_sidecar(replace(meas, image=img.name), img)
    opts = replace(PLAIN, match_levels=False, blur=0.0, ld_k=0.75, colour="map")
    ref = simulate_image(img, opts)
    assert res.image.shape == ref.image.shape
    assert np.array_equal(res.image, ref.image)


@pytest.mark.parametrize("orientation", ["axis", "sky"])
def test_moons_where_the_ephemeris_puts_them(orientation: str) -> None:
    spec = MomentSpec(Planet.JUPITER, T, 400, orientation)
    meas, _c, res = simulate_moment(spec, PLAIN)
    _g, moons = moon_positions(Planet.JUPITER, T)
    drawn = {m["name"]: m for m in res.outlines["moons"]}
    for mp in moons:
        x, y = meas.planet_to_image(mp.offset.x_radii, mp.offset.y_radii)
        d = drawn[mp.name]
        err = math.hypot(d["x"] - x, d["y"] - y) / meas.eq_radius_px
        assert err < 0.1, (mp.name, err)
    # Europa's shadow is on the disc
    assert any(s["name"] == "Europa" for s in res.outlines["shadows"])


def test_texture_and_camera(tmp_path: Path) -> None:
    meas, choice, res = simulate_moment(MomentSpec(Planet.JUPITER, T, 200), PLAIN)
    assert choice.path is None and res.image.shape[:2] == (200, 200)
    # the newest measured Jupiter in a session gives the camera's orientation
    with pytest.raises(ValueError):
        camera_measurement(Planet.JUPITER, tmp_path)
    for i, rot in enumerate((10.0, 200.0)):
        img = tmp_path / f"j{i}.tif"
        tifffile.imwrite(img, np.zeros((8, 8), np.uint16))
        when = Time(T.jd + i / 144, format="jd", scale="utc")  # 10 min later
        m = replace(meas, time=when, rotation_deg=rot, image=img.name, image_size=(8, 8))
        save_sidecar(m, img)
    assert camera_measurement(Planet.JUPITER, tmp_path).rotation_deg == 200.0
    with pytest.raises(ValueError):
        camera_measurement(Planet.SATURN, tmp_path)
