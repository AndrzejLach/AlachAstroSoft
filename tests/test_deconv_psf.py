"""Deconvolution methods and PSFs: Gaussian, Moffat, measured on a moon, from a file."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
import tifffile

from derot.core.ephem import kernels
from derot.core.postprocess import psf as P
from derot.core.postprocess.deconv import deconvolve
from derot.core.postprocess.recipe import Recipe, apply, build_psf, resolve

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
needs_kernels = pytest.mark.skipif(not HAVE_KERNELS, reason="JPL kernels missing")


def coma_kernel(r: int = 9) -> np.ndarray:
    """Asymmetric blur like slight miscollimation: a core plus a lobe to one side."""
    ax = np.arange(-r, r + 1, dtype=np.float32)
    yy, xx = np.meshgrid(ax, ax, indexing="ij")
    k = np.exp(-(xx**2 + yy**2) / (2 * 1.4**2)) + 0.45 * np.exp(
        -((xx - 2.6) ** 2 + (yy + 1.2) ** 2) / (2 * 1.8**2)
    )
    return (k / k.sum()).astype(np.float32)


def scene(n: int = 220, seed: int = 0) -> tuple[np.ndarray, np.ndarray, tuple[float, float]]:
    """Banded planet, a point-like moon far out in the sky, and a gentle glow gradient."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)
    truth = np.zeros((n, n), np.float32)
    disc = (xx - 90) ** 2 + (yy - 110) ** 2 < 55**2
    bands = 0.45 + 0.12 * np.sign(np.sin(yy / 6.0)) + 0.05 * np.sin(xx / 3.0)
    truth[disc] = bands[disc]
    moon = (185.3, 40.6)
    truth[int(moon[1]), int(moon[0])] = 0.9  # a point source
    k = _centred(coma_kernel())  # centroid at the centre: truth and result line up
    blurred = cv2.filter2D(truth, -1, k[::-1, ::-1].copy())
    glow = 0.02 * np.exp(-np.hypot(xx - 90, yy - 110) / 60.0)
    obs = blurred + glow + rng.normal(0, 0.0015, truth.shape).astype(np.float32)
    return np.clip(obs, 0, 1).astype(np.float32), truth, moon


def _centred(k: np.ndarray) -> np.ndarray:
    """Kernel shifted so its centroid is the centre pixel (how measured PSFs are centred: a
    shift of the PSF only shifts the result, and this keeps the planet where it was)."""
    from scipy import ndimage

    cy, cx = ndimage.center_of_mass(k)
    c = k.shape[0] // 2
    return np.asarray(ndimage.shift(k, (c - cy, c - cx), order=3), np.float32)


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    b = _centred(b)
    r = min(a.shape[0], b.shape[0]) // 2
    ca, cb = a.shape[0] // 2, b.shape[0] // 2
    a = a[ca - r : ca + r + 1, ca - r : ca + r + 1].ravel()
    b = b[cb - r : cb + r + 1, cb - r : cb + r + 1].ravel()
    return float(np.corrcoef(a, b)[0, 1])


def test_moon_psf_recovers_an_asymmetric_blur_and_beats_a_gaussian() -> None:
    obs, truth, _ = scene()
    k, info = P.moon_psf(obs, None, radius=9)
    assert k is not None and info.source == "moon" and info.moons
    assert _corr(k, coma_kernel()) > 0.97  # the lobe is measured, not symmetrised away
    assert info.ellipticity > 0.1
    gauss = P.gaussian(info.fwhm_px / 2.3548)
    disc = truth > 0.1
    err = {}
    for name, kern in (("moon", k), ("gauss", gauss), ("none", None)):
        out = obs if kern is None else deconvolve(obs, kern, "rl", 15)
        err[name] = float(np.sqrt(((out - truth)[disc] ** 2).mean()))
    # a symmetric Gaussian cannot undo the lobe (here it does not even beat no deconvolution);
    # the measured PSF does
    assert err["moon"] < err["gauss"] and err["moon"] < 0.92 * err["none"], err


