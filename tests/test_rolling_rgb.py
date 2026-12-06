"""Rolling-batch derotation (animations) and RGB alignment of source stacks."""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
import pytest
import tifffile
from astropy.time import Time

from derot.core.analysis.rgb import dispersion_check, running_median_shifts
from derot.core.derotate.session import MeasuredImage, batch_epoch, rolling_batches
from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.measure.model import Measurement, load_sidecar, save_sidecar, sidecar_path
from derot.core.postprocess import ops

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
needs_kernels = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")


def _mi(k: int, selected: bool = True) -> MeasuredImage:
    t = Time("2026-11-08T20:00:00", scale="utc") + k * 120 / 86400
    m = Measurement(Planet.JUPITER, t, "x", 100, 100, 50, 0.0, False, 0.065, 0.0)
    mi = MeasuredImage(Path(f"2026-11-08-20{2 * k:02d}_0-Jupiter.tif"), m)
    mi.selected = selected
    return mi


# --- rolling batches ------------------------------------------------------------------------------


def test_rolling_batches_in_order_with_step_and_skipped_frames() -> None:
    imgs = [_mi(k) for k in range(8)]
    tags = [[mi.tag for mi in b] for b in rolling_batches(imgs, 5)]
    assert tags == [
        ["2000_0", "2002_0", "2004_0", "2006_0", "2008_0"],
        ["2002_0", "2004_0", "2006_0", "2008_0", "2010_0"],
        ["2004_0", "2006_0", "2008_0", "2010_0", "2012_0"],
        ["2006_0", "2008_0", "2010_0", "2012_0", "2014_0"],
    ]
    assert [b[0].tag for b in rolling_batches(imgs, 5, step=2)] == ["2000_0", "2004_0"]
    imgs[2].selected = False  # a left-out frame is skipped, the sequence stays continuous
    first = [mi.tag for mi in rolling_batches(imgs, 5)[0]]
    assert first == ["2000_0", "2002_0", "2006_0", "2008_0", "2010_0"]
    assert len(rolling_batches(imgs, 5)) == 3
    assert [len(b) for b in rolling_batches(imgs[:3], 5)] == [2]  # fewer than N: one batch
    with pytest.raises(ValueError):
        rolling_batches(imgs, 1)


def test_batch_reference_is_the_middle_frame() -> None:
    odd = [_mi(k) for k in range(5)]
    assert batch_epoch(odd).isot == odd[2].meas.time.isot
    even = [_mi(k) for k in range(4)]
    mid = even[1].meas.time + (even[2].meas.time - even[1].meas.time) * 0.5
    assert abs((batch_epoch(even) - mid).sec) < 1e-6


def _write_night(folder: Path, n: int, red_shift: float = 0.0) -> None:
    from derot.core.ephem.rotation import JUPITER_II
    from tests.test_derotate import synth_frames

    for k, fr in enumerate(synth_frames(Planet.JUPITER, JUPITER_II, n=n, step_s=120.0)):
        data = fr.data
        if red_shift and data.ndim == 3:
            data = data.copy()
            mat = np.float32([[1, 0, red_shift], [0, 1, 0]])
            data[..., 0] = cv2.warpAffine(
                data[..., 0], mat, data.shape[1::-1], flags=cv2.INTER_CUBIC
            )
        p = folder / f"2026-11-08-20{30 + 2 * k}_0-Jupiter.tif"
        tifffile.imwrite(p, data, photometric="rgb")
        save_sidecar(fr.meas, p)


def _with_conv_twins(folder: Path) -> None:
    """A _conv twin (same size) next to every stack, sharing its measurement."""
    for p in sorted(folder.glob("*-Jupiter.tif")):
        twin = p.with_name(p.stem + "_conv.tif")
        tifffile.imwrite(twin, tifffile.imread(p), photometric="rgb")
        save_sidecar(load_sidecar(sidecar_path(p)), twin)


