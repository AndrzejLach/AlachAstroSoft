"""Measure a defocused star ("donut") for collimation.

The reading is the offset of the secondary mirror's shadow from the centre of the outer disc, as a
fraction of the disc radius, in image coordinates (x right, y down). Steps:

1. find the star (largest bright blob on a downscaled copy), cut a region around it;
2. outer edge: 180 rays from the blob centre, the outermost half-level crossing of each ray
   (half of that ray's own peak, so an unevenly lit ring still gives a symmetric edge), robust
   circle fit, then a second pass from the fitted centre;
3. shadow: dark pixels inside 0.88 R, eroded by ~3.5 % of R so the spider's vane shadows vanish,
   largest blob = first guess; then rays from it to the inner half-level crossing and a robust
   circle fit (again two passes).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

N_RAYS = 180
STAR_FIND_SIDE = 512  # star search on a copy at most this large
MEASURE_SIDE = 520  # the region around the star is measured at most this large


class DonutError(ValueError):
    """No usable defocused star in the frame (the message says why)."""


@dataclass
class Reading:
    ok: bool
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    width: int = 0
    height: int = 0
    # outer disc and shadow, full-frame pixels (0-based, centre of the top-left pixel)
    cx: float = 0.0
    cy: float = 0.0
    radius: float = 0.0
    sx: float = 0.0
    sy: float = 0.0
    shadow_radius: float = 0.0
    obstruction: float = 0.0
    # shadow offset from the disc centre, fraction of the disc radius, image axes (y down)
    off_x: float = 0.0
    off_y: float = 0.0
    hole_depth: float = 0.0  # shadow brightness / ring brightness (0 = black hole)
    edge_rms: float = 0.0  # outer-fit residual, px
    shadow_rms: float = 0.0
    peak_level: float = 0.0  # ring brightness as a fraction of full scale (nan for floats)
    saturated: float = 0.0  # fraction of disc pixels at full scale
    snr: float = 0.0
    star_offset: float = 0.0  # disc centre from the frame centre / half the shorter side
    # shape checks (is this a defocused star at all?)
    coverage: float = 0.0  # fraction of rays with an outer edge on the fitted circle
    roundness: float = 0.0  # outer-fit rms / radius
    ring_min: float = 0.0  # dimmest of 12 ring sectors / ring brightness
    sky_level: float = 0.0  # brightness just outside the disc / ring brightness
    # part of the frame searched for the star, [x, y, w, h] (whole frame when empty); a capture
    # program's window is cropped to its preview, so its panels and labels are never measured
    area: list[int] = field(default_factory=list)
    time: float = 0.0  # unix seconds (set by the caller)
    source: str = ""

    @property
    def offset(self) -> NDArray[np.float64]:
        return np.array([self.off_x, self.off_y])

    @property
    def magnitude(self) -> float:
        return math.hypot(self.off_x, self.off_y)

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        for k, v in d.items():
            if isinstance(v, float):
                d[k] = None if not math.isfinite(v) else round(v, 5)
        d["magnitude"] = round(self.magnitude, 5)
        return d


@dataclass
class MeasureOptions:
    off_axis_warn: float = 0.25  # star_offset above this -> warning
    min_radius_px: float = 20.0
    saturation_warn: float = 0.002
    faint_warn: float = 0.12
    # screen capture of a capture program's preview: pixel levels are its display stretch and
    # the frame is a window (or a region of it), so level and off-axis warnings do not apply
    display: bool = False
    # shape checks: anything else bright (a capture program's panels, a room seen through the
    # camera) is "not a defocused star", never a reading
    min_coverage: float = 0.75
    max_roundness: float = 0.1
    min_ring: float = 0.15
    max_sky: float = 0.35
    max_hole_depth: float = 0.9
    crop_to_preview: bool = False  # find the image area of a captured window first


NOT_A_STAR = "not a defocused star: "


def _check_shape(out: Reading, opts: MeasureOptions) -> None:
    if out.coverage < opts.min_coverage:
        raise DonutError(NOT_A_STAR + f"only {out.coverage:.0%} of the edge is round")
    if out.roundness > opts.max_roundness:
        raise DonutError(NOT_A_STAR + "the outline is not a circle")
    if out.sky_level > opts.max_sky:
        raise DonutError(NOT_A_STAR + "the surroundings are not dark")
    if out.ring_min < opts.min_ring:
        raise DonutError(NOT_A_STAR + "the ring is not lit all round")


def luma(data: NDArray[Any], bayer: bool = False) -> NDArray[np.float32]:
    """Float brightness; a Bayer mosaic is box-filtered 2x2 so the pattern does not show."""
    a: NDArray[np.float32] = data.astype(np.float32)
    if a.ndim == 3:
        a = a[..., :3].mean(axis=2, dtype=np.float32)
    if bayer:
        a = np.asarray(cv2.blur(a, (2, 2)), dtype=np.float32)
    return np.ascontiguousarray(a)


def full_scale(data: NDArray[Any]) -> float:
    if data.dtype == np.uint8:
        return 255.0
    if data.dtype == np.uint16:
        top = float(data.max())
        # 12/14-bit cameras written to 16 bit: full scale is the container's
        return 65535.0 if top > 4095 else 4095.0
    return float("nan")


def kasa(x: NDArray[np.float64], y: NDArray[np.float64]) -> tuple[float, float, float]:
    """Algebraic least-squares circle (Kåsa)."""
    a = np.column_stack([x, y, np.ones_like(x)])
    b = x * x + y * y
    sol, *_ = np.linalg.lstsq(a, b, rcond=None)
    cx, cy = sol[0] / 2, sol[1] / 2
    r = math.sqrt(max(sol[2] + cx * cx + cy * cy, 0.0))
    return float(cx), float(cy), r


def robust_circle(
    x: NDArray[np.float64], y: NDArray[np.float64]
) -> tuple[float, float, float, float, int]:
    """Kåsa fit with two rounds of 3-sigma (MAD) rejection. Returns cx, cy, r, rms, n used."""
    keep = np.isfinite(x) & np.isfinite(y)
    cx = cy = r = 0.0
    for _ in range(3):
        if keep.sum() < 8:
            raise DonutError("too few edge points")
        cx, cy, r = kasa(x[keep], y[keep])
        res = np.hypot(x - cx, y - cy) - r
        mad = float(np.median(np.abs(res[keep]))) * 1.4826
        new = keep & (np.abs(res) <= max(3 * mad, 0.3))
        if new.sum() == keep.sum():
            break
        keep = new
    res = np.hypot(x[keep] - cx, y[keep] - cy) - r
    return cx, cy, r, float(np.sqrt(np.mean(res**2))), int(keep.sum())


def _ray_profiles(
    img: NDArray[np.float32], cx: float, cy: float, rmax: float, step: float = 0.5
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """Bilinear samples along N_RAYS rays: profiles (rays x samples), radii, angles."""
    th = np.linspace(0, 2 * np.pi, N_RAYS, endpoint=False)
    rr = np.arange(0, rmax, step)
    xs = cx + np.cos(th)[:, None] * rr[None, :]
    ys = cy + np.sin(th)[:, None] * rr[None, :]
    prof = ndimage.map_coordinates(img, [ys, xs], order=1, mode="constant", cval=0.0)
    return prof.astype(np.float64), rr, th


def _crossing(p: NDArray[np.float64], i: int, level: float, rr: NDArray[np.float64]) -> float:
    """Sub-sample position where p crosses ``level`` between samples i and i+1."""
    a, b = p[i], p[i + 1]
    f = 0.5 if a == b else (level - a) / (b - a)
    return float(rr[i] + min(max(f, 0.0), 1.0) * (rr[i + 1] - rr[i]))


def _outer_edge(
    img: NDArray[np.float32], cx: float, cy: float, rmax: float, noise: float
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    prof, rr, th = _ray_profiles(img, cx, cy, rmax)
    radii = np.full(N_RAYS, np.nan)
    for k in range(N_RAYS):
        p = prof[k]
        ip = int(np.argmax(p))
        if p[ip] < 5 * noise:
            continue
        level = 0.5 * p[ip]
        above = np.nonzero(p[ip:] >= level)[0] + ip
        i = int(above[-1])
        if i + 1 >= len(p):
            continue  # runs off the region: no edge on this ray
        radii[k] = _crossing(p, i, level, rr)
    return _ring_points(radii, th, cx, cy)


def _ring_points(
    radii: NDArray[np.float64], th: NDArray[np.float64], cx: float, cy: float
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    med = np.nanmedian(radii) if np.isfinite(radii).any() else np.nan
    ok = np.isfinite(radii) & (radii > 0.72 * med) & (radii < 1.32 * med)
    r = np.where(ok, radii, np.nan)
    return cx + np.cos(th) * r, cy + np.sin(th) * r


def _inner_edge(
    img: NDArray[np.float32], sx: float, sy: float, rs: float, ring: float
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Rays from inside the shadow: the first rise through half-way between the shadow floor and
    the ring brightness just outside it."""
    prof, rr, th = _ray_profiles(img, sx, sy, 2.2 * rs + 4, step=0.25)
    radii = np.full(N_RAYS, np.nan)
    inner = rr < 0.5 * rs
    for k in range(N_RAYS):
        p = prof[k]
        floor = float(np.mean(p[inner])) if inner.any() else float(p[0])
        win = (rr > 0.7 * rs) & (rr < 1.9 * rs)
        top = float(np.max(p[win])) if win.any() else ring
        if top - floor < 0.25 * ring:
            continue
        level = 0.5 * (floor + top)
        start = int(np.searchsorted(rr, 0.3 * rs))
        above = np.nonzero(p[start:] >= level)[0]
        if not len(above):
            continue
        i = int(above[0]) + start - 1
        if i < 0:
            continue
        radii[k] = _crossing(p, i, level, rr)
    return _ring_points(radii, th, sx, sy)


