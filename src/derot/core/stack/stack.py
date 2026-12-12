"""Phase 6c - alignment and stacking (what AutoStakkert!3's stacking does).

One streaming pass over the kept frames (never more than one frame in memory besides the sums):

1. **Reference**: the best ~10 % of the kept frames (at most 50, at least 5), each registered to
   the best one (``global_shift``), averaged.
2. **Global alignment**: every frame's sub-pixel shift against the reference: brightness centroid
   above 30 % of the planet (default; least squares and phase correlation selectable). Phase
   correlation threw 10 %+ of soft Saturn frames 10-4000 px off (glow doubled, half the APs lost).
3. **Alignment points (APs)**: grids of square boxes over the planet - size auto from the planet's
   extent (~12 %, 24-96 px, a multiple of 8; overridable), spacing half the size, plus grids of
   1.5x and 3x that size on top (like AS!3's "double AP grid"); a box is kept
   when the reference is bright there (mean >= ``min_bright`` x the planet's median) and has
   structure (Laplacian contrast). Per frame and AP: the local shift by normalised cross-
   correlation (OpenCV matchTemplate) in a +-``search`` px window around the global shift,
   refined to sub-pixel with a parabola through the peak; a correlation below 0.5 or a peak on
   the window's edge is dropped (the frame falls back to its global shift there). Also per AP:
   the local sharpness (Laplacian variance of the box, relative to the reference's).
4. **Warp field**: the AP shifts become a smooth field by Gaussian-kernel interpolation
   (sigma = the AP spacing), fading to the global shift away from the APs. With several sizes,
   largest first: each smaller size is searched around the field so far and adds its residual.
   The frame is resampled with it (cv2.remap, bicubic).
5. **Weighted stack**: each pixel's frame weight = the nearby APs' local sharpness (power 1),
   interpolated the same way (the frame's global score away from the APs): a frame counts where
   it is sharp. Sum(w x frame) / sum(w).
6. Optional **drizzle** (1.5x / 2x): every warped input pixel is spread bilinearly onto the finer
   output grid (shift-and-add drizzle, drop = one output pixel); worthwhile only on undersampled
   data.

Afterwards: RGB channels aligned to green (core/postprocess/ops: rgb_shifts / align_stack), the
stack scaled so the planet's 99.9th percentile sits at 70 % of full scale (AS!3's "normalize
stack 70 %" on the owner's nights), and a sharpened ``_conv`` twin (see ``conv_sharpen``).
"""

from __future__ import annotations

import json
import math
import time as _time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.stack.ingest import IngestResult, map_crops
from derot.core.stack.quality import GradeResult

F32 = NDArray[np.float32]


@dataclass
class StackOptions:
    ap_size: int | None = None  # px; None = auto from the planet's extent
    ap_spacing: int | None = None  # px; None = size / 2
    min_bright: float = 0.25  # AP kept where the reference is >= this x the planet's median
    search: int | None = None  # local search radius, px; None = max(4, size / search_div)
    search_div: int = 6
    bandpass: bool = False  # match APs on band-passed images (DoG 1-4 px) instead of brightness
    # warp-field smoothing, in AP spacings: 1 was clearly best on real captures (2 and 3 lost
    # 2-19 % sharpness vs AS!3: real seeing distorts at fine scales)
    field_sigma: float = 1.0
    min_ap: int = 24  # smallest automatic AP size, px
    # automatic AP size as a share of the planet's extent: 0.12 beat 0.18 on the high-quality
    # Jupiter and Saturn SERs (48 vs 64-72 px: +1-3 % fine detail, docs/validation/phase-6.md)
    ap_share: float = 0.12
    drizzle: float = 1.0  # 1, 1.5 or 2
    align_rgb: bool = True
    normalize: float = 0.70  # planet 99.9th percentile -> this fraction of full scale
    conv: bool = True  # write the sharpened twin
    conv_blend: float = (
        0.0  # share of the raw stack mixed into the _conv twin (AS!3's "Blend RAW in")
    )
    # frame weight = (local sharpness) ** power; 0 = equal weights. On Saturn 2026-11-27 2008_6
    # power 1 gave the sharpest stack with the least noise (2 concentrated the weight on fewer
    # frames: 35 % more sky noise; 0 slightly softer)
    weight_power: float = 1.0
    # global (whole-frame) shift: "ls" | "centroid" | "phase" (see ``global_shift``)
    global_align: str = "centroid"
    # AP box sizes, as multiples of the AP size (AS!3's "double AP grid" lays 1x, ~1.5x and ~3x
    # grids on top of each other); (1.0,) = one size. The larger boxes are searched first and
    # catch the smaller ones' misses (Saturn 48 px: 4.1 % -> 2.5 % dropped)
    ap_scales: tuple[float, ...] = (1.0, 1.5, 3.0)
    # how several AP sizes make one warp field: "pyramid" (largest first; each smaller size is
    # searched around the field so far and adds its residual) or "blend" (one kernel over all)
    ap_mode: str = "pyramid"