@needs_kernels
def test_run_rolling_writes_raw_and_conv_folders_without_processing_and_reads_once(
    tmp_path: Path, monkeypatch
) -> None:
    from derot.core.derotate import session as S
    from derot.core.derotate.engine import DerotateOptions

    _write_night(tmp_path, 6)
    _with_conv_twins(tmp_path)
    images, _ = S.find_measured([tmp_path])
    assert all(mi.raw is not None and mi.conv is not None for mi in images)
    reads: list[Path] = []
    real = S.read_image
    monkeypatch.setattr(S, "read_image", lambda p: (reads.append(Path(p)), real(p))[1])
    r = S.run_rolling(images, 3, 1, DerotateOptions(align_rgb=False), tmp_path / "derotated")
    assert r.folder.name == "rolling-N3" and len(r.derotated) == 4
    assert r.dirs == [r.folder / "raw", r.folder / "conv"]
    assert len(reads) == len(set(reads)) == 12  # every raw and conv stack read exactly once
    for res, batch in zip(r.derotated, rolling_batches(images, 3), strict=True):
        assert res.main is not None and res.main.parent.name == "raw"
        assert res.preview is not None and res.preview.parent.name == "conv"
        epoch = Time(res.main_result.measurement.time)
        assert abs((epoch - batch[1].meas.time).sec) < 1e-3  # the middle frame's time
    assert len(list(r.raw_dir.glob("*.tif"))) == 4 and len(list(r.conv_dir.glob("*.tif"))) == 4
    assert not list(r.folder.rglob("*.png")) and not list(r.folder.rglob("*_proc*"))


# --- animation of processed images ----------------------------------------------------------------


def test_animation_sequence_and_processed_frames(tmp_path: Path) -> None:
    from derot.core.postprocess.animate import animation_name, processed_frames, sequence

    assert sequence(4, False) == [0, 1, 2, 3]
    assert sequence(4, True) == [0, 1, 2, 3, 2, 1]  # back again, turning frames once
    assert sequence(2, True) == [0, 1]
    img = np.zeros((20, 20, 3), np.uint16)
    for name in ["a_derot.tif", "a_derot_proc.tif", "a_derot_proc.png", "a_derot_proc_v2.tif",
                 "b_derot_proc.png", "c_derot_proc.tif"]:  # fmt: skip
        tifffile.imwrite(tmp_path / name, img) if name.endswith(".tif") else cv2.imwrite(
            str(tmp_path / name), img[..., 0].astype(np.uint8)
        )
    assert [f.name for f in processed_frames(tmp_path)] == [
        "a_derot_proc_v2.tif",  # newest version wins
        "b_derot_proc.png",
        "c_derot_proc.tif",
    ]
    assert animation_name(tmp_path / "rolling-N5" / "raw") == "rolling-N5-raw"
    assert animation_name(tmp_path / "derotated") == "derotated"


def test_process_folder_skips_png_twins_of_tiffs(tmp_path: Path) -> None:
    from derot.core.postprocess.recipe import builtin
    from derot.core.postprocess.run import process_files

    img = np.zeros((30, 30, 3), np.uint16)
    img[10:20, 10:20] = 30000
    tifffile.imwrite(tmp_path / "a_derot_preview.tif", img, photometric="rgb")
    cv2.imwrite(str(tmp_path / "a_derot_preview.png"), (img >> 8).astype(np.uint8))
    cv2.imwrite(str(tmp_path / "b.png"), (img >> 8).astype(np.uint8))
    done = process_files([tmp_path], builtin("gentle"))
    assert sorted(p.name for p in done) == ["a_derot_preview_proc.tif", "b_proc.tif"]


