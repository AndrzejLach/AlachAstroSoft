"""The Finish tab's operations (core/postprocess/finish.py): synthetic checks with known answers."""

from __future__ import annotations

import math
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
import tifffile
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.measure.model import Measurement, load_sidecar, save_sidecar, sidecar_path
from derot.core.postprocess import finish as F
from derot.core.postprocess import ops
from derot.core.postprocess.recipe import Recipe, apply, resolve
from derot.core.postprocess.run import process_file, with_finish

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
needs_kernels = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")

N, R = 240, 60.0


def meas(cx: float = 131.3, cy: float = 104.6, rot: float = 25.0) -> Measurement:
    return Measurement(
        target=Planet.JUPITER,
        time=Time("2026-01-18T20:47:00"),
        time_source="test",
        center_x=cx,
        center_y=cy,
        eq_radius_px=R,
        rotation_deg=rot,
        mirrored=False,
        apparent_flattening=0.065,
        pole_pa_deg=10.0,
        image_size=(N, N),
    )


def picture(m: Measurement, seed: int = 1) -> np.ndarray:
    """A soft banded disc with spots, a mark toward celestial north and a noisy dark sky."""
    ys, xs = np.mgrid[0:N, 0:N].astype(float)
    px, py = m.image_to_planet(xs, ys)
    r = np.sqrt(px**2 + (py / (1 - m.apparent_flattening)) ** 2)
    disc = np.clip((1 - r) * R / 3 + 0.5, 0, 1) * np.sqrt(
        np.clip(1.05 - np.minimum(r, 1) ** 2, 0, 1)
    )
    lum = disc * (0.6 + 0.12 * np.sin(py * 14) + 0.05 * np.sin(px * 40))
    nx, ny = m.sky_to_image(0.0, 0.6, R)
    lum = lum + 0.25 * np.exp(-((xs - nx) ** 2 + (ys - ny) ** 2) / 18)
    lum = lum + np.random.default_rng(seed).normal(0.01, 0.001, lum.shape)
    return np.clip(np.stack([lum, lum * 0.85, lum * 0.65], -1), 0, 1).astype(np.float32)


def profile(img: np.ndarray, m: Measurement, radii: np.ndarray) -> np.ndarray:
    t = np.linspace(0, 2 * math.pi, 180, endpoint=False)
    lum = ops.luminance(img)
    out = []
    for r in radii:
        x, y = m.planet_to_image(r * np.cos(t), r * np.sin(t) * (1 - m.apparent_flattening))
        out.append(ndimage_mean(lum, x, y))
    return np.array(out)


def ndimage_mean(a: np.ndarray, x: np.ndarray, y: np.ndarray) -> float:
    v = cv2.remap(a, x.astype(np.float32)[None], y.astype(np.float32)[None], cv2.INTER_LINEAR)
    return float(v.mean())


# --- nothing set, nothing changed ---------------------------------------------------------------


def test_zero_settings_return_the_same_array() -> None:
    m = meas()
    img = picture(m)
    r = Recipe.neutral()
    for k in F.FINISH_STEPS:
        getattr(r, k).enabled = True
    assert F.apply_finish(r, img, m) is img
    out, om, g = F.apply_frame(r.frame, img, m)
    assert out is img and om is m and (g.width, g.height) == (N, N)


@needs_kernels
def test_old_recipes_render_as_before_and_auto_ignores_the_finish() -> None:
    m = meas()
    img = picture(m)
    d = Recipe().to_dict()
    old = {k: v for k, v in d.items() if k not in F.FINISH_STEPS}  # saved before the finish
    assert np.array_equal(apply(Recipe.from_dict(old), img, m), apply(Recipe(), img, m))
    r = Recipe()
    r.finish_tone.enabled, r.finish_tone.whites = True, 1.0
    a, _ = resolve(Recipe(), img, m)
    b, _ = resolve(r, img, m)
    assert a.levels == b.levels and b.finish_tone.whites == 1.0


