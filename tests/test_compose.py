"""Venus UV + IR colour (V2, core/venus/compose.py): shared moment, nudge, levels, mix
(docs/design/venus-uvir.md)."""

from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np
import pytest
import tifffile
from astropy.time import Time

from derot.core.derotate.session import MeasuredImage
from derot.core.ephem.bodies import Planet
from derot.core.measure.model import Measurement
from derot.core.venus import compose as cp
from derot.core.venus.ghost import DEGHOST_DIR, DEGHOST_LOG

H, CX, CY, R = 200, 100.0, 100.0, 40.0


def meas(t: str = "2026-05-09T19:00:00") -> Measurement:
    return Measurement(Planet.VENUS, Time(t, scale="utc"), "test", CX, CY, R, 0.0, False, 0.0, 0.0)


def disc(dx: float = 0.0, dy: float = 0.0, limb: float = 0.0, blur: float = 1.5) -> np.ndarray:
    """A lit disc (limb brightening ``limb`` > 0 like UV, darkening < 0 like IR) on a sky."""
    yy, xx = np.mgrid[0:H, 0:H].astype(np.float32)
    rr = np.hypot(xx - CX - dx, yy - CY - dy)
    mu = np.sqrt(np.clip(1 - (rr / R) ** 2, 0, 1))
    body = np.clip(R - rr + 0.5, 0, 1) * (1 + limb * (1 - mu))
    img = cv2.GaussianBlur(body.astype(np.float32), (0, 0), blur)
    return (0.02 + 0.8 * img).astype(np.float32)


def test_levels_put_sky_at_0_and_the_disc_at_1() -> None:
    r = cp.disc_radius_map(meas(), (H, H))
    img = disc() * 30000 + 500
    n, (black, _) = cp.normalise(img, r)
    assert abs(float(np.median(n[r > 1.3]))) < 1e-3
    assert abs(float(np.percentile(n[r < 0.95], cp.WHITE_PCT)) - 1.0) < 1e-3
    assert black == pytest.approx(0.02 * 30000 + 500, rel=1e-3)


def test_limb_nudge_found_despite_different_interiors() -> None:
    r = cp.disc_radius_map(meas(), (H, H))
    uv = cp.normalise(disc(limb=0.3), r)[0]
    ir = cp.normalise(disc(0.6, -0.4, limb=-0.4, blur=2.2), r)[0]
    dx, dy = cp.limb_shift(uv, ir, r)
    assert abs(dx + 0.6) < 0.1 and abs(dy - 0.4) < 0.1
    moved = cp.shift(ir, dx, dy)
    assert abs(cp.limb_shift(uv, moved, r)[0]) < 0.15  # phase correlation's own bias


def test_mix_formula_without_luminance() -> None:
    rng = np.random.default_rng(3)
    uv, ir = rng.random((2, 8, 8)).astype(np.float32)
    rgb = cp.mix(uv, ir, 0.5, "none")
    assert np.allclose(rgb[..., 0], ir)
    assert np.allclose(rgb[..., 1], 0.5 * ir + 0.5 * uv)
    assert np.allclose(rgb[..., 2], uv)
    assert np.allclose(cp.mix(uv, ir, 0.8, "none")[..., 1], 0.8 * ir + 0.2 * uv)


def test_brightness_is_uv_and_the_hue_is_the_mix() -> None:
    rng = np.random.default_rng(4)
    uv, ir = (0.2 + 0.8 * rng.random((2, 8, 8))).astype(np.float32)
    rgb = cp.mix(uv, ir, 0.5, "uv")
    y = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    assert np.allclose(y, uv, atol=1e-5)
    plain = cp.mix(uv, ir, 0.5, "none")
    # same colour (ratios), other brightness
    assert np.allclose(rgb[..., 0] / rgb[..., 2], plain[..., 0] / plain[..., 2], rtol=1e-4)


def test_glow_beyond_the_limb_turns_grey() -> None:
    r = cp.disc_radius_map(meas(), (H, H))
    uv = cp.normalise(disc(limb=0.3), r)[0]
    ir = cp.normalise(disc(limb=-0.4, blur=4.0), r)[0]  # IR: the wider halo
    out = (r > cp.HALO_GREY_R) & (r < 1.3)
    coloured = cp.mix(uv, ir, 0.5, "none")
    assert (coloured[out][:, 0] - coloured[out][:, 2]).mean() > 0.01  # orange glow
    for lum in ("none", "uv"):
        rgb = cp.mix(uv, ir, 0.5, lum, r)
        assert np.allclose(rgb[out][:, 0], rgb[out][:, 2], atol=1e-6)
        inside = r < 0.9
        assert np.allclose(rgb[inside], cp.mix(uv, ir, 0.5, lum)[inside])


def _pair(tmp: Path, dx: float) -> tuple[Path, Path]:
    uvp, irp = tmp / "uv.tif", tmp / "ir.tif"
    tifffile.imwrite(uvp, (disc(limb=0.3) * 40000).astype(np.uint16))
    tifffile.imwrite(irp, (disc(dx, 0.0, limb=-0.4, blur=2.0) * 40000).astype(np.uint16))
    return uvp, irp