def test_make_animation_fps_reverse_and_formats(tmp_path: Path) -> None:
    from derot.core.postprocess.animate import animate_folder, make_animation

    for k in range(4):
        img = np.zeros((32, 40, 3), np.uint16)
        img[..., 1] = (k + 1) * 12000
        tifffile.imwrite(tmp_path / f"2026-11-08-20{k:02d}_derot_proc.tif", img, photometric="rgb")
    frames, anims = animate_folder(tmp_path, ("apng", "gif", "webp"), fps=5, reverse=True)
    assert len(frames) == 4
    assert [a.name for a in anims] == [
        f"{tmp_path.name}-5fps-reverse.{x}" for x in ("apng", "gif", "webp")
    ]
    assert all(a.parent == tmp_path / "animation" for a in anims)
    ok, anim = cv2.imreadanimation(str(anims[0]))
    assert ok and len(anim.frames) == 6 and anim.durations[0] == 200
    greens = [int(f[..., 1].mean()) for f in anim.frames]
    assert greens == sorted(greens[:4]) + greens[2:0:-1]  # forth, then back
    with pytest.raises(ValueError):
        make_animation(frames[:1], tmp_path, "x")
    with pytest.raises(ValueError):
        make_animation(frames, tmp_path, "x", ("avi",))
    with pytest.raises(ValueError):
        make_animation(frames, tmp_path, "x", fps=0)
    plain = make_animation(frames, tmp_path / "o", "x", ("gif",), fps=12.5)[0]
    assert plain.name == "x-12_5fps.gif"
    ok, anim = cv2.imreadanimation(str(plain))
    assert ok and len(anim.frames) == 4


# --- RGB alignment -------------------------------------------------------------------------------


def test_rgb_shifts_recover_a_known_shift_and_survive_soft_noisy_frames() -> None:
    from tests.test_postprocess import planet_image

    img = planet_image(n=240, r=70)
    shifted = img.copy()
    shifted[..., 2] = cv2.warpAffine(
        img[..., 2], np.float32([[1, 0, -1.2], [0, 1, 0.8]]), (240, 240), flags=cv2.INTER_CUBIC
    )
    sh = ops.rgb_shifts(shifted)
    assert sh["b"] == pytest.approx((-1.2, 0.8), abs=0.15) and sh["agree"]
    assert math.hypot(*sh["r"]) < 0.15
    soft = cv2.GaussianBlur(shifted, (0, 0), 3.0)
    soft = soft + np.random.default_rng(0).normal(0, 0.02, soft.shape).astype(np.float32)
    sh2 = ops.rgb_shifts(np.clip(soft, 0, 1))
    assert sh2["b"] == pytest.approx((-1.2, 0.8), abs=1.0)  # one soft frame: ~0.5 px
    # (no stray many-pixel peak; the running median over neighbours removes the rest)


def test_rgb_shifts_on_a_ringed_planet_with_a_large_dispersion() -> None:
    """Saturn 2026-12-03: phase correlation saw < 0.2 px of a 2.8 px red-blue offset. A soft
    ringed planet whose globe and rings differ in colour, R and B shifted by +-1.4 px."""
    n = 300
    y, x = np.mgrid[0:n, 0:n].astype(np.float32)

    def scene(ox: float, oy: float, globe: float, ring: float) -> np.ndarray:
        gx, gy = x - 150 - ox, y - 150 - oy
        g = 1 / (1 + np.exp((np.hypot(gx, gy / 0.9) - 55) / 2.0))
        rr = np.hypot(gx, gy / 0.08)
        r = ((rr > 70) & (rr < 125)).astype(np.float32) * (np.abs(gy) < 9)
        return globe * g + ring * cv2.GaussianBlur(r, (0, 0), 2.0)

    img = np.dstack(
        [scene(-1.4, 0.3, 0.9, 0.45), scene(0, 0, 0.8, 0.5), scene(1.4, -0.3, 0.55, 0.5)]
    )
    noise = np.random.default_rng(1).normal(0, 0.01, img.shape)
    img = np.clip(img + noise, 0, 1).astype(np.float32)
    sh = ops.rgb_shifts(img)
    assert sh["method"] == "lsq+lsq"
    assert sh["r"] == pytest.approx((-1.4, 0.3), abs=0.1)
    assert sh["b"] == pytest.approx((1.4, -0.3), abs=0.1)


