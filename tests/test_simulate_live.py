"""The app's live globe: the matrix puts body points where the picture has them, the spin
predicts a later moment, the Sun lights the right side."""

from __future__ import annotations

import numpy as np
import pytest
from astropy.time import Time, TimeDelta

try:
    from derot.core.ephem import kernels

    kernels.load_planetary()
except kernels.KernelMissing:  # CI runs without the JPL kernels
    pytest.skip("kernels missing", allow_module_level=True)

from dataclasses import replace

from derot.core.derotate.project import body_to_pixels, frame_geometry
from derot.core.ephem.bodies import Planet
from derot.core.ephem.rotation import default_systems
from derot.core.simulate.live import body_to_picture, spin_deg_per_day
from derot.core.simulate.moment import MomentSpec, moment_measurement

T = Time("2026-03-09T19:42:00", scale="utc")


def _pts() -> np.ndarray:
    rng = np.random.default_rng(1)
    v = rng.normal(size=(50, 3))
    return v / np.linalg.norm(v, axis=1, keepdims=True)


@pytest.mark.parametrize(
    ("planet", "system", "orientation"),
    [
        (Planet.JUPITER, "III", "axis"),
        (Planet.JUPITER, "II", "sky"),
        (Planet.SATURN, "III", "sky"),
        (Planet.MARS, "IAU", "axis"),
    ],
)
def test_matrix_puts_body_points_where_the_picture_has_them(
    planet: Planet, system: str, orientation: str
) -> None:
    meas = moment_measurement(MomentSpec(planet, T, 600, orientation))
    sysobj = next(s for s in default_systems(planet) if s.name == system)
    fg = frame_geometry(meas, sysobj)
    b = _pts()
    px, py, mu = body_to_pixels(fg, b)
    m = body_to_picture(meas, system)
    p = b @ m.T
    r = meas.eq_radius_px
    assert np.allclose(meas.center_x + r * p[:, 0], px, atol=1e-6)
    assert np.allclose(meas.center_y - r * p[:, 1], py, atol=1e-6)
    sure = np.abs(mu) > 0.1  # the oblate normal and the position differ in sign only at the limb
    assert np.all((p[sure, 2] > 0) == (mu[sure] > 0))  # toward the viewer = on the near side
    assert abs(abs(np.linalg.det(m)) - 1) < 1e-9


def test_mirrored_pictures_flip_the_determinant() -> None:
    meas = moment_measurement(MomentSpec(Planet.JUPITER, T, 600, "axis"))
    assert np.linalg.det(body_to_picture(meas, "II")) > 0
    assert np.linalg.det(body_to_picture(replace(meas, mirrored=not meas.mirrored), "II")) < 0


@pytest.mark.parametrize("hours", [0.5, 3.0])
def test_spin_predicts_a_later_moment(hours: float) -> None:
    meas = moment_measurement(MomentSpec(Planet.JUPITER, T, 600, "axis"))
    m0 = body_to_picture(meas, "III")
    spin = spin_deg_per_day(meas, "III", m0)
    assert spin == pytest.approx(870.536, abs=2.0) or spin == pytest.approx(-870.536, abs=2.0)
    a = np.radians(spin * hours / 24)
    rz = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
    later = replace(meas, time=meas.time + TimeDelta(hours * 3600, format="sec"))
    # same disc centre and scale: P and De hardly change in a few hours
    assert np.allclose(m0 @ rz, body_to_picture(later, "III"), atol=2e-4)