@dataclass
class APGrid:
    size: int
    spacing: int
    centres: list[tuple[int, int]]  # (x, y) in crop pixels
    sizes: list[int] = field(default_factory=list)  # per centre; empty = all ``size``

    def size_of(self, j: int) -> int:
        return self.sizes[j] if self.sizes else self.size

    @property
    def count(self) -> int:
        return len(self.centres)


@dataclass
class StackLog:
    capture: str
    raw: str
    conv: str | None
    frames: list[int]
    mid_utc: str | None
    keep_pct: float
    noise_robust: int
    ap_grid: dict[str, Any]
    ap_dropped_share: float  # share of AP measurements that fell back to the global shift
    global_shifts: list[tuple[float, float]]
    rgb_shift: list[list[float]] | None
    drizzle: float
    crop: int
    seconds: float
    frames_per_s: float
    options: dict[str, Any] = field(default_factory=dict)

    def save(self, path: Path) -> Path:
        path.write_text(json.dumps(asdict(self), indent=1))
        return path


# --- small helpers --------------------------------------------------------------------------------


def luminance(a: NDArray[Any]) -> F32:
    f = a.astype(np.float32)
    if f.ndim == 3:
        f = np.asarray(cv2.transform(f, np.full((1, 3), 1.0 / 3.0, np.float32)))
    return np.asarray(f, np.float32)


def _hann(shape: tuple[int, int]) -> F32:
    return np.asarray(cv2.createHanningWindow((shape[1], shape[0]), cv2.CV_32F), np.float32)


def phase_shift(ref: F32, img: F32, win: F32) -> tuple[float, float, float]:
    """(dx, dy, response): how far ``img`` is shifted relative to ``ref`` (sub-pixel)."""
    (dx, dy), resp = cv2.phaseCorrelate(ref, img, win)
    return float(dx), float(dy), float(resp)


def centroid(lum: F32) -> tuple[float, float]:
    """Brightness centroid above 30 % of the way from the sky to the planet's top (x, y)."""
    bg = float(np.median(lum[::3, ::3]))
    top = float(np.percentile(lum[::3, ::3], 99.8))
    w = np.clip(lum - (bg + 0.3 * (top - bg)), 0, None)
    tot = float(w.sum())
    if tot <= 0:
        return lum.shape[1] / 2, lum.shape[0] / 2
    m = cv2.moments(w.astype(np.float32))
    return float(m["m10"] / m["m00"]), float(m["m01"] / m["m00"])


def global_shift(
    ref: F32, img: F32, win: F32, ref_mask: NDArray[Any] | None = None, method: str = "ls"
) -> tuple[float, float]:
    """(dx, dy) of ``img`` relative to ``ref``. "ls" (default): least squares on the planet
    (core/postprocess/ops.ls_shift), checked against the centroids (> 3 px apart -> centroid);
    "centroid"; "phase": phase correlation, which on soft Saturn frames (2026-12-03, peak ~0.16)
    threw 10 %+ of the frames 10-4000 px off and doubled the glow around the planet."""
    if method == "phase":
        dx, dy, _ = phase_shift(ref, img, win)
        return dx, dy
    (rx, ry), (ix, iy) = centroid(ref), centroid(img)
    c = (ix - rx, iy - ry)
    if method == "centroid":
        return c
    from derot.core.postprocess.ops import ls_shift

    mask = ref_mask if ref_mask is not None else planet_mask(ref).astype(np.float32)
    d = ls_shift(ref, img, mask)
    if d is None or math.hypot(d[0] - c[0], d[1] - c[1]) > 3.0:
        return c
    return float(d[0]), float(d[1])