def test_running_median_rejects_a_single_bad_frame() -> None:
    good = [[0.0, 0.1], [0.5, -0.8]]
    shifts = [good] * 4 + [[[0.0, 0.0], [12.0, 9.0]]] + [good] * 4
    out = running_median_shifts([60.0 * i for i in range(9)], shifts, k=7)
    assert out[4] == [[0.0, 0.1], [0.5, -0.8]]
    assert running_median_shifts([0.0, 1.0], [None, good])[0] is None


def test_align_stack_keeps_dtype_and_moves_channels_back() -> None:
    from tests.test_postprocess import planet_image

    base = (planet_image() * 60000).astype(np.uint16)
    moved = base.copy()
    moved[..., 0] = cv2.warpAffine(
        base[..., 0], np.float32([[1, 0, 2], [0, 1, 0]]), (200, 200), flags=cv2.INTER_CUBIC
    )
    fixed = ops.align_stack(moved, [[2.0, 0.0], [0.0, 0.0]])
    assert fixed.dtype == np.uint16
    err = np.abs(fixed[20:180, 20:180, 0].astype(float) - base[20:180, 20:180, 0]).mean()
    before = np.abs(moved[20:180, 20:180, 0].astype(float) - base[20:180, 20:180, 0]).mean()
    assert err < 0.2 * before


def test_dispersion_must_point_to_the_zenith() -> None:
    from derot.core.analysis.context import parallactic_angle
    from derot.core.ephem.geometry import Site
    from derot.core.ephem.kernels import timescale

    # unmirrored, north up: with parallactic angle 0 the zenith is straight up (dy < 0)
    m = Measurement(
        Planet.JUPITER,
        Time("2026-11-08T20:00:00", scale="utc"),
        "x",
        100,
        100,
        50,
        0.0,
        False,
        0.065,
        0.0,
    )
    up = dispersion_check([[0.0, 0.6], [0.0, -0.6]], m, 0.0)  # blue above red
    assert up["along_vertical"] is True and up["spread_px"] == pytest.approx(1.2)
    side = dispersion_check([[-0.6, 0.0], [0.6, 0.0]], m, 0.0)
    assert side["along_vertical"] is False
    assert dispersion_check([[0, 0], [0.1, 0]], m, 0.0)["along_vertical"] is None  # too small
    t = Time("2026-11-08T20:00:00", scale="utc")
    site = Site(54.56, 18.54)
    last = (float(timescale().from_astropy(t).gast) * 15 + site.lon_deg) % 360
    assert parallactic_angle(last, 10.0, t, site) == pytest.approx(0.0, abs=1e-6)  # meridian
    assert parallactic_angle(last + 20, 10.0, t, site) < 0  # east of the meridian


@needs_kernels
def test_derotation_aligns_rgb_of_every_stack(tmp_path: Path) -> None:
    from derot.core.derotate.engine import DerotateOptions
    from derot.core.derotate.session import find_measured, parse_reference, run_derotation

    _write_night(tmp_path, 4, red_shift=2.0)  # every stack: red 2 px to the right
    images, _ = find_measured([tmp_path])
    ep = parse_reference("mid", images)
    on = run_derotation(images, ep, DerotateOptions(), tmp_path / "on", outputs=("raw",))
    off = run_derotation(
        images, ep, DerotateOptions(align_rgb=False), tmp_path / "off", outputs=("raw",)
    )
    assert on.main_result.log["rgb_aligned"] and on.main_result.log["rgb_shifts"]

    def red_offset(path: Path) -> float:
        img, _ = ops.to_float(tifffile.imread(path))
        return math.hypot(*ops.rgb_shifts(img)["r"])

    assert red_offset(off.main) > 1.5  # the shift survives derotation without alignment
    assert red_offset(on.main) < 0.3


