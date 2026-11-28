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
from derot.core.measure.model import Measurement, save_sidecar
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


@needs_kernels
def test_run_rolling_outputs_processing_animations_and_reads_once(
    tmp_path: Path, monkeypatch
) -> None:
    from derot.core.derotate import session as S
    from derot.core.derotate.engine import DerotateOptions
    from derot.core.postprocess.recipe import builtin

    _write_night(tmp_path, 6)
    images, _ = S.find_measured([tmp_path])
    reads: list[Path] = []
    real = S.read_image
    monkeypatch.setattr(S, "read_image", lambda p: (reads.append(Path(p)), real(p))[1])
    with pytest.raises(ValueError):  # animations only from processed frames
        S.run_rolling(images, 3, 1, DerotateOptions(), tmp_path / "derotated", animate=("gif",))
    r = S.run_rolling(
        images,
        3,
        1,
        DerotateOptions(align_rgb=False),
        tmp_path / "derotated",
        outputs=("raw",),
        recipe=builtin("gentle"),
        animate=("apng", "gif", "webp"),
        fps=5,
    )
    assert r.folder.name == "rolling-N3" and len(r.derotated) == 4
    assert len(reads) == len(set(reads)) == 6  # every stack read exactly once
    for res, batch in zip(r.derotated, rolling_batches(images, 3), strict=True):
        assert res.main is not None and res.main.exists()
        epoch = Time(res.main_result.measurement.time)
        assert abs((epoch - batch[1].meas.time).sec) < 1e-3  # the middle frame's time
    assert len(r.processed) == 4 and all(p.name.endswith("_proc.tif") for p in r.processed)
    assert [a.suffix for a in r.animations] == [".apng", ".gif", ".webp"]
    for a in r.animations:
        ok, anim = cv2.imreadanimation(str(a))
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
        app,
        [
            "derotate",
            str(tmp_path),
            "--all",
            "--rolling",
            "3",
            "--outputs",
            "raw",
            "--animate",
            "gif",
        ],
    )
    assert r.exit_code == 0, r.output
    folder = tmp_path / "derotated" / "rolling-N3"
    assert len(list(folder.glob("*_derot.tif"))) == 3 and (folder / "rolling-N3.gif").exists()