def _ring_and_sky(
    roi: NDArray[np.float32],
    dx: NDArray[Any],
    dy: NDArray[Any],
    dist: NDArray[Any],
    r: float,
    ring: float,
) -> tuple[float, float]:
    """Dimmest ring sector (12 sectors, 0.6-0.95 R, 75th percentile each, so vane shadows and a
    passing shadow edge do not count) and the sky just outside (1.15-1.4 R, median), both as a
    fraction of the ring brightness. Only pixels inside the region count."""
    band = (dist > 0.6 * r) & (dist < 0.95 * r)
    sector = ((np.arctan2(dy, dx) + np.pi) / (2 * np.pi) * 12).astype(int) % 12
    levels = []
    for k in range(12):
        v = roi[band & (sector == k)]
        if v.size >= 6:
            levels.append(float(np.percentile(v, 75)))
    ring_min = min(levels) / ring if len(levels) >= 9 else 0.0
    sky = roi[(dist > 1.15 * r) & (dist < 1.4 * r)]
    sky_level = float(np.median(sky)) / ring if sky.size >= 20 else 0.0
    return ring_min, sky_level


def _find_stars(
    a: NDArray[np.float32], max_candidates: int = 3
) -> list[tuple[float, float, float, float, float]]:
    """Bright blobs, brightest (by flux) first: centre and radius (full-frame px), background,
    noise. Blobs under 5 % of the brightest one's flux are left out."""
    h, w = a.shape
    f = max(1, math.ceil(max(h, w) / STAR_FIND_SIDE))
    small = cv2.resize(a, (w // f, h // f), interpolation=cv2.INTER_AREA) if f > 1 else a
    bg = float(np.median(small))
    sm = cv2.GaussianBlur(small, (0, 0), 1.5)
    top = float(np.percentile(sm, 99.95))
    noise = max(float(np.median(np.abs(small - bg))) * 1.4826, 1e-4 * max(abs(top), 1e-9))
    if top - bg < 6 * noise / max(f, 1):
        raise DonutError("no star found (frame is empty or too faint)")
    mask = (sm > bg + max(0.25 * (top - bg), 4 * noise / f)).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, lab, _stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n < 2:
        raise DonutError("no star found")
    flux = np.asarray(ndimage.sum(sm - bg, lab, index=np.arange(1, n)), dtype=np.float64)
    out = []
    for k in np.argsort(-flux)[:max_candidates]:
        if flux[k] < 0.05 * flux.max():
            break
        blob = ndimage.binary_fill_holes(lab == k + 1)
        ys, xs = np.nonzero(blob)
        r = math.sqrt(len(xs) / math.pi) * f
        out.append(
            (float(xs.mean() * f + (f - 1) / 2), float(ys.mean() * f + (f - 1) / 2), r, bg, noise)
        )
    return out


def find_preview_area(a: NDArray[Any]) -> tuple[int, int, int, int] | None:
    """The image area of a captured capture-program window: everything that is not flat,
    non-black interface (panels, title bar, the labels and boxes on them). Returns x, y, w, h,
    or None when the whole frame is image."""
    g = a if a.dtype == np.uint8 else cv2.normalize(a, None, 0, 255, cv2.NORM_MINMAX)
    g = g.astype(np.uint8)
    h, w = g.shape[:2]
    k5 = np.ones((5, 5), np.uint8)
    spread = cv2.dilate(g, k5).astype(np.int16) - cv2.erode(g, k5).astype(np.int16)
    flat = ((spread <= 1) & (g > 14)).astype(np.uint8)
    ui = cv2.morphologyEx(flat, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    free = cv2.morphologyEx((ui == 0).astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    n, _lab, st, _ = cv2.connectedComponentsWithStats(free, connectivity=4)
    if n < 2:
        return None
    j = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    x, y, bw, bh = (int(v) for v in st[j, :4])
    if bw * bh < 0.15 * w * h or bw * bh > 0.97 * w * h:
        return None  # nothing that looks like a preview, or the frame is all image
    return x, y, bw, bh


def measure(data: NDArray[Any], bayer: bool = False, opts: MeasureOptions | None = None) -> Reading:
    """Measure one frame. Never raises for bad frames: ``ok`` False and ``error`` say why.

    Up to three bright blobs are tried, brightest first; the first that is a defocused star wins
    (so a bright label next to the star does not hide it)."""
    opts = opts or MeasureOptions()
    h, w = data.shape[:2]
    ax, ay = 0, 0
    if opts.crop_to_preview:
        box = find_preview_area(luma(data, bayer) if data.ndim == 3 else data)
        if box is not None:
            ax, ay, bw, bh = box
            data = data[ay : ay + bh, ax : ax + bw]
    try:
        cands = _find_stars(luma(data, bayer))
    except DonutError as e:
        return _shifted(Reading(ok=False, error=str(e), width=w, height=h), ax, ay, data)
    first = ""
    for cand in cands:
        out = Reading(ok=False, width=w, height=h)
        try:
            _measure(data, bayer, opts, out, cand)
            out.ok = True
            return _shifted(out, ax, ay, data)
        except DonutError as e:
            first = first or str(e)
    fail = Reading(ok=False, error=first or "no star found", width=w, height=h)
    return _shifted(fail, ax, ay, data)


def _shifted(out: Reading, ax: int, ay: int, crop: NDArray[Any]) -> Reading:
    """Back to full-frame coordinates after a preview crop."""
    if ax or ay or crop.shape[1] != out.width or crop.shape[0] != out.height:
        out.area = [ax, ay, int(crop.shape[1]), int(crop.shape[0])]
        if out.ok:
            out.cx, out.cy, out.sx, out.sy = out.cx + ax, out.cy + ay, out.sx + ax, out.sy + ay
    return out


def _measure(
    data: NDArray[Any],
    bayer: bool,
    opts: MeasureOptions,
    out: Reading,
    cand: tuple[float, float, float, float, float],
) -> None:
    a = luma(data, bayer)
    h, w = a.shape
    cx0, cy0, r0, bg, _ = cand
    # region around the star, downscaled to at most MEASURE_SIDE
    half = 1.5 * r0 + 12
    x0, x1 = max(0, int(cx0 - half)), min(w, int(cx0 + half) + 1)
    y0, y1 = max(0, int(cy0 - half)), min(h, int(cy0 + half) + 1)
    touches = x0 == 0 or y0 == 0 or x1 == w or y1 == h
    roi: NDArray[np.float32] = (a[y0:y1, x0:x1] - bg).astype(np.float32)
    s = max(1.0, max(roi.shape) / MEASURE_SIDE)
    if s > 1:
        roi = cv2.resize(  # type: ignore[assignment]
            roi, (round(roi.shape[1] / s), round(roi.shape[0] / s)), interpolation=cv2.INTER_AREA
        )
    roi = cv2.GaussianBlur(roi, (0, 0), 0.8)  # type: ignore[assignment]
    noise = float(np.median(np.abs(roi[roi <= np.percentile(roi, 40)]))) * 1.4826 or 1e-3

    def to_full(x: float, y: float) -> tuple[float, float]:
        # INTER_AREA maps pixel centres: full = (roi + 0.5) * s - 0.5 + origin
        return (x + 0.5) * s - 0.5 + x0, (y + 0.5) * s - 0.5 + y0

    cx, cy = (cx0 - x0 + 0.5) / s - 0.5, (cy0 - y0 + 0.5) / s - 0.5
    rmax = 1.45 * r0 / s + 6
    rms, n_edge = 0.0, 0
    for _ in range(2):
        ex, ey = _outer_edge(roi, cx, cy, rmax, noise)
        cx, cy, r, rms, n_edge = robust_circle(ex, ey)
        rmax = 1.25 * r + 6
    if r * s < opts.min_radius_px:
        raise DonutError(f"star too small ({r * s:.0f} px): defocus more")

    yy, xx = np.mgrid[0 : roi.shape[0], 0 : roi.shape[1]]
    dist = np.hypot(xx - cx, yy - cy)
    ring_vals = roi[(dist > 0.55 * r) & (dist < 0.85 * r)]
    ring = float(np.percentile(ring_vals, 75)) if ring_vals.size else 0.0
    if ring <= 3 * noise:
        raise DonutError("star too faint")
    out.coverage = n_edge / N_RAYS
    out.roundness = rms / r
    out.ring_min, out.sky_level = _ring_and_sky(roi, xx - cx, yy - cy, dist, r, ring)
    _check_shape(out, opts)

    # shadow: dark blob inside 0.88 R after erosion (vane shadows vanish)
    dark = ((roi < 0.5 * ring) & (dist < 0.88 * r)).astype(np.uint8)
    k = max(1, round(r * 0.035))
    er = cv2.erode(dark, np.ones((3, 3), np.uint8), iterations=k)
    n, _lab, stats, cent = cv2.connectedComponentsWithStats(er, connectivity=8)
    if n < 2:
        raise DonutError("no secondary shadow: defocus more")
    j = int(np.argmax(stats[1:, cv2.CC_STAT_AREA])) + 1
    sx, sy = float(cent[j][0]), float(cent[j][1])
    rs = math.sqrt(stats[j, cv2.CC_STAT_AREA] / math.pi) + k
    srms = 0.0
    for _ in range(2):
        ix, iy = _inner_edge(roi, sx, sy, rs, ring)
        sx, sy, rs, srms, _n = robust_circle(ix, iy)
    if not (0.05 * r < rs < 0.85 * r):
        raise DonutError("shadow not resolved: defocus more")
    sd = np.hypot(xx - sx, yy - sy)
    hole = roi[sd < 0.5 * rs]
    depth = float(np.mean(hole)) / ring if hole.size else 1.0
    if depth > opts.max_hole_depth:
        raise DonutError(NOT_A_STAR + "the centre is not darker than the ring")

    out.cx, out.cy = to_full(cx, cy)
    out.radius = r * s
    out.sx, out.sy = to_full(sx, sy)
    out.shadow_radius = rs * s
    out.obstruction = rs / r
    out.off_x = (sx - cx) / r
    out.off_y = (sy - cy) / r
    out.hole_depth = depth
    out.edge_rms = rms * s
    out.shadow_rms = srms * s
    out.snr = ring / noise
    fs = full_scale(data)
    raw = luma(data, bayer)[y0:y1, x0:x1]
    if math.isfinite(fs):
        out.peak_level = float(np.percentile(raw, 99.5)) / fs
        yy2, xx2 = np.mgrid[y0:y1, x0:x1]
        in_disc = np.hypot(xx2 - out.cx, yy2 - out.cy) < out.radius
        out.saturated = float(np.mean(raw[in_disc] >= 0.98 * fs)) if in_disc.any() else 0.0
    else:
        out.peak_level = float("nan")
    out.star_offset = math.hypot(out.cx - (w - 1) / 2, out.cy - (h - 1) / 2) / (0.5 * min(w, h))

    warn = out.warnings
    if touches and (
        out.cx - out.radius < 1 or out.cy - out.radius < 1
        or out.cx + out.radius > w - 2 or out.cy + out.radius > h - 2
    ):  # fmt: skip
        warn.append("The star touches the frame edge: centre it.")
    if opts.display:
        pass
    elif out.saturated > opts.saturation_warn:
        warn.append(f"Saturated ({out.saturated:.1%} of the disc): shorten the exposure.")
    elif math.isfinite(out.peak_level) and out.peak_level < opts.faint_warn:
        warn.append(f"Faint (peak {out.peak_level:.0%} of full scale): raise exposure or gain.")
    if out.snr < 12:
        warn.append(f"Noisy (S/N {out.snr:.0f}): raise exposure or gain.")
    if depth > 0.45:
        warn.append("The shadow is washed out: defocus more.")
    if out.star_offset > opts.off_axis_warn and not opts.display:
        warn.append(
            f"Star {out.star_offset:.0%} off the frame centre: centre it "
            "(off-axis coma looks like miscollimation)."
        )


def direction_words(dx: float, dy: float) -> str:
    """'right', 'up-left', ... for an image-axes vector (y down)."""
    ang = math.degrees(math.atan2(-dy, dx)) % 360
    names = ["right", "up-right", "up", "up-left", "left", "down-left", "down", "down-right"]
    return names[int((ang + 22.5) // 45) % 8]
