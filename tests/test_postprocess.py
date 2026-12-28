"""Post-processing, frame selection and sharpness: synthetic checks with known answers."""

from __future__ import annotations

import math
import tomllib
from pathlib import Path

import cv2
import numpy as np
import pytest
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.measure.model import Measurement
from derot.core.postprocess import ops
from derot.core.postprocess.palette import builtin_palettes, match_palette
from derot.core.postprocess.recipe import BUILTINS, Recipe, apply, builtin, resolve

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
needs_kernels = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")


def planet_image(n: int = 200, r: float = 60.0, seed: int = 0) -> np.ndarray:
    """Banded colour disc on black, 0..1 float32."""
    rng = np.random.default_rng(seed)
    ys, xs = np.mgrid[0:n, 0:n].astype(np.float32)
    d = np.hypot(xs - n / 2, ys - n / 2) / r
    disc = (d < 1).astype(np.float32) * np.sqrt(np.clip(1 - d**2, 0, 1)) ** 0.4
    bands = 0.85 + 0.15 * np.sin((ys - n / 2) / r * 9.0)
    spots = sum(
        np.exp(-((xs - x) ** 2 + (ys - y) ** 2) / 8.0) * 0.2
        for x, y in rng.uniform(n / 2 - r / 2, n / 2 + r / 2, (6, 2))
    )
    lum = disc * (bands - spots)
    img = np.stack([lum * 0.9, lum * 0.8, lum * 0.6], axis=-1)
    return np.clip(img * 0.8, 0, 1).astype(np.float32)


# --- operations -------------------------------------------------------------------------------


def test_atrous_reconstructs_exactly() -> None:
    a = planet_image()[..., 1]
    layers, res = ops.atrous(a, 6)
    assert np.allclose(sum(layers) + res, a, atol=1e-5)
    assert np.allclose(ops.wavelet_sharpen(a, [1.0] * 6), a, atol=1e-5)  # gain 1 = unchanged


def test_deconvolution_restores_a_blurred_image() -> None:
    truth = planet_image()
    blurred = np.stack([cv2.GaussianBlur(truth[..., c], (0, 0), 1.8) for c in range(3)], -1)
    out = ops.richardson_lucy(blurred, 1.8, iterations=25)
    err_b = np.mean((blurred - truth) ** 2)
    err_d = np.mean((out - truth) ** 2)
    assert err_d < 0.6 * err_b


def test_deringing_removes_the_halo_outside_the_limb() -> None:
    img = cv2.GaussianBlur(planet_image(), (0, 0), 1.5)
    mask = ops.planet_mask(img)
    sharp = ops.wavelet_sharpen(img, [1.0, 3.0, 3.0, 2.0, 1.0, 1.0])
    ys, xs = np.mgrid[0:200, 0:200]
    rim = (np.hypot(xs - 100, ys - 100) > 61) & (np.hypot(xs - 100, ys - 100) < 66)
    halo_before = float(np.min(ops.luminance(sharp)[rim]))
    fixed = ops.dering(img, sharp, mask, 1.0, 3.0)
    halo_after = float(np.min(ops.luminance(fixed)[rim]))
    assert halo_before < -0.01  # sharpening dug a dark ring into the sky
    assert halo_after > halo_before + 0.8 * abs(halo_before)


def test_channel_alignment_recovers_a_known_shift() -> None:
    img = planet_image()
    shifted = img.copy()
    mat = np.float32([[1, 0, 1.3], [0, 1, -0.7]])
    shifted[..., 0] = cv2.warpAffine(img[..., 0], mat, (200, 200), flags=cv2.INTER_CUBIC)
    sh = ops.channel_shifts(shifted, ops.planet_mask(shifted))
    assert sh[0] == pytest.approx((1.3, -0.7), abs=0.1)
    fixed = ops.align_channels(shifted, sh)
    assert (
        np.abs(fixed[..., 0] - img[..., 0]).mean()
        < 0.2 * np.abs(shifted[..., 0] - img[..., 0]).mean()
    )


def test_levels_and_local_contrast() -> None:
    img = planet_image()
    lv = ops.levels(img, 0.05, 0.6, gamma=1.0)
    assert lv.max() <= 1 and lv[0, 0].max() == 0.0
    mask = ops.globe_mask(img, None)
    lc = ops.local_contrast(img, 1.0, 15.0, mask)
    inside = mask > 0.9
    assert np.std(ops.luminance(lc)[inside]) > 1.1 * np.std(ops.luminance(img)[inside])
    # colour ratios kept (luminance-only boost)
    r0 = img[..., 0][inside] / (img[..., 2][inside] + 1e-6)
    r1 = lc[..., 0][inside] / (lc[..., 2][inside] + 1e-6)
    assert np.median(np.abs(r1 - r0)) < 0.02


