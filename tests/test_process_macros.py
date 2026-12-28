"""Simple-mode sliders over the Auto recipe (core/postprocess/controls.apply_macros)."""

from __future__ import annotations

import numpy as np
import pytest

from derot.core.postprocess import ops
from derot.core.postprocess.controls import MACRO_DEFAULTS, MACROS, apply_macros
from derot.core.postprocess.recipe import Recipe, builtin, resolve, wavelet_strength


def _base() -> dict:
    return Recipe().to_dict()


def test_defaults_leave_auto_unchanged() -> None:
    base = _base()
    assert apply_macros(base, dict(MACRO_DEFAULTS)) == base
    assert apply_macros(base, {}) == base
    out = apply_macros(base, {})
    out["levels"]["brightness"] = 0.3
    assert base["levels"]["brightness"] == 0.0  # a copy, base untouched


def test_sharpen_scales_detail_and_turns_off_at_zero() -> None:
    base = _base()
    more = apply_macros(base, {"sharpen": 2})
    g0, g1 = base["wavelets"]["gains"], more["wavelets"]["gains"]
    assert all(b >= a for a, b in zip(g0, g1, strict=True)) and g1 != g0
    assert base["deconv"]["iterations"] < more["deconv"]["iterations"] <= 60
    assert more["dering"]["width_px"] > base["dering"]["width_px"]  # the limb stays guarded
    assert more["levels"]["rolloff"] == 1.0  # highlights are eased, not cut
    assert more["wavelets"]["auto"] is False and more["deconv"]["auto"] is False
    off = apply_macros(base, {"sharpen": 0})
    assert off["wavelets"]["enabled"] is False and off["deconv"]["enabled"] is False
    assert off["wavelets"]["gains"] == [1.0] * len(g0)


def test_noise_brightness_contrast_colour() -> None:
    base = _base()
    r = apply_macros(base, {"noise": 2, "brightness": 0.2, "contrast": -0.25, "colour": 0.5})
    assert r["denoise"]["strength"] == 2 * base["denoise"]["strength"]
    assert r["levels"]["brightness"] == 0.2 and r["levels"]["contrast"] == -0.25
    assert r["local_contrast"]["strength"] < base["local_contrast"]["strength"]
    assert r["color"]["saturation"] == 0.5 * base["color"]["saturation"]
    assert apply_macros(base, {"noise": 0})["denoise"]["enabled"] is False


def test_values_stay_inside_the_manual_ranges() -> None:
    r = apply_macros(_base(), {"brightness": 5, "contrast": 5, "colour": 9, "noise": 9})
    assert r["levels"]["brightness"] <= 0.5 and r["levels"]["contrast"] <= 1.5
    assert r["color"]["saturation"] <= 2.5 and r["denoise"]["strength"] <= 4
    assert {k for k, *_ in MACROS} == set(MACRO_DEFAULTS)


def test_recipe_still_loads() -> None:
    r = apply_macros(_base(), {"sharpen": 1.5, "contrast": 0.2})
    Recipe.from_dict(r)  # the service renders it


def test_highlight_protection_keeps_detail_above_white() -> None:
    x = np.linspace(0, 1.6, 200, dtype=np.float32)[None, :].repeat(4, 0)
    y = ops.rolloff(x, 1.0)
    below = x <= ops.ROLLOFF_KNEE
    assert np.allclose(y[below], x[below]) and y.max() < 1.0
    assert (np.diff(y[0]) > 0).all()  # nothing merges into one flat white
    assert ops.rolloff(x, 0.0) is x
    rgb = np.array([[[1.2, 0.9, 0.6]]], np.float32)
    out = ops.rolloff(rgb, 1.0)
    assert np.allclose(out / out.max(), rgb / rgb.max())  # no colour shift


def test_contrast_around_the_planet_keeps_black_colour_and_the_middle() -> None:
    img = np.array([[[0.0, 0.0, 0.0], [0.3, 0.2, 0.1], [0.55, 0.55, 0.55], [0.8, 0.7, 0.6]]])
    out = ops.levels(img.astype(np.float32), 0, 1, contrast=0.5, pivot=0.55, top=4.0)[0]
    assert np.allclose(out[0], 0) and np.allclose(out[2], 0.55, atol=1e-5)
    assert np.allclose(out[1] / out[1].max(), [1, 2 / 3, 1 / 3], atol=1e-5) and out[1].max() < 0.3
    assert out[3].max() > 0.8
    old = ops.levels(img.astype(np.float32), 0, 1, contrast=0.5)[0]  # recipes saved before
    assert np.allclose(old[1], [0.2, 0.05, 0.0], atol=1e-5)


def test_auto_strength_grows_only_on_clean_stacks() -> None:
    assert wavelet_strength(84) == pytest.approx(0.616, abs=0.01)  # as before
    assert wavelet_strength(316) == pytest.approx(1.0, abs=0.01)
    assert wavelet_strength(1200) > 2


def test_punchy_is_stronger_and_resolves_the_same_twice() -> None:
    yy, xx = np.mgrid[:200, :200]
    disc = (np.hypot(xx - 100, yy - 100) < 70).astype(np.float32)
    rng = np.random.default_rng(1)
    img = disc * (0.5 + 0.05 * np.sin(yy / 4.0)) + rng.normal(0, 0.004, disc.shape)
    img = np.clip(np.repeat(img[..., None], 3, 2), 0, 1).astype(np.float32)
    auto, _ = resolve(Recipe(), img)
    punchy, _ = resolve(builtin("punchy"), img)
    assert punchy.wavelets.gains[1] > auto.wavelets.gains[1]
    assert punchy.local_contrast.strength > auto.local_contrast.strength
    again, _ = resolve(punchy, img)
    assert again.wavelets.gains == punchy.wavelets.gains
    assert again.local_contrast.strength == pytest.approx(punchy.local_contrast.strength, abs=2e-3)