# --- tone ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("h", [-1, 0, 1])
@pytest.mark.parametrize("s", [-1, 1])
@pytest.mark.parametrize("w", [-1, 1])
@pytest.mark.parametrize("b", [-1, 1])
def test_tone_is_monotone_and_keeps_black(h: int, s: int, w: int, b: int) -> None:
    y = F.tone_function(F.FinishTone(True, False, h, s, w, b))
    assert y[0] == 0 and y[-1] <= 1 and (np.diff(y) >= 0).all()


def test_tone_sliders_move_their_own_tones() -> None:
    x = np.linspace(0, 1, 4097)

    def at(v: float, **kw: float) -> float:
        return float(np.interp(v, x, F.tone_function(F.FinishTone(True, **kw))) - v)

    assert at(0.75, highlights=-1) < -0.06 and abs(at(0.25, highlights=-1)) < 0.02
    assert at(0.25, shadows=1) > 0.06 and abs(at(0.75, shadows=1)) < 0.02
    for kw in ({"shadows": 1.0}, {"shadows": -1.0}, {"highlights": 1.0}, {"highlights": -1.0}):
        slope = np.diff(F.tone_function(F.FinishTone(True, **kw))) * 4096
        assert slope[400:3300].min() > 0.45  # no flat grey between two sliders' ranges
    assert at(0.93, whites=1) > 0.03 and at(0.07, blacks=-1) < -0.03


def test_curve_follows_its_points_and_survives_wild_ones() -> None:
    t = F.FinishTone(True, curve_y=[0.0, 0.18, 0.5, 0.84, 1.0])
    x = np.linspace(0, 1, 4097)
    y = F.tone_function(t)
    assert np.interp([0.25, 0.5, 0.75], x, y) == pytest.approx([0.18, 0.5, 0.84], abs=1e-3)
    wild = F.FinishTone(True, curve_x=[0.3, 0.3, 0.2, 1, 1], curve_y=[0.9, 0.1, 0.8, 0.2, 0.4])
    y = F.tone_function(wild)
    assert np.isfinite(y).all() and y[0] == 0 and (np.diff(y) >= 0).all()


def test_tone_keeps_greys_grey_and_colour_ratios() -> None:
    ramp = np.linspace(0, 1, 256, dtype=np.float32)
    grey = np.repeat(ramp[None, :, None], 3, axis=2)
    t = F.FinishTone(True, highlights=0.6, shadows=0.8, whites=0.5)
    out = F.tone(grey, t)
    assert np.ptp(out, axis=2).max() < 1e-5 and (out[0, 0] == 0).all()
    col = grey * np.array([1.0, 0.7, 0.4], np.float32) * 0.6
    out = F.tone(col, t)
    mid = slice(40, 200)
    assert np.allclose(out[0, mid, 1] / out[0, mid, 0], 0.7, atol=1e-3)


# --- texture and clarity ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kw", [{"texture": 1.0}, {"clarity": 1.0}, {"texture": -1.0}, {"clarity": -1.0}]
)
def test_detail_changes_the_disc_but_not_the_limb(kw: dict[str, float]) -> None:
    m = meas()
    img = picture(m)
    out = F.details(img, F.FinishDetail(True, **kw), m)
    ys, xs = np.mgrid[0:N, 0:N].astype(float)
    px, py = m.image_to_planet(xs, ys)
    r = np.hypot(px, py)
    a, b = ops.luminance(img), ops.luminance(out)
    s = 1.5 if "texture" in kw else 6.0

    def spread(v: np.ndarray) -> float:
        return float((v - cv2.GaussianBlur(v, (0, 0), 2 * s))[r < 0.6].std())

    gain = spread(b) / spread(a)
    assert gain > 1.1 if sum(kw.values()) > 0 else gain < 0.95
    radii = np.linspace(0.97, 1.15, 19)  # no rim: the limb falls off as before
    before, after = profile(img, m, radii), profile(out, m, radii)
    assert np.abs(after - before).max() < 0.03 * before[0], (after - before).round(4)
    assert np.array_equal(out[r > 1.1], img[r > 1.1])