def test_palette_matching_reaches_the_reference_colour() -> None:
    pals = builtin_palettes()
    assert {"jupiter", "saturn", "mars", "venus", "uranus", "neptune"} <= set(pals)
    img = planet_image()
    grey = np.repeat(ops.luminance(img)[..., None], 3, axis=2)
    mask = ops.globe_mask(grey, None)
    out = match_palette(grey, mask, pals["uranus"], strength=1.0)
    lab = cv2.cvtColor(out, cv2.COLOR_RGB2Lab)
    sel = mask > 0.9
    target = np.median(np.array(pals["uranus"]["levels"])[:, 1:], axis=0)
    got = np.array([np.median(lab[..., 1][sel]), np.median(lab[..., 2][sel])])
    assert np.abs(got - target).max() < 4.0  # within a few Lab units of Uranus' cyan


def test_recipe_round_trip_and_builtins(tmp_path: Path) -> None:
    r = builtin("jupiter-detail")
    p = r.save(tmp_path / "r.json")
    back = Recipe.load(p)
    assert back.to_dict() == r.to_dict()
    assert set(BUILTINS) == {"auto", "gentle", "saturn-belts", "jupiter-detail", "punchy"}
    with pytest.raises(ValueError):
        builtin("nope")
    man = r.manual()
    assert not any(getattr(man, s).auto for s in ("deconv", "levels", "color"))


def test_auto_recipe_on_any_image_without_measurement() -> None:
    img = cv2.GaussianBlur(planet_image(), (0, 0), 1.5)
    rec, facts = resolve(Recipe(), img, None, Planet.JUPITER)
    assert facts["snr"] > 1 and math.isfinite(rec.deconv.sigma)
    out = apply(rec, img, None, Planet.JUPITER)
    assert out.shape == img.shape and 0.0 <= float(out.min()) and float(out.max()) <= 1.0

    def detail(a):
        return float(np.std(ops.luminance(a) - cv2.GaussianBlur(ops.luminance(a), (0, 0), 2)))

    assert detail(out) > 1.5 * detail(img)


def test_process_cli(tmp_path: Path) -> None:
    import tifffile
    from typer.testing import CliRunner

    from derot.cli.main import app

    tifffile.imwrite(tmp_path / "x-Jupiter.tif", ops.from_float(planet_image()), photometric="rgb")
    r = CliRunner().invoke(app, ["process", str(tmp_path), "--recipe", "gentle", "--png"])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "x-Jupiter_proc.tif").exists() and (tmp_path / "x-Jupiter_proc.png").exists()
    meta = (tmp_path / "x-Jupiter_proc.tif.process.json").read_text()
    assert '"deconv"' in meta and '"facts"' in meta


# --- frame selection & sharpness -----------------------------------------------------------------


def _meas(t: Time) -> Measurement:
    return Measurement(Planet.JUPITER, t, "x", 100, 100, 60, 0.0, False, 0.065, 10.0)


@needs_kernels
def test_sharpness_ranks_blurred_frames_lower() -> None:
    from derot.core.measure.sharpness import sharpness

    img = planet_image(seed=3)
    m = _meas(Time("2026-11-08T20:00:00", scale="utc"))
    sharp = sharpness(ops.from_float(img), m)
    soft = sharpness(ops.from_float(cv2.GaussianBlur(img, (0, 0), 2.0)), m)
    assert sharp > 1.2 * soft > 0


def test_frame_selection_rules_and_storage(tmp_path: Path) -> None:
    from derot.core.derotate.session import (
        FrameSelection,
        MeasuredImage,
        apply_selection,
        choose_frames,
    )

    (tmp_path / "derot.toml").write_text("mirrored = true\n[site]\nlat = 54.5\nlon = 18.5\n")
    t0 = Time("2026-11-08T20:00:00", scale="utc")
    imgs = []
    for k, s in enumerate((1.0, 0.9, 0.3, 0.8)):
        m = _meas(t0 + k * 120 / 86400)
        m.fit["sharpness_raw"] = s
        m.needs_review = k == 3
        imgs.append(MeasuredImage(tmp_path / f"2026-11-08-200{2 * k}_0-Jupiter.tif", m))
    sel = FrameSelection()
    apply_selection(imgs, sel)
    assert [mi.selected for mi in imgs] == [True, True, False, False]  # soft, flagged
    sel.include = ["2006_0"]
    sel.exclude = ["2002_0"]
    apply_selection(imgs, sel)
    assert [mi.selected for mi in imgs] == [True, False, False, True]
    assert imgs[0].meas.fit["weight"] == pytest.approx(imgs[0].meas.quality or 0.7)
    sel.save(tmp_path)
    raw = tomllib.loads((tmp_path / "derot.toml").read_text())
    assert raw["mirrored"] is True and raw["site"]["lat"] == 54.5  # other settings kept
    assert FrameSelection.load(tmp_path).exclude == ["2002_0"]
    chosen = choose_frames(imgs, t0 + 180 / 86400, count=10)
    assert [mi.tag for mi in chosen] == ["2000_0", "2006_0"]


