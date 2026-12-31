"""Denoising: wavelet / non-local means, photon noise model, colour-noise reduction."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from derot.core.postprocess import ops
from derot.core.postprocess.denoise import (
    chroma_noise_ratio,
    denoise,
    merge,
    noise_sigma,
    split,
    stabilise,
    unstabilise,
)
from derot.core.postprocess.recipe import Recipe, apply, resolve


def planet(
    n: int = 160, seed: int = 0, noise: float = 0.01, hard: bool = False
) -> tuple[np.ndarray, np.ndarray]:
    """Banded colour disc with photon-like noise (sigma grows with brightness); ``hard``:
    square-wave bands (edges) instead of smooth belts."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)
    disc = (xx - n / 2) ** 2 + (yy - n / 2) ** 2 < (0.4 * n) ** 2
    wave = np.sign(np.sin(yy / 5.0)) if hard else np.sin(yy / 6.0)
    y = 0.5 + 0.15 * wave + 0.05 * np.sin(xx / 9.0)
    clean = np.zeros((n, n, 3), np.float32)
    for c, k in enumerate((1.0, 0.9, 0.75)):
        clean[..., c] = np.where(disc, y * k, 0.0)
    noisy = clean + rng.normal(0, 1, clean.shape).astype(np.float32) * noise * np.sqrt(clean + 0.01)
    return np.clip(noisy, 0, 1).astype(np.float32), clean


def test_helpers_round_trip_and_noise_estimate() -> None:
    img, _ = planet()
    assert np.allclose(merge(*split(img)), img, atol=1e-5)
    assert np.allclose(unstabilise(stabilise(img)), img, atol=1e-5)
    rng = np.random.default_rng(1)
    flat = (0.5 + rng.normal(0, 0.02, (128, 128))).astype(np.float32)
    assert noise_sigma(flat) == pytest.approx(0.02, rel=0.1)
    assert 1.2 < chroma_noise_ratio(planet(noise=0.02)[0]) < 2.2  # independent channels


def test_original_method_is_unchanged() -> None:
    img, _ = planet()
    m = ops.planet_mask(img, None)
    old = ops.denoise(img, 1.0, 3, m)
    assert np.array_equal(denoise(img, "wavelet", 1.0, 0.0, "uniform", m), old)


@pytest.mark.parametrize("method", ["wavelet", "nlm"])
def test_methods_reduce_noise_and_colour_noise(method: str) -> None:
    img, clean = planet(noise=0.02)
    from scipy import ndimage

    disc = ndimage.binary_erosion(clean.max(axis=2) > 0.05, iterations=5)  # away from the limb
    err0 = float(np.sqrt(((img - clean)[disc] ** 2).mean()))
    out = denoise(img, method, 1.0, 1.0, "photon")
    err = float(np.sqrt(((out - clean)[disc] ** 2).mean()))
    assert err < 0.75 * err0
    c_in = split(img)[1][disc].std(axis=0).mean()
    c_out = split(out)[1][disc].std(axis=0).mean()
    assert c_out < 0.6 * c_in  # colour speckle smoothed


def test_nlm_keeps_edges_better_than_blurring() -> None:
    img, clean = planet(noise=0.02, hard=True)
    out = denoise(img, "nlm", 1.0, 0.0, "photon")
    y_out, y_clean = split(out)[0], split(clean)[0]
    blur = cv2.GaussianBlur(split(img)[0], (0, 0), 1.2)
    edge = np.abs(np.diff(y_clean, axis=0)) > 0.1  # the band edges
    step = lambda a: float(np.abs(np.diff(a, axis=0))[edge].mean())  # noqa: E731
    assert step(y_out) > 1.15 * step(blur)


def test_recipe_neutral_off_and_auto_sets_colour_noise() -> None:
    img, _ = planet(noise=0.02)
    r = Recipe.neutral()
    r.denoise.enabled = True  # on, but at neutral values: unchanged
    assert np.allclose(apply(r, img), np.clip(img, 0, 1), atol=1e-6)
    res, facts = resolve(Recipe(), img, None, None)
    assert res.denoise.chroma > 0 and facts["chroma_noise_ratio"] > 1
    for method in ("wavelet", "nlm"):
        rr = res.manual()
        rr.denoise.method = method
        assert np.isfinite(apply(rr, img)).all()
    with pytest.raises(ValueError):
        denoise(img, "bm3d", 1.0)


def test_auto_uses_nlm_at_its_own_strength() -> None:
    """Auto = non-local means at 1.0 whatever the S/N; wavelet keeps its S/N-based strength."""
    wavelet = []
    for noise in (0.005, 0.03):
        img, clean = planet(noise=noise, hard=True)
        res, _ = resolve(Recipe(), img)
        assert (res.denoise.method, res.denoise.strength) == ("nlm", 1.0)
        r = Recipe()
        r.denoise.method = "wavelet"
        old, _ = resolve(r, img)
        wavelet.append(old.denoise.strength)

        def err(a: np.ndarray, clean: np.ndarray = clean) -> float:  # brightness: colour is apart
            return float(np.mean((ops.luminance_of(a) - ops.luminance_of(clean)) ** 2))

        new, was = (
            denoise(img, d.method, d.strength, 0.0, d.noise) for d in (res.denoise, old.denoise)
        )
        assert err(new) < 0.8 * err(img) and err(new) < err(was)
    assert 0.3 <= wavelet[0] < wavelet[1] <= 1.5


def test_saved_recipes_keep_their_method() -> None:
    d = Recipe().to_dict()
    d["denoise"]["method"] = "wavelet"
    assert Recipe.from_dict(d).denoise.method == "wavelet"