@needs_kernels
def test_align_rgb_cli_and_rolling_cli(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app

    _write_night(tmp_path, 5, red_shift=1.5)
    r = CliRunner().invoke(app, ["align-rgb", str(tmp_path), "--out", str(tmp_path / "rgb")])
    assert r.exit_code == 0, r.output
    assert len(list((tmp_path / "rgb").glob("*_rgb.tif"))) == 5
    r = CliRunner().invoke(
        app, ["derotate", str(tmp_path), "--all", "--rolling", "3", "--outputs", "raw"]
    )
    assert r.exit_code == 0, r.output
    raw = tmp_path / "derotated" / "rolling-N3" / "raw"
    assert len(list(raw.glob("*_derot.tif"))) == 3
    r = CliRunner().invoke(app, ["animate", str(raw)])
    assert r.exit_code != 0  # not processed yet
    r = CliRunner().invoke(app, ["process", str(raw), "--recipe", "gentle"])
    assert r.exit_code == 0, r.output
    r = CliRunner().invoke(app, ["animate", str(raw), "--fps", "4", "--reverse"])
    assert r.exit_code == 0, r.output
    assert (raw / "animation" / "rolling-N3-raw-4fps-reverse.gif").exists()


def test_animation_formats_keep_quality(tmp_path: Path) -> None:
    """WebP and APNG are lossless; GIF uses a palette fitted to the frames (OpenCV's own GIF
    palette gave ~17 levels of error on Saturn, its default WebP ~4)."""
    from derot.core.postprocess.animate import make_animation

    yy, xx = np.mgrid[0:120, 0:160].astype(np.float32)
    frames = []
    for k in range(4):
        disc = ((xx - 80 - k) ** 2 + (yy - 60) ** 2) < 45**2
        img = np.zeros((120, 160, 3), np.float32)
        shade = 0.35 + 0.4 * np.sin((yy + 3 * k) / 9.0) ** 2  # smooth belts
        img[disc] = np.stack([shade * 0.8, shade * 0.9, shade], -1)[disc]
        f = tmp_path / f"f{k}_proc.tif"
        tifffile.imwrite(f, (img * 65535).astype(np.uint16), photometric="rgb")
        frames.append(f)
    out = make_animation(frames, tmp_path / "a", "q", ("gif", "webp", "apng"), fps=10)
    ref = [(tifffile.imread(f) >> 8).astype(np.float32)[..., ::-1] for f in frames]
    planet = ref[0].max(axis=2) > 20
    for p in out:
        ok, anim = cv2.imreadanimation(str(p))
        assert ok and len(anim.frames) == 4
        err = max(
            float(np.abs(a.astype(np.float32)[..., :3] - r)[planet].mean())
            for a, r in zip(anim.frames, ref, strict=True)
        )
        assert err < (3.0 if p.suffix == ".gif" else 0.01), (p.name, err)


def test_dering_removes_rims_at_steep_edges_on_the_disc() -> None:
    """A dark band on the disc (like the rings' shadow) sharpened hard gets bright rims; with
    edge_threshold the deringing clamps them to the original's local range."""
    from derot.core.postprocess.ops import dering, wavelet_sharpen

    img = np.zeros((120, 120), np.float32)
    yy, xx = np.mgrid[0:120, 0:120]
    disc = ((xx - 60) ** 2 + (yy - 60) ** 2) < 50**2
    img[disc] = 0.5
    img[disc & (abs(yy - 45) < 3)] = 0.2  # the shadow band
    img = cv2.GaussianBlur(img, (0, 0), 1.2)
    mask = disc.astype(np.float32)
    sharp = wavelet_sharpen(img, [4, 3, 1, 1, 1, 1], [0] * 6, mask)
    rim = lambda a: float(a[38:52, 55:65].max())  # noqa: E731 - brightest value near the band
    assert rim(sharp) > 0.56  # sharpening overshoots
    old = dering(img, sharp, mask, 1.0, 3.0, edge_threshold=0.0)
    new = dering(img, sharp, mask, 1.0, 3.0, edge_threshold=0.12)
    assert rim(old) > 0.56 and rim(new) < 0.51  # only the steep-edge version removes it
    assert float(new[38:52, 55:65].min()) > 0.18  # and the band is not crushed to black