def test_moon_highlight_lifts_moons_not_the_planet_or_its_halo() -> None:
    n, r = 240, 50.0
    rng = np.random.default_rng(1)
    ys, xs = np.mgrid[0:n, 0:n].astype(np.float32)
    d = np.hypot(xs - 120, ys - 120)
    planet = np.where(d < r, 0.7, 0.0).astype(np.float32)
    planet = cv2.GaussianBlur(planet, (0, 0), 6.0)  # a wide seeing halo around the limb
    moon = 0.02 * np.exp(-((xs - 205) ** 2 + (ys - 120) ** 2) / (2 * 1.5**2))
    lum = planet + moon + 0.01 + rng.normal(0, 0.001, (n, n)).astype(np.float32)
    img = np.repeat(np.clip(lum, 0, 1)[..., None], 3, axis=2).astype(np.float32)
    m = Measurement(
        Planet.JUPITER,
        Time("2026-11-08T20:00:00", scale="utc"),
        "x",
        120,
        120,
        r,
        0.0,
        False,
        0.0,
        0.0,
    )
    guard = 0.10 * r
    s = ops.auto_moon_strength(img, m, guard)
    assert s > 0
    out = ops.highlight_moons(img, m, s, guard)
    assert out[120, 205, 0] > 2.0 * img[120, 205, 0]  # the moon stands out
    disc = d < r
    assert np.abs(out[disc] - img[disc]).max() < 1e-6  # the planet is untouched
    halo = (d > r + guard + 4) & (d < r + 25) & (np.hypot(xs - 205, ys - 120) > 10)
    assert np.abs(out[halo] - img[halo]).mean() < 0.002  # the halo is not brightened