def test_kernel_ignores_the_glow_gradient_and_rejects_spots_near_the_planet() -> None:
    obs, _, moon = scene()
    k, facts = P.kernel_from_spot(obs, *moon, radius=9)
    assert k is not None and abs(float(k.sum()) - 1) < 1e-4
    edge = np.concatenate([k[0], k[-1], k[:, 0], k[:, -1]])
    assert float(edge.max()) < 0.01 * float(k.max())  # no tilted background left
    assert facts["snr"] > 20
    avoid = np.zeros(obs.shape, bool)
    avoid[30:50, 170:200] = True
    k2, f2 = P.kernel_from_spot(obs, *moon, radius=9, avoid=avoid)
    assert k2 is None and "planet" in f2["reason"]


@pytest.mark.parametrize("method", ["rl", "rltv", "wiener"])
def test_methods_sharpen_and_keep_flux(method: str) -> None:
    obs, truth, _ = scene()
    k = _centred(coma_kernel())
    out = deconvolve(obs, k, method, iterations=15, tv=0.002, nsr=0.005)
    disc = truth > 0.1
    assert float(np.sqrt(((out - truth)[disc] ** 2).mean())) < float(
        np.sqrt(((obs - truth)[disc] ** 2).mean())
    )
    assert abs(float(out[disc].mean()) - float(obs[disc].mean())) < 0.02


def test_asymmetric_kernels_are_convolved_not_correlated() -> None:
    """Deconvolving with the right kernel moves light back; with the mirrored one it would not."""
    obs, _, moon = scene()
    k = _centred(coma_kernel())
    right = deconvolve(obs, k, "rl", 30)
    wrong = deconvolve(obs, k[::-1, ::-1].copy(), "rl", 30)
    x, y = int(moon[0]), int(moon[1])
    assert right[y, x] > 2 * wrong[y, x]


def test_per_channel_kernels_and_moffat(monkeypatch) -> None:
    monkeypatch.setattr(P, "MIN_CHANNEL_SNR", 20.0)  # the synthetic moon has S/N ~30 per channel
    obs, _, _ = scene()
    rgb = np.stack([obs, obs * 0.9, obs * 0.8], -1).astype(np.float32)
    k, info = P.moon_psf(rgb, None, radius=9)
    assert k is not None and k.ndim == 3 and info.per_channel
    assert np.allclose(k.sum(axis=(0, 1)), 1, atol=1e-4)
    out = deconvolve(rgb, k, "rltv", 5)
    assert out.shape == rgb.shape
    mf = P.moffat(4.0, 2.5)
    fwhm, ell, _ = P.moments(mf)
    assert abs(mf.sum() - 1) < 1e-5 and ell < 0.01 and fwhm > 3.5  # wings widen the moments


def test_file_psf_and_fallback_to_gaussian(tmp_path: Path) -> None:
    k = coma_kernel(12)
    star = np.zeros((61, 61), np.float32)
    star[30 - 12 : 31 + 12, 30 - 12 : 31 + 12] = k / k.max() * 0.8
    f = tmp_path / "star.tif"
    tifffile.imwrite(f, (star * 65535).astype(np.uint16))
    kf, info = P.file_psf(f)
    assert kf is not None and info.source == "file" and _corr(kf, k) > 0.97
    flat = np.full((80, 80), 0.3, np.float32)  # no moon anywhere
    r = Recipe()
    r.deconv.psf = "moon"
    kk, info = build_psf(r.deconv, flat, None)
    assert info.source == "gaussian" and "Gaussian used" in info.note and kk.ndim == 2


def test_recipe_auto_uses_the_moon_and_reports_it() -> None:
    obs, _, _ = scene()
    img = np.stack([obs] * 3, -1).astype(np.float32)
    r, facts = resolve(Recipe(), img, None, None)
    assert facts["psf"]["source"] == "moon" and r.deconv.iterations <= 10
    out = apply(r.manual(), img)
    assert out.shape == img.shape and np.isfinite(out).all()
    for method in ("rltv", "wiener"):
        rr = r.manual()
        rr.deconv.method = method
        assert np.isfinite(apply(rr, img)).all()


