"""Simple-mode sliders over the Auto recipe (core/postprocess/controls.apply_macros)."""

from __future__ import annotations

from derot.core.postprocess.controls import MACRO_DEFAULTS, MACROS, apply_macros
from derot.core.postprocess.recipe import Recipe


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
    assert more["deconv"]["iterations"] == 2 * base["deconv"]["iterations"]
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
