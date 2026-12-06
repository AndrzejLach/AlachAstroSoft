"""Session orientation from surface motion: an upside-down planet with no moons."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest
from astropy.time import Time, TimeDelta

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.rotation import JUPITER_II
from derot.core.measure.model import Measurement
from derot.core.measure.motion import orientation_from_motion
from derot.core.measure.synth import SynthOptions, render_textured, spotty_texture

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
pytestmark = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")

T0 = Time("2026-03-08T20:02:30", scale="utc")


def _night(
    rotation: float, mirrored: bool, texture=None, n: int = 5
) -> tuple[list[Measurement], list]:
    tex = texture or spotty_texture()
    ms, lums = [], []
    for k in range(n):
        t = T0 + TimeDelta(k * 420, format="sec")  # 28 min
        g = planet_geometry(Planet.JUPITER, t)
        m = Measurement(Planet.JUPITER, t, "x", 240.0, 240.0, 135.0, rotation, mirrored,
                        g.apparent_flattening, g.pole_pa_deg)  # fmt: skip
        m.quality = 0.8
        opt = SynthOptions(width=480, height=480, blur_sigma_px=1.5, limb_darkening=0.5, seed=k,
                           noise=0.003, background=0.0, sun_shading=True)  # fmt: skip
        lums.append(render_textured(m, tex, JUPITER_II, opt)[..., 0].astype(np.float64))
        ms.append(m)
    return ms, lums


def _wrong_half(ms: list[Measurement]) -> list[Measurement]:
    """What a free fit knows: the axis line, but not which end is north."""
    return [dataclasses.replace(m, rotation_deg=m.rotation_deg + 180.0) for m in ms]


@pytest.mark.parametrize("truth", [176.0, -4.0])
def test_motion_finds_the_half_turn(truth: float) -> None:
    ms, lums = _night(truth, False)
    o = orientation_from_motion(_wrong_half(ms), lums)
    assert o is not None and o["source"] == "surface motion"
    assert abs(((o["rotation_deg"] - truth + 180) % 360) - 180) < 1.0, o
    assert o["mirrored"] is False and o["mirror_assumed"] is True


def test_motion_with_a_known_mirror_state() -> None:
    ms, lums = _night(30.0, True)
    o = orientation_from_motion(_wrong_half(ms), lums, mirrored=True)
    assert o is not None and o["mirrored"] is True and not o["mirror_assumed"]
    assert abs(((o["rotation_deg"] - 30.0 + 180) % 360) - 180) < 1.0


def test_featureless_planet_does_not_decide() -> None:
    def blank(lon, lat):
        return np.ones_like(np.asarray(lon, dtype=float))

    ms, lums = _night(176.0, False, texture=blank)
    assert orientation_from_motion(_wrong_half(ms), lums) is None


def test_too_short_a_session_does_not_decide() -> None:
    ms, lums = _night(176.0, False)
    short = [
        dataclasses.replace(ms[0]),
        dataclasses.replace(ms[0], time=ms[0].time + TimeDelta(5, format="sec")),
    ]
    assert orientation_from_motion(short, lums[:2]) is None


def test_derotation_warns_about_unknown_orientation() -> None:
    from derot.core.derotate.session import orientation_warning

    ms, _ = _night(176.0, False, n=2)
    assert orientation_warning(ms) is None  # never measured by the batch: nothing claimed
    ms[0].fit["orientation_known"] = False
    w = orientation_warning(ms)
    assert w is not None and "1 of 2" in w and "derot.toml" in w