# --- the PSF of a derotated image from its source stacks -----------------------------------------


def _meas(rot: float, mirrored: bool, r: float = 50.0):
    from astropy.time import Time

    from derot.core.ephem.bodies import Planet
    from derot.core.measure.model import Measurement

    return Measurement(
        Planet.SATURN, Time("2026-11-08T20:45:00", scale="utc"), "x", 110, 110, r, rot,
        mirrored, 0.1, 0.0,
    )  # fmt: skip


def test_reorient_kernel_follows_rotation_mirror_and_scale() -> None:
    from scipy import ndimage

    k = _centred(coma_kernel(9))
    lobe = np.zeros_like(k)
    lobe[9, 15] = 1.0  # a marker 6 px to the right of the centre
    for src, out in [
        (_meas(0, True), _meas(0, False)),  # unmirrored output
        (_meas(10, True), _meas(-3, False)),  # rotated + unmirrored (as Saturn 2026-11-08)
        (_meas(0, False, 50), _meas(0, False, 75)),  # resampled 1.5x
    ]:
        mat = P._offset_map(out) @ np.linalg.inv(P._offset_map(src))
        moved = P.reorient_kernel(lobe, src, out)
        c = moved.shape[0] // 2
        cy, cx = ndimage.center_of_mass(moved)
        expect = mat @ np.array([6.0, 0.0])
        assert abs(cx - c - expect[0]) < 0.3 and abs(cy - c - expect[1]) < 0.3
        assert abs(float(P.reorient_kernel(k, src, out).sum()) - 1) < 1e-4


@needs_kernels  # Saturn's ring mask
def test_stacked_moon_psf_coadds_faint_moons_from_the_source_stacks(
    tmp_path: Path, monkeypatch
) -> None:
    """Six source stacks, each with a moon too faint on its own (S/N < 15), mirrored relative to
    the derotated output: the co-added PSF is usable, mirrored back, and better than any one."""
    import json

    from derot.core.measure.model import save_sidecar

    session = tmp_path / "night"
    out_dir = session / "derotated"
    out_dir.mkdir(parents=True)
    k = _centred(coma_kernel())
    rng = np.random.default_rng(3)
    src_m = _meas(0, True)
    frames = []
    for i in range(6):
        img = np.zeros((220, 220), np.float32)
        img[40, 185] = 0.2  # a faint point moon (S/N ~8 per stack)
        img = cv2.filter2D(img, -1, k[::-1, ::-1].copy())
        img += 0.05 + rng.normal(0, 0.0012, img.shape)  # sky level: the noise is not clipped
        f = session / f"stack{i}.tif"
        tifffile.imwrite(f, (np.clip(img, 0, 1) * 65535).astype(np.uint16))
        save_sidecar(src_m, f)
        frames.append({"image": f.name, "mean_weight": 0.7})
    out = out_dir / "x_derot.tif"
    tifffile.imwrite(out, np.zeros((220, 220), np.uint16))
    out.with_name(out.name + ".derot-log.json").write_text(json.dumps({"frames": frames}))
    cand = [{"name": "Dione", "x": 185.0, "y": 40.0, "disc_px": 0.5, "why": None}]
    monkeypatch.setattr(P, "moon_candidates", lambda img, m: [dict(c) for c in cand])
    single, _ = P.moon_psf(
        np.asarray(tifffile.imread(session / "stack0.tif"), np.float32) / 65535, src_m, 9
    )
    assert single is None  # one stack alone: too faint
    out_m = _meas(0, False)
    kern, info = P.stacked_moon_psf(out, out_m, 9)
    assert kern is not None and info.stacks == 6 and info.moons == ["Dione"]
    assert info.snr > 15 and "6 of 6 stacks" in info.note
    assert _corr(kern, k[:, ::-1].copy()) > 0.9  # mirrored back into the output orientation
    assert _corr(kern, k[:, ::-1].copy()) > _corr(kern, k)
    # build_psf picks the stacked PSF for a derotated image
    r = Recipe()
    _, ii = build_psf(r.deconv, np.zeros((220, 220), np.float32), out_m, out)
    assert ii.stacks == 6