# --- colour -------------------------------------------------------------------------------------


def test_colour_weights_add_up_and_change_smoothly() -> None:
    h = np.arange(0, 360, 0.25)
    w = np.array(F.colour_weights(h))
    assert np.allclose(w.sum(axis=0), 1) and w.min() >= 0
    assert np.abs(np.diff(w, axis=1)).max() < 0.03


def test_one_colour_leaves_the_others_alone() -> None:
    red = np.full((8, 8, 3), (0.8, 0.35, 0.25), np.float32)
    blue = np.full((8, 8, 3), (0.3, 0.45, 0.8), np.float32)
    c = F.FinishColour(
        True, hue=[0, 0, 0, 30], saturation=[0, 0, 0, 0.8], brightness=[0, 0, 0, 0.6]
    )
    assert np.abs(F.colour(red, c) - red).max() < 2e-3
    assert np.abs(F.colour(blue, c) - blue).max() > 0.05
    grey = np.full((8, 8, 3), 0.5, np.float32)
    wild = F.FinishColour(True, False, 1.0, [40] * 4, [1] * 4, [1] * 4)
    assert np.abs(F.colour(grey, wild) - grey).max() < 0.01


def test_vibrance_favours_pale_colours_and_spares_the_sky() -> None:
    def chroma(rgb: tuple[float, float, float], v: float) -> float:
        a = F.colour(np.full((4, 4, 3), rgb, np.float32), F.FinishColour(True, False, v))
        lab = cv2.cvtColor(a, cv2.COLOR_RGB2Lab)[0, 0]
        return float(np.hypot(lab[1], lab[2]))

    pale, strong = (0.62, 0.58, 0.5), (0.8, 0.4, 0.1)
    assert chroma(pale, 1) / chroma(pale, 0) > 1.5
    assert chroma(strong, 1) / chroma(strong, 0) < 1.15
    dark = (0.004, 0.002, 0.003)
    assert chroma(dark, 1) == pytest.approx(chroma(dark, 0), rel=0.02)


# --- frame --------------------------------------------------------------------------------------


def centroid(a: np.ndarray, level: float = 0.08) -> tuple[float, float]:
    w = np.clip(ops.luminance(a) - level, 0, None)
    ys, xs = np.mgrid[0 : a.shape[0], 0 : a.shape[1]]
    return float((w * xs).sum() / w.sum()), float((w * ys).sum() / w.sum())


def plain_disc(m: Measurement) -> np.ndarray:
    ys, xs = np.mgrid[0:N, 0:N].astype(float)
    px, py = m.image_to_planet(xs, ys)
    r = np.sqrt(px**2 + (py / (1 - m.apparent_flattening)) ** 2)
    d = np.clip((1 - r) * R / 3 + 0.5, 0, 1).astype(np.float32) * 0.8
    return np.stack([d] * 3, -1)


@pytest.mark.parametrize("scale", [0.5, 1.0, 1.7])
@pytest.mark.parametrize("flip", ["none", "horizontal", "vertical"])
def test_frame_centres_the_planet_and_moves_its_measurement(scale: float, flip: str) -> None:
    m = meas()
    f = F.Frame(True, crop="4:3", orient="north", rotate_deg=12.0, flip=flip, scale=scale)
    out, om, g = F.apply_frame(f, plain_disc(m), m)
    assert om is not None and out.shape[:2] == (g.height, g.width)
    assert g.width / g.height == pytest.approx(4 / 3, abs=0.02) and g.width % 2 == 0
    cx, cy = centroid(out)
    assert (cx, cy) == pytest.approx(((g.width - 1) / 2, (g.height - 1) / 2), abs=0.1)
    assert (om.center_x, om.center_y) == pytest.approx((cx, cy), abs=0.1)
    # the new measurement describes the picture: north mark and pole where it says
    p2, om2, _ = F.apply_frame(f, picture(m), m)
    x, y = om2.sky_to_image(0.0, 0.6, om2.eq_radius_px)  # type: ignore[union-attr]
    k = round(4 * scale) + 2
    lum = ops.luminance(p2)
    box = lum[round(y) - k : round(y) + k + 1, round(x) - k : round(x) + k + 1]
    assert box.max() > 1.15 * np.median(lum[lum > 0.2])
    # north is up, then 12 degrees clockwise
    assert (om.rotation_deg + 180) % 360 - 180 == pytest.approx(-12.0, abs=1e-6)
    assert om.mirrored == (flip != "none") and om.eq_radius_px == pytest.approx(R * scale)