@needs_kernels
def test_local_contrast_leaves_saturns_rings_alone() -> None:
    """Strong local contrast must not draw the globe's outline on the rings where they pass in
    front of it, nor a dark rim at the limb (owner's report, 2026-11-28)."""
    from derot.core.derotate.engine import ring_front_mask
    from derot.core.ephem.geometry import planet_geometry
    from derot.core.measure.synth import SynthOptions, render

    t = Time("2026-11-27T20:03:00", scale="utc")
    g = planet_geometry(Planet.SATURN, t)
    m = Measurement(
        Planet.SATURN, t, "x", 240, 240, 70, 0.0, False, g.apparent_flattening, g.pole_pa_deg
    )
    raw = render(
        m, SynthOptions(width=480, height=480, bands=5, ring_b_deg=g.de_centric_deg, noise=0.002)
    )
    img, _ = ops.to_float(raw)
    out = ops.local_contrast(img, 1.5, 0.15 * m.eq_radius_px, ops.surface_mask(img, m))
    lum0, lum1 = ops.luminance(img), ops.luminance(out)
    front = ring_front_mask(m, img.shape[:2])
    assert front.any()
    assert np.abs(lum1 - lum0)[front].max() < 0.01  # the rings in front of the globe: untouched
    globe = ops.globe_mask(img, m) > 0.99
    core = globe & ~cv2.dilate(front.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
    assert np.std(lum1[core]) > 1.05 * np.std(lum0[core])  # belts still enhanced
    ys, xs = np.mgrid[0:480, 0:480]
    px, py = m.image_to_planet(xs, ys)
    r = np.hypot(px, py / (1 - m.apparent_flattening))
    rim = (r > 0.93) & (r < 1.0) & ~front
    assert np.mean(lum1[rim]) > 0.97 * np.mean(lum0[rim])  # no dark rim along the limb


def test_saving_makes_a_new_version_instead_of_overwriting(tmp_path: Path) -> None:
    from derot.core.postprocess.run import output_path

    src = tmp_path / "x-Jupiter.tif"
    assert output_path(src, new_version=True).name == "x-Jupiter_proc.tif"
    (tmp_path / "x-Jupiter_proc.tif").write_bytes(b"1")
    assert output_path(src, new_version=True).name == "x-Jupiter_proc_v2.tif"
    (tmp_path / "x-Jupiter_proc_v2.tif").write_bytes(b"2")
    assert output_path(src, new_version=True).name == "x-Jupiter_proc_v3.tif"
    assert output_path(src).name == "x-Jupiter_proc.tif"  # batch runs keep their own rule


def _glowing_planet() -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
    n = 240
    ys, xs = np.mgrid[0:n, 0:n].astype(np.float32)
    d = np.hypot(xs - 120, ys - 120)
    disc = (d < 50).astype(np.float32) * 0.6
    glow = 0.06 * np.exp(-np.clip(d - 50, 0, None) / 12.0) * (d >= 50)
    gradient = 0.03 * (xs / n) + 0.01 * (ys / n)
    moon = 0.25 * np.exp(-((xs - 205) ** 2 + (ys - 60) ** 2) / (2 * 1.5**2))
    lum = cv2.GaussianBlur(disc, (0, 0), 1.5) + glow + gradient + moon
    img = np.repeat(np.clip(lum, 0, 1)[..., None], 3, axis=2).astype(np.float32)
    return img, d, (205, 60)


def test_background_removal_takes_out_gradient_and_glow_but_keeps_planet_and_moon() -> None:
    img, d, (mx, my) = _glowing_planet()
    out = ops.remove_background(img, None, gradient=1.0, glow=1.0, protect_px=4.0)
    lum0, lum1 = ops.luminance(img), ops.luminance(out)
    far = d > 110
    assert np.median(lum1[far]) < 0.003 < np.median(lum0[far])  # gradient gone
    near = (
        (d > 60)
        & (d < 75)
        & (np.hypot(*np.mgrid[0:240, 0:240][::-1] - np.array([[[mx]], [[my]]])) > 8)
    )
    assert np.median(lum1[near]) < 0.35 * np.median(lum0[near])  # glow mostly gone
    core = d < 40
    assert abs(float(np.median(lum1[core]) - np.median(lum0[core]))) < 0.03  # planet kept
    assert lum1[my, mx] > 0.15  # the moon is still there


def test_rgb_auto_balance_neutralises_a_colour_cast() -> None:
    img = planet_image()  # warm planet on black
    cast = img.copy()
    cast[..., 2] = cast[..., 2] * 0.7 + 0.05  # weak, lifted blue: a blue sky, a yellow planet
    black, white = ops.rgb_balance_levels(cast, None)
    assert black[2] == pytest.approx(0.05, abs=0.01) and black[0] < 0.01
    out = ops.apply_rgb_balance(cast, black, white)
    sky = ops.planet_mask(out) < 0.01
    assert np.abs(out[sky].mean(axis=0)).max() < 0.01  # neutral black background
    top = [float(np.percentile(out[..., c][ops.planet_mask(out) > 0.5], 99.5)) for c in range(3)]
    assert max(top) - min(top) < 0.02  # highlights matched


def test_histogram_and_hints() -> None:
    from derot.core.postprocess.controls import CONTROL_HINTS, CONTROLS, STEP_HINTS, TITLES

    h = ops.histogram(planet_image(), bins=64)
    assert set(h) >= {"r", "g", "b", "l", "clipped_white_pct", "clipped_black_pct"}
    assert len(h["r"]) == 64 and sum(h["l"]) == 200 * 200
    assert set(STEP_HINTS) == set(CONTROLS) == set(TITLES)
    labels = {c[2] for ctrls in CONTROLS.values() for c in ctrls}
    assert labels <= set(CONTROL_HINTS) and all(CONTROL_HINTS[k] for k in labels)


def test_new_steps_in_recipes_and_auto() -> None:
    img = cv2.GaussianBlur(planet_image(), (0, 0), 1.5)
    r = Recipe()
    assert not r.background.enabled and not r.rgb_balance.enabled  # opt-in
    r.background.enabled = r.rgb_balance.enabled = True
    rec, _ = resolve(r, img, None, Planet.JUPITER)
    assert rec.background.protect_px >= 3 and rec.color.gains == [1.0, 1.0, 1.0]
    assert len(rec.rgb_balance.white) == 3
    back = Recipe.from_dict(rec.to_dict())
    assert back.rgb_balance.white == rec.rgb_balance.white
    out = apply(rec, img, None, Planet.JUPITER)
    assert out.shape == img.shape


def test_auto_never_clips_the_planets_highlights() -> None:
    """Auto levels are chosen before sharpening, local contrast and colour; the final render is
    checked per channel and the white point raised until no planet highlight is burnt out."""
    from derot.core.postprocess.recipe import builtin, resolve

    img = planet_image()
    img = np.clip(img * 1.3, 0, 1).astype(np.float32)  # bright, contrasty planet
    r, facts = resolve(builtin("auto"), img, None, None)
    out = apply(r.manual(), img)
    mask = ops.planet_mask(img, None) > 0.5
    hi = out.max(axis=2)[mask] if out.ndim == 3 else out[mask]
    assert float((hi >= 0.998).mean()) <= 1e-4
    assert facts["highlights_clipped_pct"] <= 0.01


def test_neutral_recipe_leaves_the_image_unchanged() -> None:
    img = planet_image()
    r = Recipe.neutral()
    assert np.allclose(apply(r, img), np.clip(img, 0, 1), atol=1e-6)
    for f in ("denoise", "deconv", "wavelets", "dering", "local_contrast", "color", "moons"):
        getattr(r, f).enabled = True  # switched on, still at neutral values: no change
    r.levels.enabled = True
    assert np.allclose(apply(r, img), np.clip(img, 0, 1), atol=2e-3)


def test_edge_aware_layers_reconstruct_and_avoid_halos() -> None:
    """Edge-aware layers sum back exactly; boosting them leaves a steep dark band (like the rings'
    shadow) without the bright rims classic layers give."""
    yy, xx = np.mgrid[0:120, 0:120].astype(np.float32)
    disc = (xx - 60) ** 2 + (yy - 60) ** 2 < 50**2
    a = np.where(disc, 0.5 + 0.03 * np.sin(xx / 3.0), 0.0).astype(np.float32)
    a[disc & (np.abs(yy - 45) < 3)] = 0.2
    a = cv2.GaussianBlur(a, (0, 0), 1.2)
    layers, res = ops.atrous_edge(a, 6, 0.05)
    assert np.allclose(sum(layers) + res, a, atol=1e-5)
    mask = disc.astype(np.float32)
    gains = [4, 3, 1, 1, 1, 1]
    classic = ops.wavelet_sharpen(a, gains, [0] * 6, mask)
    edge = ops.wavelet_sharpen(a, gains, [0] * 6, mask, edge_sigma=0.075)
    rim = lambda x: float(x[36:54, 55:65].max())  # noqa: E731
    assert rim(classic) > 0.58 and rim(edge) < rim(classic) - 0.04

    def texture(x: np.ndarray) -> float:
        return float(np.std(x[70:90, 30:90] - cv2.GaussianBlur(x, (0, 0), 3)[70:90, 30:90]))

    assert texture(edge) > 1.5 * texture(a)  # the gentle texture is still sharpened


def test_brightness_only_sharpening_keeps_colour() -> None:
    img = planet_image()
    out = ops.wavelet_sharpen(img, [1, 2, 2, 1, 1, 1], [0] * 6, luminance=True)
    d = out - img
    assert np.allclose(d[..., 0], d[..., 1], atol=1e-5) and np.allclose(
        d[..., 1], d[..., 2], atol=1e-5
    )
    assert float(np.abs(d).max()) > 0.01  # it did sharpen
    assert np.allclose(ops.wavelet_sharpen(img, [1] * 6, [0] * 6, luminance=True), img, atol=1e-6)


def test_sharpening_fades_out_over_its_own_reach_inside_the_limb() -> None:
    """A fixed 0.95-0.99 R fade cut the dark undershoot of strong sharpening off from a hard
    limb: a second edge inside it (Jupiter 2026-03-09). The fade now widens with the reach."""
    from derot.core.postprocess.recipe import sharpen_fade_px

    m = _meas(Time("2026-11-08T20:00:00", scale="utc"))  # R 60 px
    img = planet_image()
    narrow = ops.planet_mask(img, m, inner=True)
    wide = ops.planet_mask(img, m, inner=True, fade_px=12.0)
    row = 100  # through the centre: limb at x = 160
    assert narrow[row, 100 + 56] > 0.99 and narrow[row, 100 + 60] < 0.01  # 0.95-0.99 R
    assert 0.3 < wide[row, 100 + 53] < 0.7 and wide[row, 100 + 47] > 0.99  # 0.79-0.99 R
    assert np.array_equal(ops.planet_mask(img, m, inner=True, fade_px=1.0), narrow)  # floor
    r = Recipe.neutral()
    assert sharpen_fade_px(r) == 0.0
    r.deconv.enabled, r.deconv.sigma, r.deconv.iterations = True, 1.3, 12
    r.wavelets.enabled, r.wavelets.gains = True, [1.0, 2.2, 2.0, 1.5, 1.2, 1.0]
    assert sharpen_fade_px(r) == pytest.approx(6 * 1.3 + 0.6 * (2.4 + 4 + 4 + 3.2))