def shift_image(a: NDArray[Any], dx: float, dy: float) -> F32:
    """Move ``a`` by (-dx, -dy) so that it lines up with the reference (bicubic, black outside)."""
    m = np.array([[1, 0, -dx], [0, 1, -dy]], np.float32)
    h, w = a.shape[:2]
    return np.asarray(
        cv2.warpAffine(a.astype(np.float32), m, (w, h), flags=cv2.INTER_CUBIC), np.float32
    )


def _subpixel_peak(c: F32) -> tuple[float, float, float]:
    """Peak of a correlation map with a parabola through it: (x, y, value); x/y NaN on the edge."""
    _mn, mx, _l, (px, py) = cv2.minMaxLoc(c)
    h, w = c.shape
    if px <= 0 or py <= 0 or px >= w - 1 or py >= h - 1:
        return math.nan, math.nan, float(mx)
    l_, r_ = c[py, px - 1], c[py, px + 1]
    t_, b_ = c[py - 1, px], c[py + 1, px]
    dx = 0.5 * (l_ - r_) / (l_ - 2 * mx + r_) if (l_ - 2 * mx + r_) != 0 else 0.0
    dy = 0.5 * (t_ - b_) / (t_ - 2 * mx + b_) if (t_ - 2 * mx + b_) != 0 else 0.0
    return px + float(np.clip(dx, -0.5, 0.5)), py + float(np.clip(dy, -0.5, 0.5)), float(mx)


def _bandpass(a: F32) -> F32:
    """Fine detail only (difference of Gaussians, 1 and 4 px): AP matching on it gives a sharp
    correlation peak on features instead of a broad ramp following the brightness gradient."""
    return np.asarray(
        cv2.GaussianBlur(a, (0, 0), 1.0) - cv2.GaussianBlur(a, (0, 0), 4.0), np.float32
    )


def _lap_var(a: F32) -> float:
    return float(np.var(cv2.Laplacian(cv2.GaussianBlur(a, (0, 0), 1.0), cv2.CV_32F)))


# --- the reference and the AP grid ---------------------------------------------------------------


def build_reference(crops: list[NDArray[Any]], method: str = "ls") -> tuple[F32, NDArray[Any]]:
    """Register the best frames to the first (best) and average: (luminance, full reference)."""
    lum0 = luminance(crops[0])
    win = _hann(lum0.shape)
    mask0 = planet_mask(lum0).astype(np.float32)
    acc = crops[0].astype(np.float32)
    for c in crops[1:]:
        dx, dy = global_shift(lum0, luminance(c), win, mask0, method)
        acc += shift_image(c, dx, dy)
    ref = acc / len(crops)
    return luminance(ref), ref


def planet_mask(lum: F32) -> NDArray[np.bool_]:
    sample = lum[::3, ::3]
    bg = float(np.median(sample))
    noise = 1.4826 * float(np.median(np.abs(sample - bg))) + 1e-6
    top = float(np.percentile(sample, 99.8))
    return np.asarray(cv2.blur(lum, (3, 3)) > bg + max(6 * noise, 0.15 * (top - bg)), bool)