def test_the_measurement_maps_the_same_points() -> None:
    m = meas(rot=-140.0)
    m.mirrored = True
    for flip in ("none", "horizontal", "vertical"):
        f = F.Frame(True, crop="1:1", orient="axis", rotate_deg=33.0, flip=flip, scale=1.3)
        g = F.frame_geometry(f, plain_disc(m), m)
        om = F.framed_measurement(m, g)
        for p in ((0.4, 0.7), (-0.8, 0.1), (0.0, -0.9)):
            src = np.array([*m.planet_to_image(*p), 1.0])
            assert g.matrix @ src == pytest.approx(om.planet_to_image(*p), abs=1e-6)


def test_whole_picture_turns_and_the_space_and_offset_count() -> None:
    m = meas()
    img = plain_disc(m)[:200]
    out, _, g = F.apply_frame(F.Frame(True, rotate_deg=90), img, m)
    assert (g.width, g.height) == (200, 240)
    assert np.allclose(out, np.rot90(img, -1), atol=2e-3)
    tight = F.frame_geometry(F.Frame(True, crop="1:1", space=0.0), img, m)
    wide = F.frame_geometry(F.Frame(True, crop="1:1", space=0.5), img, m)
    assert tight.width == pytest.approx(2 * R, abs=3) and wide.width == pytest.approx(4 * R, abs=4)
    _, om, g = F.apply_frame(F.Frame(True, crop="1:1", offset_x=0.2, offset_y=0.1), img, m)
    assert om is not None
    assert om.center_x == pytest.approx((g.width - 1) / 2 + 0.2 * g.width)
    assert om.center_y == pytest.approx((g.height - 1) / 2 - 0.1 * g.height)
    corners = np.array(tight.outline())
    assert corners.mean(axis=0) == pytest.approx([m.center_x, m.center_y], abs=1e-6)
    with pytest.raises(ValueError):
        F.frame_geometry(F.Frame(True, crop="wide"), img, m)


def test_frame_without_a_measurement_and_size_limit() -> None:
    img = plain_disc(meas())
    out, om, _ = F.apply_frame(F.Frame(True, crop="16:9", orient="north"), img, None)
    assert om is None
    cx, cy = centroid(out)
    assert (cx, cy) == pytest.approx(((out.shape[1] - 1) / 2, (out.shape[0] - 1) / 2), abs=1.0)
    # the crop is found on the source, whatever the processing did to the planet's edge
    f = F.Frame(True, crop="1:1")
    glow = np.clip(img * 0.5 + cv2.GaussianBlur(img, (0, 0), 9), 0, 1)
    assert F.apply_frame(f, glow, None, img)[2].width == F.frame_geometry(f, img).width
    big = F.frame_geometry(F.Frame(True, scale=4), np.zeros((5000, 6000), np.float32))
    assert max(big.width, big.height) <= F.MAX_SIDE


def test_output_sharpening_stays_on_the_planet() -> None:
    m = meas()
    img = picture(m)
    out = F.output_sharpen(img, 1.5, m)
    ys, xs = np.mgrid[0:N, 0:N].astype(float)
    r = np.hypot(*m.image_to_planet(xs, ys))
    assert np.array_equal(out[r > 1.02], img[r > 1.02]) and not np.array_equal(out, img)