def test_compose_pair_nudges_and_skips_far_apart_discs(tmp_path: Path) -> None:
    uvp, irp = _pair(tmp_path, 0.5)
    rgb16, log = cp.compose_pair(uvp, irp, meas(), cp.ComposeOptions())
    assert rgb16.dtype == np.uint16 and rgb16.shape == (H, H, 3)
    assert abs(log["nudge_px"][0] + 0.5) < 0.1 and "note" not in log
    assert -1 <= log["uv_ir_correlation"] <= 1
    uvp, irp = _pair(tmp_path, 3.0)  # too far for a nudge: measurements trusted, with a note
    rgb16, log = cp.compose_pair(uvp, irp, meas(), cp.ComposeOptions())
    assert log["nudge_px"] == [0.0, 0.0] and log["limb_offset_px"][0] < -2.0
    assert "not nudged" in log["note"]


def phased(dx: float = 0.0, terminator: float = 0.0, soft: float = 1.5) -> np.ndarray:
    """A gibbous disc lit from the right (+x); the terminator ellipse at ``terminator`` x R
    from the centre, blurred by ``soft`` px (UV's is softer than IR's)."""
    yy, xx = np.mgrid[0:H, 0:H].astype(np.float32)
    x, y = xx - CX - dx, yy - CY
    rr = np.hypot(x, y)
    inside = np.clip(R - rr + 0.5, 0, 1)
    half = np.sqrt(np.clip(1 - (y / R) ** 2, 0, 1)) * R  # half-chord at this row
    lit = np.clip((x - terminator * half) / soft + 0.5, 0, 1)
    img = cv2.GaussianBlur((inside * lit).astype(np.float32), (0, 0), 1.5)
    return (0.02 + 0.8 * img).astype(np.float32)


def test_limb_nudge_ignores_the_terminator() -> None:
    """UV and IR in the same place, terminators of different softness (2026-06-19: the old
    whole-band correlation called that a 1.1 px offset): no nudge."""
    r = cp.disc_radius_map(meas(), (H, H))
    uv = cp.normalise(phased(terminator=-0.3, soft=6.0), r)[0]
    ir = cp.normalise(phased(terminator=-0.3, soft=1.0), r)[0]
    dx, dy = cp.limb_shift(uv, ir, r)
    assert np.hypot(dx, dy) < 0.15
    ir = cp.normalise(phased(0.5, terminator=-0.3, soft=1.0), r)[0]
    dx, dy = cp.limb_shift(uv, ir, r)
    assert abs(dx + 0.5) < 0.15 and abs(dy) < 0.15


def test_filter_folders(tmp_path: Path) -> None:
    night = tmp_path / "night"
    (night / "filters" / "UV").mkdir(parents=True)
    (night / "filters" / "IR").mkdir()
    assert cp.filter_dirs(night) == (night / "filters/UV", night / "filters/IR", night)
    (night / "filters/UV" / DEGHOST_DIR).mkdir()
    (night / "filters/UV" / DEGHOST_DIR / DEGHOST_LOG).write_text("{}")
    assert cp.filter_dirs(night)[0] == night / "filters/UV" / DEGHOST_DIR
    assert cp.filter_dirs(night / "filters/UV")[2] == night
    raw = tmp_path / "raw"
    (raw / "uv").mkdir(parents=True)
    (raw / "ir").mkdir()
    assert cp.filter_dirs(raw / "uv") == (raw / "uv", raw / "ir", raw)
    assert cp.filter_dirs(raw / "ir") == (raw / "uv", raw / "ir", raw)
    assert cp.filter_dirs(night / "filters/IR")[2] == night
    with pytest.raises(ValueError, match="derot filters"):
        cp.filter_dirs(raw)


def test_newest_processed_version_wins(tmp_path: Path) -> None:
    base = tmp_path / "2026-05-09-1857_7-Venus_derot.tif"
    base.write_bytes(b"x")
    assert cp.pick_source(base, "proc") == base
    for i, name in enumerate(["_proc", "_proc_v2", "_procx"]):
        p = tmp_path / f"{base.stem}{name}.tif"
        p.write_bytes(b"x")
        os.utime(p, (1000 + i, 1000 + i))
    assert cp.newest_processed(base) == tmp_path / f"{base.stem}_proc_v2.tif"
    assert cp.pick_source(base, "derot") == base


def _mi(t: str) -> MeasuredImage:
    return MeasuredImage(Path(t), meas(t))


def test_mid_moment_lies_where_both_filters_were_taken() -> None:
    uv = [_mi(f"2026-05-09T18:{m}:00") for m in (45, 50, 55)] + [_mi("2026-05-09T19:22:00")]
    ir = [_mi(f"2026-05-09T17:{m}:00") for m in (49, 55)] + [_mi("2026-05-09T19:10:00")]
    (t,) = cp.epochs_for(uv, ir, cp.ComposeOptions())
    assert t.isot.startswith("2026-05-09T18:57:30")  # middle of 18:45-19:10, not of 17:49-19:22


def test_options_are_checked() -> None:
    with pytest.raises(ValueError):
        cp.ComposeOptions(g_ir=1.5).check()
    with pytest.raises(ValueError):
        cp.ComposeOptions(every_min=2).check()


def test_split_folders_keep_the_session_settings(tmp_path: Path) -> None:
    import tomllib

    from derot.core.venus.filters import inherited_config

    (tmp_path / "derot.toml").write_text(
        'planet = "venus"\nmirrored = true\n[pairing]\nmeasure = "raw"\n'
        '[filters]\nUV = ["1800_0"]\n'
    )
    cfg = inherited_config(tmp_path)
    assert cfg == {"planet": "venus", "mirrored": True, "pairing": {"measure": "raw"}}
    assert "filters" in tomllib.loads((tmp_path / "derot.toml").read_text())  # untouched
