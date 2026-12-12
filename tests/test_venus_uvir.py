"""Venus UV + IR: filter tags, suggestions, folder split, IR ghost removal
(docs/design/venus-uvir.md)."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
import tifffile

from derot.core.batch.night import discover
from derot.core.batch.presets import resolve
from derot.core.io.timestamps import capture_time
from derot.core.venus import filters as fl
from derot.core.venus.ghost import (
    DEGHOST_DIR,
    DEGHOST_LOG,
    deghost_folder,
    find_disc,
    fit_ghost,
    ghost_score,
    remove,
)

SKY = 0.01


def venus(h: int = 240, cx: float = 120, cy: float = 120, r: float = 30, blur: float = 1.5):
    """A gibbous disc with a seeing halo (core blur + 20 % wide wings)."""
    yy, xx = np.mgrid[0:h, 0:h].astype(np.float32)
    rr = np.hypot(yy - cy, xx - cx)
    disc = (
        np.clip(r - rr + 0.5, 0, 1)
        * (1 - 0.3 * (rr / r) ** 2)
        * np.clip(1.0 + (xx - cx) / r * 0.4, 0, 1)
    ).astype(np.float32)
    return cv2.GaussianBlur(disc, (0, 0), blur) * 0.8 + cv2.GaussianBlur(disc, (0, 0), 12) * 0.2


def ghosted(dx: int, dy: int, amp: float, seed: int = 1, **kw):
    rng = np.random.default_rng(seed)
    uv = venus(**kw)
    ghost = amp * cv2.GaussianBlur(
        np.roll(np.roll(venus(blur=2.0, **kw), dy, 0), dx, 1), (0, 0), 1.2
    )
    seen = uv + ghost + SKY + rng.normal(0, 0.003, uv.shape).astype(np.float32)
    return seen.astype(np.float32), uv, ghost


IR = venus(cx=110, cy=128, blur=2.0)  # another stack: other crop, other seeing


@pytest.mark.parametrize(("dx", "dy", "amp"), [(-30, -25, 0.35), (-14, -10, 0.3)])
def test_ghost_found_and_removed_with_an_ir_template(dx: int, dy: int, amp: float) -> None:
    seen, uv, ghost = ghosted(dx, dy, amp)
    fit = fit_ghost(seen, IR)
    assert fit.ok, fit.note
    assert abs(fit.dx - dx) < 0.7 and abs(fit.dy - dy) < 0.7
    assert abs(fit.amp - amp) < 0.05
    clean = remove(seen, fit)
    left = np.abs(clean - SKY - uv)[ghost > 0.02].mean() / ghost[ghost > 0.02].mean()
    assert left < 0.1  # overlapping ghost (second case) included
    assert np.abs(clean - SKY - uv)[uv > 0.05].mean() < 0.015


def test_ghost_fit_ignores_uv_markings() -> None:
    """UV and IR differ inside the disc (UV cloud bands, a softer UV terminator): the ghost is
    fitted beside the planet only, so it does not try to explain them and over-subtract a dark
    crescent beside the limb (2026-06-19)."""
    seen, uv, ghost = ghosted(-20, 14, 0.15)
    yy, xx = np.mgrid[0:240, 0:240].astype(np.float32)
    bands = (0.25 * np.sin((yy - 120) / 6.0) * np.exp(-(((xx - 120) / 20) ** 2))).astype(np.float32)
    marks = (uv * bands).astype(np.float32)
    seen, uv = seen + marks, uv + marks
    fit = fit_ghost(seen, IR)
    assert fit.ok, fit.note
    assert abs(fit.dx + 20) < 1.0 and abs(fit.dy - 14) < 1.0
    assert abs(fit.amp - 0.15) < 0.04
    err = remove(seen, fit) - SKY - uv
    beside = (venus() < 0.05) & (ghost > 0.01)
    assert err[beside].min() > -0.03  # no dark crescent
    assert np.abs(err)[ghost > 0.02].mean() < 0.2 * ghost[ghost > 0.02].mean()


def test_no_ghost_is_left_alone() -> None:
    seen, _, _ = ghosted(0, 0, 0.0)
    for tpl in (IR, None):
        fit = fit_ghost(seen, tpl)
        assert not fit.ok
        assert remove(seen, fit) is seen


def test_ghost_without_a_template_is_the_rough_fallback() -> None:
    seen, uv, ghost = ghosted(-30, -25, 0.35)
    fit = fit_ghost(seen)
    assert fit.ok and fit.template == "self"
    assert abs(fit.dx + 30) < 2 and abs(fit.dy + 25) < 2
    clean = remove(seen, fit)
    assert np.abs(clean - SKY - uv)[ghost > 0.02].mean() < 0.3 * ghost[ghost > 0.02].mean()


def test_disc_found_despite_hot_pixels_on_the_frame_edge() -> None:
    a = venus()
    ref = find_disc(a)  # the bright core: toward the lit side of the gibbous disc
    a[60:64, 0:2] = 5.0
    d = find_disc(a)
    assert abs(d.cx - ref.cx) < 0.5 and abs(d.cy - ref.cy) < 0.5 and abs(d.r - ref.r) < 0.5


def test_remove_keeps_the_integer_type() -> None:
    seen, _, _ = ghosted(-30, -25, 0.35)
    img = np.clip(seen * 40000, 0, 65535).astype(np.uint16)
    fit = fit_ghost(img, (IR * 40000).astype(np.uint16))
    out = remove(img, fit)
    assert out.dtype == np.uint16 and out.shape == img.shape
    assert out.astype(float).sum() < img.astype(float).sum()


def test_ghost_score_ranks_ghosted_above_clean() -> None:
    assert ghost_score(ghosted(-30, -25, 0.35)[0]) > 3 * ghost_score(ghosted(0, 0, 0.0)[0])


# ---------------------------------------------------------------- filter tags


@pytest.mark.parametrize(
    ("name", "flt"),
    [
        ("uv", "UV"), ("UV2", "UV"), ("venusUVall", "UV"), ("UVenus", "UV"), ("ir", "IR"),
        ("venusIR", "IR"), ("IrPass", "IR"), ("venusRaw", None), ("UvIrCut", "L"),
        ("saurnUVIRcut", "L"), ("UVIR", None), ("raw", None), ("AS_P25", None), ("Wenus", None),
        ("CH4", "CH4"),
    ],
)  # fmt: skip
def test_filter_from_folder(name: str, flt: str | None) -> None:
    assert fl.filter_from_folder(name) == flt


def test_filter_from_name_and_frame_tag() -> None:
    assert fl.filter_from_name(Path("2026-05-09-1840_5-Venus_UV_lapl6.tif")) == "UV"
    assert fl.filter_from_name(Path("2026-05-09-1840_5-Venus-IR685.tif")) == "IR"
    assert fl.filter_from_name(Path("2026-05-09-1840_5-Venus_lapl6_ap24.tif")) is None
    assert fl.frame_tag(Path("2026-05-09-1840_5-Venus.tif")) == "1840_5"
    assert fl.frame_tag(Path("2026-05-09-18405-Venus_pipp.tif")) == "1840_5"
    assert fl.frame_tag(Path("0001-01-01-0000_0-2026-03-21-1628_5-Venus.tif")) == "1628_5"
    # PIPP's placeholder date in front of the real one is skipped
    t = capture_time(Path("0001-01-01-0000_0-2026-03-21-1628_5-Venus.tif")).time
    assert t.isot.startswith("2026-03-21T16:28:30")


def _write(folder: Path, tag: str, img: np.ndarray, conv: bool = True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    data = np.clip(img * 40000, 0, 65535).astype(np.uint16)
    p = folder / f"2026-05-09-{tag}-Venus_lapl6_ap24.tif"
    tifffile.imwrite(p, data)
    if conv:
        tifffile.imwrite(folder / f"2026-05-09-{tag}-Venus_lapl6_ap24_conv.tif", data)
    return p


NIGHT = {  # tag: (filter, ghost offset) - the ghost grows as the planet sinks
    "1800_0": ("IR", 0), "1802_0": ("IR", 0), "1804_0": ("IR", 0), "1806_0": ("UV", 18),
    "1808_0": ("UV", 20), "1810_0": ("UV", 22), "1812_0": ("IR", 0), "1814_0": ("UV", 26),
    "1816_0": ("UV", 28),
}  # fmt: skip


def _night(folder: Path) -> None:
    for i, (tag, (flt, off)) in enumerate(NIGHT.items()):
        if flt == "IR":
            img = venus(blur=2.0 + 0.1 * i) + SKY
        else:
            img = ghosted(-off, -int(off * 0.8), 0.3, seed=i)[0]
        _write(folder, tag, img)


def test_suggestion_splits_a_mixed_night(tmp_path: Path) -> None:
    _night(tmp_path / "AS_P25")
    rows = fl.classify(tmp_path / "AS_P25")
    assert [r.tag for r in rows] == list(NIGHT)
    assert all(r.filter is None for r in rows)
    assert {r.tag: r.suggestion for r in rows} == {t: f for t, (f, _) in NIGHT.items()}


def test_tag_sources_and_precedence(tmp_path: Path) -> None:
    folder = tmp_path / "uv"
    _write(folder, "1800_0", venus() + SKY, conv=False)
    _write(folder, "1810_0", venus() + SKY, conv=False)
    _write(folder, "1820_0", venus() + SKY, conv=False)
    (folder / "derot.toml").write_text('[filters]\nIR = ["1800_0", "18:15-18:25"]\n')
    rows = {r.tag: r for r in fl.classify(folder, score=False)}
    assert (rows["1800_0"].filter, rows["1800_0"].source) == ("IR", "derot.toml")
    assert (rows["1820_0"].filter, rows["1820_0"].source) == ("IR", "derot.toml")
    assert (rows["1810_0"].filter, rows["1810_0"].source) == ("UV", "folder")


def test_write_splits_the_folder_and_night_uses_the_split(tmp_path: Path) -> None:
    folder = tmp_path / "AS_P25"
    _night(folder)
    meas = folder / "measurements"
    meas.mkdir()
    (meas / "2026-05-09-1800_0-Venus_lapl6_ap24.tif.derot.json").write_text("{}")
    rows = fl.classify(folder)
    assign = fl.resolved(rows)
    fl.save_config(folder, assign)
    dirs = fl.split_folder(folder, rows, assign)
    assert set(dirs) == {"UV", "IR"}
    uv = sorted(p.name for p in dirs["UV"].iterdir() if p.is_symlink())
    assert len(uv) == 2 * 5 and all(p.endswith(".tif") for p in uv)
    assert (
        dirs["IR"] / "measurements" / "2026-05-09-1800_0-Venus_lapl6_ap24.tif.derot.json"
    ).exists()
    assert fl.is_split(folder)
    assert fl.filter_config(folder)["UV"] == ["1806_0", "1808_0", "1810_0", "1814_0", "1816_0"]
    # again: links refreshed, nothing doubled
    fl.split_folder(folder, rows, assign)
    assert len([p for p in dirs["UV"].iterdir() if p.is_symlink()]) == 10

    groups, _ = discover([tmp_path], resolve("measure-only"))
    assert sorted(g.folder.name for g in groups) == ["IR", "UV"]
    assert sum(len(g.files) for g in groups) == len(NIGHT)


def test_deghost_folder_with_its_ir_sibling(tmp_path: Path) -> None:
    for tag, (flt, off) in NIGHT.items():
        if flt == "IR":
            _write(tmp_path / "ir", tag, venus(blur=2.0) + SKY)
        else:
            _write(tmp_path / "uv", tag, ghosted(-off, -int(off * 0.8), 0.3)[0])
    _write(tmp_path / "uv", "1818_0", venus() + SKY)  # no ghost: kept as it was
    res = deghost_folder(tmp_path / "uv")
    out = tmp_path / "uv" / DEGHOST_DIR
    assert res.folder == out
    log = json.loads((out / DEGHOST_LOG).read_text())
    assert len(log["stacks"]) == 2 * 6
    assert res.cleaned == 2 * 5
    clean = out / "2026-05-09-1818_0-Venus_lapl6_ap24.tif"
    assert clean.is_symlink()
    cleaned = out / "2026-05-09-1814_0-Venus_lapl6_ap24.tif"
    assert not cleaned.is_symlink()
    before = tifffile.imread(tmp_path / "uv" / cleaned.name).astype(float)
    after = tifffile.imread(cleaned).astype(float)
    assert after.sum() < 0.85 * before.sum()
    rec = log["stacks"][cleaned.name]
    assert rec["ok"] and rec["template_file"].startswith("2026-05-09-1812_0")
    # the night now takes the cleaned UV stacks, not the originals
    groups, _ = discover([tmp_path], resolve("measure-only"))
    assert sorted(g.folder.name for g in groups) == [DEGHOST_DIR, "ir"]


def test_deghost_refuses_a_folder_without_tags(tmp_path: Path) -> None:
    _write(tmp_path / "AS_P25", "1800_0", venus() + SKY)
    with pytest.raises(ValueError, match="derot filters"):
        deghost_folder(tmp_path / "AS_P25")