def ap_grid(ref_lum: F32, opts: StackOptions) -> APGrid:
    """AP boxes over the planet (see the module docstring)."""
    mask = planet_mask(ref_lum)
    ys, xs = np.nonzero(mask)
    if len(xs) < 50:
        h, w = ref_lum.shape
        return APGrid(32, 16, [(w // 2, h // 2)])
    extent = max(xs.max() - xs.min(), ys.max() - ys.min())
    size = opts.ap_size or int(np.clip(round(opts.ap_share * extent / 8) * 8, opts.min_ap, 96))
    spacing = opts.ap_spacing or max(8, size // 2)
    median_b = float(np.median(ref_lum[mask])) - float(np.median(ref_lum[~mask]))
    bg = float(np.median(ref_lum[~mask])) if (~mask).any() else 0.0
    h, w = ref_lum.shape
    half = size // 2
    centres = []
    lap = np.abs(cv2.Laplacian(cv2.GaussianBlur(ref_lum, (0, 0), 1.0), cv2.CV_32F))
    lap_floor = 0.15 * float(np.median(lap[mask]))
    for cy in range(int(ys.min()), int(ys.max()) + 1, spacing):
        for cx in range(int(xs.min()), int(xs.max()) + 1, spacing):
            if cx - half < 0 or cy - half < 0 or cx + half >= w or cy + half >= h:
                continue
            box = ref_lum[cy - half : cy + half, cx - half : cx + half]
            if float(box.mean()) - bg < opts.min_bright * median_b:
                continue
            if float(lap[cy - half : cy + half, cx - half : cx + half].mean()) < lap_floor:
                continue
            centres.append((cx, cy))
    if not centres:
        cy, cx = int(np.mean(ys)), int(np.mean(xs))
        centres = [(cx, cy)]
    scales = [k for k in opts.ap_scales if k != 1.0]
    if not scales:
        return APGrid(size, spacing, centres)
    sizes = [size] * len(centres)
    for k in scales:  # larger boxes: brightness only (they always hold structure)
        sz = int(round(size * k / 8) * 8)
        hz, sp = sz // 2, max(8, sz // 2)
        for cy in range(int(ys.min()), int(ys.max()) + 1, sp):
            for cx in range(int(xs.min()), int(xs.max()) + 1, sp):
                if cx - hz < 0 or cy - hz < 0 or cx + hz >= w or cy + hz >= h:
                    continue
                if float(ref_lum[cy - hz : cy + hz, cx - hz : cx + hz].mean()) - bg < (
                    opts.min_bright * median_b
                ):
                    continue
                centres.append((cx, cy))
                sizes.append(sz)
    return APGrid(size, spacing, centres, sizes)


# --- fields ---------------------------------------------------------------------------------------


class _FieldKernel:
    """Gaussian-kernel interpolation from the AP centres to a coarse grid, then to full size."""

    def __init__(
        self, grid: APGrid, shape: tuple[int, int], step: int = 4, k0: float = 0.02,
        sigma_factor: float = 1.0, idx: list[int] | None = None,
    ) -> None:  # fmt: skip
        h, w = shape
        self.shape = shape
        self.step = step
        self.gy, self.gx = np.mgrid[0:h:step, 0:w:step].astype(np.float32)
        idx = list(range(grid.count)) if idx is None else idx
        cs = np.array([grid.centres[j] for j in idx], np.float32).reshape(-1, 2)
        d2 = (self.gx[..., None] - cs[:, 0]) ** 2 + (self.gy[..., None] - cs[:, 1]) ** 2
        if grid.sizes:  # sigma = each AP's own spacing (half its size)
            sig = np.array([max(8, grid.size_of(j) // 2) for j in idx], np.float32) * sigma_factor
            self.k = np.exp(-d2 / (2 * sig * sig)).astype(np.float32)
        else:
            sigma = float(grid.spacing) * sigma_factor
            self.k = np.exp(-d2 / (2 * sigma * sigma)).astype(np.float32)  # (gh, gw, n)
        self.k0 = k0  # weight of the fallback (global) value

    def dense(self, values: F32, valid: NDArray[np.bool_], fallback: float) -> F32:
        k = self.k * valid.astype(np.float32)
        num = (k * values).sum(axis=2) + self.k0 * fallback
        den = k.sum(axis=2) + self.k0
        coarse = (num / den).astype(np.float32)
        h, w = self.shape
        return np.asarray(cv2.resize(coarse, (w, h), interpolation=cv2.INTER_CUBIC), np.float32)

    def coarse_add(self, values: F32, valid: NDArray[np.bool_], base: F32) -> F32:
        """``base`` (coarse grid) plus the APs' residuals ``values`` (fallback 0 = keep base)."""
        k = self.k * valid.astype(np.float32)
        return np.asarray(base + (k * values).sum(axis=2) / (k.sum(axis=2) + self.k0), np.float32)

    def to_full(self, coarse: F32) -> F32:
        h, w = self.shape
        return np.asarray(cv2.resize(coarse, (w, h), interpolation=cv2.INTER_CUBIC), np.float32)


def _box(a: F32, cx: float, cy: float, size: int) -> F32:
    hz = size // 2
    x, y = round(cx), round(cy)
    return a[y - hz : y + hz, x - hz : x + hz]


@dataclass
class _Level:
    size: int
    idx: list[int]
    kernel: _FieldKernel


def _levels(grid: APGrid, shape: tuple[int, int], o: StackOptions) -> list[_Level]:
    """Pyramid: one level per AP size, largest first. Blend: one level holding every AP."""
    if o.ap_mode == "blend":
        idx = list(range(grid.count))
        return [_Level(0, idx, _FieldKernel(grid, shape, sigma_factor=o.field_sigma, idx=idx))]
    out = []
    for sz in sorted(set(grid.sizes), reverse=True):
        idx = [j for j in range(grid.count) if grid.sizes[j] == sz]
        out.append(_Level(sz, idx, _FieldKernel(grid, shape, sigma_factor=o.field_sigma, idx=idx)))
    return out


def _match_one(
    match_ref: F32, match: F32, lum: F32, cx: int, cy: int, size: int, px0: float, py0: float,
    search: int, ref_q: float,
) -> tuple[float, float, float] | None:  # fmt: skip
    """One AP: (dx, dy, relative sharpness) searched around the predicted shift, or None."""
    h, w = match.shape
    half = size // 2
    tpl = match_ref[cy - half : cy + half, cx - half : cx + half]
    x0 = round(cx + px0) - half - search
    y0 = round(cy + py0) - half - search
    x1, y1 = x0 + size + 2 * search, y0 + size + 2 * search
    if x0 < 0 or y0 < 0 or x1 > w or y1 > h:
        return None
    c = np.asarray(cv2.matchTemplate(match[y0:y1, x0:x1], tpl, cv2.TM_CCOEFF_NORMED), np.float32)
    px, py, val = _subpixel_peak(c)
    if not math.isfinite(px) or val < 0.5:
        return None
    dx, dy = x0 + px + half - cx, y0 + py + half - cy
    box = _box(lum, cx + dx, cy + dy, size)
    q = _lap_var(box) / max(ref_q, 1e-9) if box.shape == tpl.shape else 0.0
    return dx, dy, q


def _match_multi(
    grid: APGrid, levels: list[_Level], match_ref: F32, match: F32, lum: F32, gdx: float,
    gdy: float, o: StackOptions, ref_q: NDArray[np.float32],
) -> tuple[F32, F32, F32, NDArray[np.bool_], int, F32, F32]:  # fmt: skip
    """APs of several sizes -> per-AP shifts and sharpness and the warp field (dense x, y)."""
    n = grid.count
    dxs, dys, qs = (np.zeros(n, np.float32) for _ in range(3))
    ok = np.zeros(n, bool)
    dropped = 0
    k0 = levels[0].kernel
    cfx = np.full(k0.gx.shape, gdx, np.float32)  # coarse field so far
    cfy = np.full(k0.gx.shape, gdy, np.float32)
    for lv in levels:
        rx = np.zeros(len(lv.idx), np.float32)
        ry = np.zeros(len(lv.idx), np.float32)
        lok = np.zeros(len(lv.idx), bool)
        for i, j in enumerate(lv.idx):
            cx, cy = grid.centres[j]
            sz = grid.size_of(j)
            if o.ap_mode == "blend":
                px0, py0 = gdx, gdy
            else:  # the field so far at this AP
                gi = min(round(cy / k0.step), cfx.shape[0] - 1)
                gj = min(round(cx / k0.step), cfx.shape[1] - 1)
                px0, py0 = float(cfx[gi, gj]), float(cfy[gi, gj])
            r = _match_one(match_ref, match, lum, cx, cy, sz, px0, py0,
                           o.search or max(4, sz // o.search_div), float(ref_q[j]))  # fmt: skip
            if r is None:
                dropped += 1
                continue
            dxs[j], dys[j], qs[j] = r
            ok[j] = lok[i] = True
            rx[i], ry[i] = r[0] - px0, r[1] - py0
        if o.ap_mode == "blend":
            vx = np.array([dxs[j] for j in lv.idx], np.float32)
            vy = np.array([dys[j] for j in lv.idx], np.float32)
            return (
                dxs,
                dys,
                qs,
                ok,
                dropped,
                lv.kernel.dense(vx, lok, gdx),
                lv.kernel.dense(vy, lok, gdy),
            )
        cfx = lv.kernel.coarse_add(rx, lok, cfx)
        cfy = lv.kernel.coarse_add(ry, lok, cfy)
    return dxs, dys, qs, ok, dropped, k0.to_full(cfx), k0.to_full(cfy)


# --- the stack ------------------------------------------------------------------------------------


@dataclass
class _Aligned:
    """One frame's contribution: global shift, weighted warped frame, its weights, APs dropped."""

    shift: tuple[float, float]
    part: NDArray[np.float32]
    weight: NDArray[np.float32]
    dropped: int


def stack_capture(
    ingested: IngestResult,
    graded: GradeResult,
    out_dir: Path,
    opts: StackOptions | None = None,
    planet: str | None = None,
    progress: Callable[[str], None] | None = None,
    cancel: Any = None,
) -> StackLog:
    """Align and stack the kept frames of a graded capture; write the raw + _conv TIFFs and the
    stack log. Returns the log."""
    import tifffile

    from derot.core.postprocess import ops

    o = opts or StackOptions()
    t0 = _time.perf_counter()
    keep = set(graded.keep)
    score = graded.score_of()
    if not keep:
        raise ValueError(f"{Path(ingested.path).name}: no frames to stack")
    # 1. reference from the best kept frames
    best = sorted(keep, key=lambda i: -score[i])[: int(np.clip(len(keep) // 10, 5, 50))]
    by_index = {r.index: r for r in ingested.used}
    best_crops: dict[int, NDArray[Any]] = {  # read only these frames (time order, as before)
        rec.index: crop
        for rec, crop in map_crops(
            ingested, lambda _r, c: c, [by_index[i] for i in sorted(best)], cancel=cancel
        )
    }
    if len(best_crops) < len(best):
        raise ValueError(f"{Path(ingested.path).name}: cancelled")
    ref_lum, _ref = build_reference([best_crops[i] for i in best], o.global_align)
    win = _hann(ref_lum.shape)
    ref_mask = planet_mask(ref_lum).astype(np.float32)
    grid = ap_grid(ref_lum, o)
    size, half = grid.size, grid.size // 2
    search = o.search or max(4, size // o.search_div)
    match_ref = _bandpass(ref_lum) if o.bandpass else ref_lum
    ref_q = np.array(
        [
            _lap_var(ref_lum[cy - half : cy + half, cx - half : cx + half])
            for cx, cy in grid.centres
        ],
        np.float32,
    )
    kernel = _FieldKernel(grid, ref_lum.shape, sigma_factor=o.field_sigma)
    if (
        grid.sizes
    ):  # per-AP sizes: sharpness reference per box, one kernel per size (or one for all)
        ref_q = np.array(
            [
                _lap_var(_box(ref_lum, cx, cy, grid.size_of(j)))
                for j, (cx, cy) in enumerate(grid.centres)
            ],
            np.float32,
        )
        levels = _levels(grid, ref_lum.shape, o)
    h, w = ref_lum.shape
    s = float(o.drizzle) if o.drizzle and o.drizzle > 1 else 1.0
    oh, ow = round(h * s), round(w * s)
    sample = next(iter(best_crops.values()))
    nch = sample.shape[2] if sample.ndim == 3 else 1
    del best_crops, sample
    acc = np.zeros((oh, ow, nch), np.float64)
    wsum = np.zeros((oh, ow), np.float64)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    if s != 1.0:  # drizzle: each output pixel samples the frame at its position on the input grid
        oy, ox = np.mgrid[0:oh, 0:ow].astype(np.float32)
        iy, ix = (oy + 0.5) / s - 0.5, (ox + 0.5) / s - 0.5
    gmax = max(score[i] for i in keep) or 1.0
    pw = o.weight_power

    def align(rec: Any, crop: NDArray[Any]) -> _Aligned:
        """One frame: global shift, AP shifts + sharpness, warp field, the weighted warped frame.
        Pure (no shared state), so it runs on threads; the sums are made in frame order."""
        lum = luminance(crop)
        gdx, gdy = global_shift(ref_lum, lum, win, ref_mask, o.global_align)
        match = _bandpass(lum) if o.bandpass else lum
        # local shifts and sharpness per AP (around the global shift)
        if grid.sizes:
            dxs, dys, qs, ok, dropped, fx, fy = _match_multi(
                grid, levels, match_ref, match, lum, gdx, gdy, o, ref_q
            )
        else:
            dxs = np.zeros(grid.count, np.float32)
            dys = np.zeros(grid.count, np.float32)
            qs = np.zeros(grid.count, np.float32)
            ok = np.zeros(grid.count, bool)
            dropped = 0
            for j, (cx, cy) in enumerate(grid.centres):
                tpl = match_ref[cy - half : cy + half, cx - half : cx + half]
                x0 = round(cx + gdx) - half - search
                y0 = round(cy + gdy) - half - search
                x1, y1 = x0 + size + 2 * search, y0 + size + 2 * search
                if x0 < 0 or y0 < 0 or x1 > w or y1 > h:
                    dropped += 1
                    continue
                region = match[y0:y1, x0:x1]
                c = np.asarray(cv2.matchTemplate(region, tpl, cv2.TM_CCOEFF_NORMED), np.float32)
                px, py, val = _subpixel_peak(c)
                if not math.isfinite(px) or val < 0.5:
                    dropped += 1
                    continue
                dxs[j] = x0 + px + half - cx  # where the reference box sits in this frame
                dys[j] = y0 + py + half - cy
                ok[j] = True
                box = lum[round(cy + dys[j]) - half : round(cy + dys[j]) + half,
                          round(cx + dxs[j]) - half : round(cx + dxs[j]) + half]  # fmt: skip
                qs[j] = (
                    _lap_var(box) / max(float(ref_q[j]), 1e-9) if box.shape == tpl.shape else 0.0
                )
            fx = kernel.dense(dxs, ok, gdx)
            fy = kernel.dense(dys, ok, gdy)
        g = (score[rec.index] / gmax) ** pw
        qp = qs**pw
        base_ok = ok & (qs > 0) & (np.array([grid.size_of(j) for j in range(grid.count)]) == size)
        wq = kernel.dense(
            qp,
            base_ok if grid.sizes else ok & (qs > 0),
            g * float(np.median(qp[ok])) if ok.any() else g,
        )
        img = crop.astype(np.float32)
        if img.ndim == 2:
            img = img[..., None]
        if s == 1.0:
            warped = cv2.remap(
                img, xx + fx, yy + fy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT
            )
            part = warped.reshape(h, w, nch) * wq[..., None]
            return _Aligned((gdx, gdy), part, wq, dropped)
        fxs = cv2.resize(fx, (ow, oh), interpolation=cv2.INTER_LINEAR)
        fys = cv2.resize(fy, (ow, oh), interpolation=cv2.INTER_LINEAR)
        wqs = np.asarray(cv2.resize(wq, (ow, oh), interpolation=cv2.INTER_LINEAR), np.float32)
        warped = cv2.remap(
            img, ix + fxs, iy + fys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT
        )
        return _Aligned((gdx, gdy), warped.reshape(oh, ow, nch) * wqs[..., None], wqs, dropped)

    shifts: list[tuple[float, float]] = []
    dropped = total = 0
    kept_recs = [r for r in ingested.used if r.index in keep]
    n = len(kept_recs)
    done = 0
    for _rec, a in map_crops(ingested, align, kept_recs, cancel=cancel):
        shifts.append((round(a.shift[0], 3), round(a.shift[1], 3)))
        dropped += a.dropped
        total += grid.count
        acc += a.part  # in frame order: the same sums whatever the number of threads
        wsum += a.weight
        done += 1
        if progress and done % 200 == 0:
            progress(f"{Path(ingested.path).name}: stacked {done}/{n}")
    result = (acc / np.maximum(wsum, 1e-12)[..., None]).astype(np.float32)
    result = result[..., 0] if nch == 1 else result
    # RGB alignment (dispersion) on the stack
    rgb_shift = None
    lum_out = luminance(result)
    if o.align_rgb and result.ndim == 3:
        sh = ops.rgb_shifts(result / max(float(result.max()), 1e-9))
        rgb_shift = [list(map(float, sh["r"])), list(map(float, sh["b"]))]
        result = np.asarray(ops.align_stack(result, rgb_shift), np.float32)
    # normalise like AS!3 (planet 99.9th percentile -> 70 % of full scale), 16 bit
    m = planet_mask(lum_out)
    top = float(np.percentile(lum_out[m], 99.9)) if m.any() else float(lum_out.max())
    scale = (o.normalize * 65535.0) / max(top, 1e-9)
    raw16 = np.clip(result * scale, 0, 65535).astype(np.uint16)
    # names: <mid UT>-<Planet>_lapl<k>_ap<n>[_conv].tif in <out>/AS_P<pct>/ or AS_F<n>/
    stamp = (
        _ut_stamp(graded.mid_utc)
        if graded.mid_utc
        else Path(ingested.path).stem.split("-" + (planet or ""))[0]
    )
    pname = (planet or "Planet").capitalize()
    tag = f"_lapl{graded.noise_robust}_ap{grid.count}" + (
        f"_Drizzle{round(s * 10)}" if s > 1 else ""
    )
    folder = out_dir / graded.folder_name
    folder.mkdir(parents=True, exist_ok=True)
    cfg = folder / "derot.toml"
    if not cfg.exists():  # measure our stacks on the raw twin: a sharpened _conv biases the limb
        cfg.write_text(  # model (radius 6 % small on Saturn 2026-11-27; raw: within 0.2 %)
            '# written by derot stack\n[pairing]\nmeasure = "raw"\n'
        )
    raw_path = folder / f"{stamp}-{pname}{tag}.tif"
    photometric = "rgb" if raw16.ndim == 3 else "minisblack"
    tifffile.imwrite(raw_path, raw16, photometric=photometric)
    conv_path = None
    if o.conv:
        conv_path = raw_path.with_name(raw_path.stem + "_conv.tif")
        tifffile.imwrite(conv_path, conv_sharpen(raw16, o.conv_blend), photometric=photometric)
    seconds = _time.perf_counter() - t0
    log = StackLog(
        str(ingested.path), str(raw_path), str(conv_path) if conv_path else None, sorted(keep),
        graded.mid_utc, graded.keep_pct, graded.noise_robust,
        {"size": grid.size, "spacing": grid.spacing, "count": grid.count, "centres": grid.centres,
         **({"sizes": grid.sizes} if grid.sizes else {})},
        round(dropped / max(total, 1), 4), shifts, rgb_shift, s, ingested.crop,
        round(seconds, 2), round(done / seconds, 1) if seconds else 0.0, asdict(o),
    )  # fmt: skip
    log.save(raw_path.with_name(raw_path.name + ".stack.json"))
    return log


def _ut_stamp(isot: str) -> str:
    t = Time(isot, scale="utc").to_datetime()
    return f"{t:%Y-%m-%d-%H%M}_{int(t.second // 6)}"


# _conv kernel: AS!3's "Sharpened" output is one fixed 5x5 convolution of each channel of the
# raw stack (the CloudyNights description: a 5x5 matrix in its sharpened_filter.acf). Found by a
# least-squares fit of AS!3 3.1.4 _conv to raw pairs, not by reading AS!3: Saturn 2026-11-27 (3),
# Uranus 2026-11-08, Jupiter 2026-01-17 (2) gave the same kernel to 0.005 (residual 0.05 % of
# the signal, the rounding of AS!3's saved raw stack); edges replicated; sum 0.8, so the _conv
# levels are 0.8 x the raw's. Applied to AS!3's own raw stacks it reproduces its _conv to
# <= 12 of 65535 levels. AS!3's "Blend RAW in for %" mixes the raw back in (``blend``).
CONV_KERNEL: NDArray[np.float32] = (
    np.array(
        [
            [-2, -3, -3, -3, -2],
            [-3, -1, -2, -1, -3],
            [-3, -2, 60, -2, -3],
            [-3, -1, -2, -1, -3],
            [-2, -3, -3, -3, -2],
        ],
        np.float32,
    )
    / 5.0
)


def conv_sharpen(raw16: NDArray[np.uint16], blend: float = 0.0) -> NDArray[np.uint16]:
    """The sharpened twin (``_conv``), AS!3's way: every channel of the raw stack convolved with
    ``CONV_KERNEL`` (edges replicated), clipped; ``blend`` = share of the raw stack mixed back in
    (0-1, AS!3's "Blend RAW in for %"). Our stacks are measured on the raw twin, so the kernel's
    ringing near the limb never reaches a measurement. History: 2026-12-04 an FFT filter with
    AS!3's measured gain per frequency (1.10-1.20x sharper than AS!3, levels x0.82 on the
    brightness only); before that a gentle wavelet sharpening (blurry, levels x1.26)."""
    img = raw16.astype(np.float32)
    out = cv2.filter2D(img, -1, CONV_KERNEL, borderType=cv2.BORDER_REPLICATE)
    if blend:
        b = float(np.clip(blend, 0.0, 1.0))
        out = (1.0 - b) * out + b * img
    return np.asarray(np.clip(np.rint(out), 0, 65535), dtype=np.uint16)