# --- files and presets --------------------------------------------------------------------------


def test_a_framed_file_gets_its_measurement_and_a_plain_one_loses_it(tmp_path: Path) -> None:
    m = meas()
    src = tmp_path / "2026-01-18-2047_0-Jupiter.tif"
    tifffile.imwrite(src, (picture(m) * 65535).astype(np.uint16), photometric="rgb")
    save_sidecar(m, src)
    r = Recipe.neutral()
    r.frame.enabled, r.frame.crop, r.frame.orient = True, "1:1", "north"
    target, _, facts = process_file(src, r)
    om = load_sidecar(sidecar_path(target))
    assert tifffile.imread(target).shape[:2] == om.image_size[::-1]
    assert facts["frame"]["size"] == list(om.image_size) and om.fit["framed_from"] == src.name
    from derot.core.simulate.sources import measurement_for_image

    assert measurement_for_image(target).center_x == om.center_x
    process_file(src, Recipe.neutral())  # the same name, whole again
    assert not sidecar_path(target).exists() and sidecar_path(src).exists()
    assert measurement_for_image(target).center_x == m.center_x


def test_formats_and_no_stale_twin(tmp_path: Path) -> None:
    from derot.core.postprocess.run import parse_formats

    assert parse_formats("TIFF+PNG") == ("tif", "png") and parse_formats("jpeg, tif") == (
        "tif",
        "jpg",
    )
    for bad in ("", "gif", "tif,bmp"):
        with pytest.raises(ValueError):
            parse_formats(bad)
    src = tmp_path / "2026-01-18-2047_0-Jupiter.tif"
    tifffile.imwrite(src, (picture(meas()) * 65535).astype(np.uint16), photometric="rgb")
    t, _, _ = process_file(src, Recipe.neutral())
    r = Recipe.neutral()
    r.finish_tone.enabled, r.finish_tone.shadows = True, 1.0
    old = tifffile.imread(t)
    again, _, _ = process_file(src, r, formats=("png",))  # its TIFF follows
    assert again == t and not np.array_equal(tifffile.imread(t), old)
    png = cv2.imread(str(t.with_suffix(".png")), cv2.IMREAD_UNCHANGED)[..., ::-1]
    assert np.array_equal(png, tifffile.imread(t))


def test_presets_hold_the_finish_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(tmp_path))
    r = Recipe.neutral()
    r.levels.gamma = 1.4
    r.finish_colour.enabled, r.finish_colour.vibrance = True, 0.5
    F.save_preset("Warm", r.to_dict())
    assert F.list_presets() == ["Warm"]
    got = with_finish(Recipe(), "Warm")
    assert got.finish_colour.vibrance == 0.5 and got.levels == Recipe().levels
    for bad in ("", "../x", ".hidden"):
        with pytest.raises(ValueError):
            F.save_preset(bad, r.to_dict())
    F.remove_preset("Warm")
    assert F.list_presets() == []
    with pytest.raises(ValueError):
        F.load_preset("Warm")


def test_the_finish_is_fast_enough_to_drag() -> None:
    m = meas(cx=240, cy=240)
    rng = np.random.default_rng(0)
    img = rng.uniform(0, 1, (480, 480, 3)).astype(np.float32)
    m.eq_radius_px = 135
    r = Recipe.neutral()
    r.finish_tone = F.FinishTone(True, highlights=-0.3, shadows=0.4)
    r.finish_detail = F.FinishDetail(True, texture=0.5, clarity=0.5)
    r.finish_colour = F.FinishColour(True, False, 0.4, [5] * 4, [0.2] * 4, [0.1] * 4)
    best = math.inf
    for _ in range(4):
        t = time.perf_counter()
        F.apply_finish(r, img, m)
        best = min(best, time.perf_counter() - t)
    assert best < 0.25  # ~0.05 s on an M-series Mac; room for a slow CI runner
    print(f"finish 480 px: {1000 * best:.0f} ms")
