"""Saturn's rings as a map (Phase 10d): the ring brightness of a night's stacks in ring-plane
coordinates, filled where no stack saw the rings, and drawn flat or on the globe.

Ring-plane coordinates: radius r in Saturn equatorial radii (the rings lie in the equatorial
plane, z = 0 in the body frame) and ring longitude theta in degrees, measured in the ring plane
from the direction toward the observer (0 = the middle of the near side, +-90 = the ansae,
+-180 = behind the globe) and increasing in the direction of orbital motion (counter-clockwise
seen from the north). The rings do not turn with the planet's longitude systems, and their look
is nearly the same all round, so theta relative to the observer lines up nights that are weeks
apart.

For every stack each ring cell (r, theta) is placed in the body frame and projected with the
stack's exact geometry (core/derotate/project.py), so object detection is geometric: a cell
counts only when it lies on the ring plane inside the image and is not
  - behind the globe (the line toward the observer meets the spheroid),
  - in the globe's shadow (the line toward the Sun meets it),
  - over a moon or its shadow,
  - C ring seen against the globe (semi-transparent: the globe shows through it).
Each sample is weighted by the stack's quality and its radial resolution (pixels per unit of
radius, squared): with the rings a few degrees open the ansae carry the radial detail and the
near and far sides are strongly foreshortened. Stacks are gain-matched like the planet map (best
stack first, so the ring and the globe share one brightness scale).

Filling: the radial profile (all samples per radius) times a smooth trend around the ring
(Fourier terms up to 2 theta, fitted to the seen cells) stands in where nothing was seen; seen
cells fade into it by their coverage. Opacity per radius comes from the profile (brighter ring
parts are denser: the B ring opaque, the C ring and the Cassini Division faint).
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from derot.core.ephem.bodies import PLANETS, SATURN_RINGS, Planet

Arr = NDArray[np.float64]

A_EQ_KM = PLANETS[Planet.SATURN].equatorial_radius_km
K_SHAPE = PLANETS[Planet.SATURN].polar_radius_km / A_EQ_KM
EDGES: dict[str, float] = {}
for _ring in SATURN_RINGS:
    EDGES.setdefault(f"{_ring.name} inner", _ring.inner_km / A_EQ_KM)
    EDGES[f"{_ring.name} outer"] = _ring.outer_km / A_EQ_KM
R_INNER = min(EDGES.values())  # C ring inner edge (1.239)
R_OUTER = max(EDGES.values())  # A ring outer edge (2.270)
B_INNER = next(r.inner_km for r in SATURN_RINGS if r.name == "B") / A_EQ_KM
RING_EXTENT = 2.32  # globe views with rings fit this many radii from the centre


@dataclass
class RingOptions:
    res_r: float = 0.004  # radius step (Saturn radii, ~240 km)
    res_theta: float = 1.0  # ring longitude step (degrees)
    r_min: float = 1.20  # the strip shows a little beyond the edges
    r_max: float = 2.31
    moon_mask_px: float = 4.0
    limb_margin_px: float = 2.5  # the blurred limb mixes globe and ring light
    s_ref: float = 100.0  # radial resolution (px per radius) that counts as weight 1
    min_weight: float = 0.02
    match_brightness: bool = True
    max_stretch: float = 0.04  # radial registration between stacks, up to +-4 %


@dataclass
class RingMap:
    image: NDArray[np.float32]  # n_r x n_theta x C, seen samples (0 = not seen)
    coverage: NDArray[np.float32]  # summed weight per cell
    filled: NDArray[np.float32]  # seen cells faded into profile x trend everywhere else
    profile: NDArray[np.float32]  # n_r x C
    alpha: NDArray[np.float32]  # n_r opacity (0 outside the rings)
    r: Arr  # radius of each row centre (Saturn radii, increasing downward)
    theta: Arr  # ring longitude of each column centre (-180..180)
    log: dict[str, Any] = field(default_factory=dict)

    @property
    def seen(self) -> NDArray[np.bool_]:
        out: NDArray[np.bool_] = self.coverage > 0
        return out


def ring_grid(opts: RingOptions) -> tuple[Arr, Arr]:
    n_r = max(4, round((opts.r_max - opts.r_min) / opts.res_r))
    n_t = max(8, round(360.0 / opts.res_theta))
    r: Arr = opts.r_min + (np.arange(n_r) + 0.5) * (opts.r_max - opts.r_min) / n_r
    th: Arr = -180.0 + (np.arange(n_t) + 0.5) * 360.0 / n_t
    return r, th


def ring_points(r: Arr, theta_deg: Arr, toward: Arr) -> Arr:
    """Body-frame points (equatorial radii, z = 0) of ring cells, theta measured from the
    direction ``toward`` (a body-frame vector, e.g. toward the observer) in the ring plane."""
    phi = np.radians(theta_deg) + math.atan2(float(toward[1]), float(toward[0]))
    out: Arr = np.stack([r * np.cos(phi), r * np.sin(phi), np.zeros_like(r)], axis=-1)
    return out


def ray_hits_spheroid(p: Arr, d: Arr, k: float = K_SHAPE, scale: float = 1.0) -> NDArray[np.bool_]:
    """Does the ray p + t d (t > 0) meet the spheroid x^2 + y^2 + (z/k)^2 = scale^2?"""
    q = np.array([1.0, 1.0, 1.0 / (k * k)])
    a = float(d @ (q * d))
    if a <= 0:
        return np.zeros(len(p), bool)
    b = 2.0 * (p * q) @ d
    c = (p * p) @ q - scale * scale
    disc = b * b - 4 * a * c
    hit = disc >= 0
    t_far = (-b + np.sqrt(np.where(hit, disc, 0.0))) / (2 * a)
    out: NDArray[np.bool_] = hit & (t_far > 0)
    return out


def _remap(src: NDArray[Any], px: Arr, py: Arr, shape: tuple[int, int]) -> NDArray[np.float32]:
    mx = px.astype(np.float32).reshape(shape)
    my = py.astype(np.float32).reshape(shape)
    out = cv2.remap(
        src.astype(np.float32),
        mx,
        my,
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    return np.asarray(out, np.float32)


def build_ring_map(
    frames: list[Any],
    opts: RingOptions | None = None,
    progress: Callable[[str], None] | None = None,
) -> RingMap:
    """Ring map from measured Saturn stacks (core.maps.build.MapFrame: data, meas, name)."""
    from derot.core.derotate.engine import _moon_mask, default_derotation_system
    from derot.core.derotate.project import body_to_pixels, frame_geometry
    from derot.core.maps.build import _sun_body

    if not frames:
        raise ValueError("no stacks for the ring map")
    if any(f.meas.target is not Planet.SATURN for f in frames):
        raise ValueError("ring maps are only made for Saturn")
    opts = opts or RingOptions()
    system = default_derotation_system(Planet.SATURN)
    r, th = ring_grid(opts)
    n_r, n_t = len(r), len(th)
    rr, tt = (a.ravel() for a in np.meshgrid(r, th, indexing="ij"))
    channels = 1 if frames[0].data.ndim == 2 else frames[0].data.shape[2]
    acc = np.zeros((n_r * n_t, channels))
    wsum = np.zeros(n_r * n_t)
    log_frames: list[dict[str, Any]] = []
    order = sorted(range(len(frames)), key=lambda i: -(frames[i].meas.quality or 0.0))
    dr = 0.01
    r_fine = np.arange(1.15, 2.40, 0.002)
    ref_prof: Arr | None = None
    for n, i in enumerate(order):
        f = frames[i]
        if progress:
            progress(f"rings [{n + 1}/{len(frames)}] {f.name or f.meas.image}")
        fh, fw = f.data.shape[:2]
        fg = frame_geometry(f.meas, system)
        toward = fg.body @ fg.toward_obs
        # radial registration: stretch this stack's ring to line up with the best stack's
        # (a measured radius 1 % off moves the A ring a quarter of the Cassini Division)
        prof_f = _ansa_profile(f.data, fg, toward, r_fine, body_to_pixels)
        eps = 0.0
        if ref_prof is None:
            ref_prof = prof_f
        elif prof_f is not None:
            eps = _radial_scale(ref_prof, prof_f, r_fine, opts.max_stretch)
        rs = rr * (1.0 + eps)
        p = ring_points(rs, tt, toward)
        px, py, _ = body_to_pixels(fg, p)
        px2, py2, _ = body_to_pixels(fg, ring_points(rs + dr, tt, toward))
        s = np.hypot(px2 - px, py2 - py) / dr  # px per Saturn radius, radially
        margin = 1.0 + opts.limb_margin_px / max(f.meas.eq_radius_px, 1.0)
        sun = _sun_body(f.meas, fg.body)
        inside = (px > 1) & (py > 1) & (px < fw - 2) & (py < fh - 2)
        hidden = ray_hits_spheroid(p, toward, fg.k, margin)
        shadow = ray_hits_spheroid(p, sun, fg.k, margin)  # blurred shadow edge too
        on_globe = ray_hits_spheroid(p, -toward, fg.k, margin)
        vis = inside & ~hidden & ~shadow & ~(on_globe & (rr < B_INNER))
        moons = _moon_mask(f.meas, (fh, fw), opts.moon_mask_px)
        if moons.any():
            hit = _remap(moons.astype(np.float32), px, py, (n_r, n_t)).ravel()
            vis &= hit < 0.25
        q = f.meas.fit.get("weight")
        qual = float(
            q if q is not None else (f.meas.quality if f.meas.quality is not None else 0.7)
        )
        weight = np.where(vis, qual * np.minimum((s / opts.s_ref) ** 2, 1.5), 0.0)
        src = f.data.astype(np.float32)
        vals = _remap(src, np.where(vis, px, -10.0), np.where(vis, py, -10.0), (n_r, n_t))
        vals64 = np.asarray(vals, np.float64).reshape(n_r * n_t, -1)
        gain = np.ones(channels)
        if opts.match_brightness:
            overlap = (weight > 0.05) & (wsum > 0.05)
            if overlap.sum() > 200:
                mosaic = acc[overlap] / wsum[overlap, None]
                for c in range(channels):
                    den = float(np.median(vals64[overlap, c]))
                    if den > 0:
                        gain[c] = float(np.median(mosaic[:, c])) / den
        acc += weight[:, None] * vals64 * gain
        wsum += weight
        log_frames.append(
            {
                "image": f.name or f.meas.image,
                "time": str(f.meas.time.utc.isot),
                "gain": [round(float(g), 4) for g in gain],
                "radial_stretch_pct": round(100 * eps, 2),
                "seen_pct": round(100 * float((weight > 0.01).mean()), 1),
            }
        )
    seen = wsum > opts.min_weight
    img = np.where(seen[:, None], acc / np.maximum(wsum, 1e-12)[:, None], 0.0)
    img = img.reshape(n_r, n_t, channels).astype(np.float32)
    cov = np.where(seen, wsum, 0.0).reshape(n_r, n_t).astype(np.float32)
    profile = _profile(acc.reshape(n_r, n_t, channels), wsum.reshape(n_r, n_t), r, th)
    trend, trend_coef = _trend(img, cov, profile, th, r)
    filled = _fill(img, cov, profile, trend)
    alpha = _alpha(profile, r)
    in_rings = (r >= R_INNER) & (r <= R_OUTER)
    seen_cols = cov[in_rings].sum(axis=0) > 0
    log = {
        "planet": "saturn",
        "r_min": opts.r_min,
        "r_max": opts.r_max,
        "res_r": opts.res_r,
        "res_theta": opts.res_theta,
        "theta": "ring longitude from the observer direction, prograde (+-90 = ansae)",
        "edges": EDGES,
        "frames": sorted(log_frames, key=lambda d: str(d["time"])),
        "seen_pct": round(100 * float((cov[in_rings] > 0).mean()), 1),
        "theta_seen_pct": round(100 * float(seen_cols.mean()), 1),
        "trend": [round(float(x), 4) for x in trend_coef],
        "profile": [[round(float(v), 2) for v in row] for row in profile],
        "alpha": [round(float(a), 3) for a in alpha],
    }
    return RingMap(img, cov, filled, profile, alpha, r, th, log)


def _profile(acc: Arr, wsum: Arr, r: Arr, th: Arr) -> NDArray[np.float32]:
    """Brightness per radius from the ansae (|sin theta| > 0.8: seen across, not foreshortened;
    all of the ring when the ansae hold too little), then gaps bridged along r."""
    ansa = np.abs(np.sin(np.radians(th))) > 0.8
    if wsum[:, ansa].sum() > 0.2 * wsum.sum():
        acc, wsum = acc[:, ansa], wsum[:, ansa]
    w = wsum.sum(axis=1)
    prof = acc.sum(axis=1) / np.maximum(w, 1e-12)[:, None]
    ok = w > 1e-6
    out = np.zeros_like(prof)
    if ok.sum() >= 2:
        for c in range(prof.shape[1]):
            out[:, c] = np.interp(r, r[ok], prof[ok, c], left=0.0, right=0.0)
    return out.astype(np.float32)


def _ansa_profile(
    data: NDArray[Any], fg: Any, toward: Arr, r_fine: Arr, to_pixels: Callable[..., Any]
) -> Arr | None:
    """Mean brightness across both ansae (theta 80-100 degrees either side) at radii r_fine."""
    th = np.concatenate([np.linspace(80, 100, 9), np.linspace(-100, -80, 9)])
    rg, tg = np.meshgrid(r_fine, th)
    px, py, _ = to_pixels(fg, ring_points(rg.ravel(), tg.ravel(), toward))
    h, w = data.shape[:2]
    if not ((px > 1) & (py > 1) & (px < w - 2) & (py < h - 2)).all():
        return None
    lum = data.astype(np.float32) if data.ndim == 2 else data.astype(np.float32).mean(axis=2)
    vals = _remap(lum, px, py, rg.shape)
    out: Arr = np.asarray(vals, np.float64).mean(axis=0)
    return out


def _radial_scale(ref: Arr, prof: Arr, r_fine: Arr, max_stretch: float) -> float:
    """Stretch eps for which prof(r (1 + eps)) best matches ref(r): normalised correlation of
    the radial gradients over the rings."""
    band = (r_fine >= R_INNER - 0.03) & (r_fine <= R_OUTER + 0.03)
    g_ref = np.gradient(ref)[band]
    g_ref = (g_ref - g_ref.mean()) / (g_ref.std() + 1e-12)
    best, best_eps = -np.inf, 0.0
    for eps in np.linspace(-max_stretch, max_stretch, 161):
        g = np.gradient(np.interp(r_fine * (1 + eps), r_fine, prof))[band]
        g = (g - g.mean()) / (g.std() + 1e-12)
        c = float(np.mean(g * g_ref))
        if c > best:
            best, best_eps = c, float(eps)
    return best_eps if best > 0.3 else 0.0


def _trend(
    img: NDArray[np.float32],
    cov: NDArray[np.float32],
    profile: NDArray[np.float32],
    th: Arr,
    r: Arr,
) -> tuple[Arr, Arr]:
    """Smooth brightness change around the ring (1 + Fourier terms to 2 theta), fitted to the
    seen cells relative to the profile; flat when too little of the ring was seen."""
    lum = img.mean(axis=2)
    plum = profile.mean(axis=1)[:, None]
    # only cells resolved across the ring: foreshortened ones are blurred over many radii,
    # which reads as a false brightness change toward the near and far sides
    inner = ((r > R_INNER + 0.03) & (r < R_OUTER - 0.03))[:, None]  # edges blur into the sky
    ok = inner & (_trust(cov) > 0.5) & (plum > 0.05 * max(float(plum.max()), 1e-9))
    coef = np.zeros(5)
    seen_cols = ok.any(axis=0)
    if ok.sum() > 100 and seen_cols.mean() > 0.15:
        ratio = (lum / np.maximum(plum, 1e-9))[ok]
        t = np.radians(np.broadcast_to(th[None, :], lum.shape)[ok])
        a = np.stack([np.ones_like(t), np.cos(t), np.sin(t), np.cos(2 * t), np.sin(2 * t)], axis=1)
        wts = cov[ok]
        sol, *_ = np.linalg.lstsq(a * wts[:, None], ratio * wts, rcond=None)
        coef = sol / max(float(sol[0]), 1e-9)
        coef[0] = 1.0
        if seen_cols.mean() < 0.5:  # half the ring or less: only the first harmonic
            coef[3:] = 0.0
    else:
        coef[0] = 1.0
    t = np.radians(th)
    trend = coef[0] + coef[1] * np.cos(t) + coef[2] * np.sin(t)
    trend += coef[3] * np.cos(2 * t) + coef[4] * np.sin(2 * t)
    return np.clip(trend, 0.5, 1.5), coef


def _fill(
    img: NDArray[np.float32], cov: NDArray[np.float32], profile: NDArray[np.float32], trend: Arr
) -> NDArray[np.float32]:
    model = profile[:, None, :] * trend[None, :, None]
    a = _trust(cov)[..., None]
    out: NDArray[np.float32] = (a * img + (1.0 - a) * model).astype(np.float32)
    return out


def _trust(cov: NDArray[np.float32]) -> NDArray[np.float32]:
    """How far a cell keeps its own samples (1) rather than the model (0): coverage carries the
    radial resolution squared, so foreshortened cells (blurred across many radii) fade out."""
    pos = cov[cov > 0]
    ref = float(np.percentile(pos, 90)) if pos.size else 1.0
    out: NDArray[np.float32] = np.clip(cov / max(0.5 * ref, 1e-9), 0.0, 1.0).astype(np.float32)
    return out


def _alpha(profile: NDArray[np.float32], r: Arr) -> NDArray[np.float32]:
    """Opacity per radius from the profile: brighter ring parts are denser."""
    lum = profile.mean(axis=1)
    b_ring = (r >= B_INNER) & (r <= B_INNER + 0.3)
    ref = float(np.percentile(lum[b_ring], 90)) if b_ring.any() and lum[b_ring].max() > 0 else 1.0
    a = np.clip(lum / max(ref, 1e-9), 0.0, 1.0) ** 0.8
    a = np.where((r >= R_INNER) & (r <= R_OUTER), np.maximum(a, 0.03), 0.0)
    return a.astype(np.float32)


# --- pictures -----------------------------------------------------------------------------


def to_display(
    img: NDArray[np.float32],
    gains: list[float] | None,
    white: float,
    dim: NDArray[np.float32] | None = None,
) -> NDArray[np.uint8]:
    """8-bit BGR of ring values with the map's gains and white point; ``dim`` (0..1) darkens
    cells (filled, not seen)."""
    a = img if img.ndim == 3 else img[..., None]
    if gains is not None and a.shape[-1] == len(gains):
        a = a * np.asarray(gains, np.float32)
    col = np.clip(a / max(white, 1e-9) * 255.0, 0, 255)
    if dim is not None:
        col = col * dim[..., None]
    col = np.repeat(col, 3, axis=-1) if col.shape[-1] == 1 else col[..., ::-1]
    out: NDArray[np.uint8] = np.ascontiguousarray(np.clip(np.rint(col), 0, 255).astype(np.uint8))
    return out


def seen_dim(rm: RingMap, filled_level: float = 0.7) -> NDArray[np.float32]:
    """1 where seen, ``filled_level`` where only filled, a soft step between."""
    a = _trust(rm.coverage)
    out: NDArray[np.float32] = (filled_level + (1 - filled_level) * a).astype(np.float32)
    return out


def strip_picture(
    rm: RingMap, gains: list[float] | None, white: float, grid: bool = True
) -> NDArray[np.uint8]:
    """Flat ring map: theta across (-180..180, 0 = near side), radius down; filled cells dimmed,
    ring edges and a 30-degree grid marked. Scaled to about 2 px per degree."""
    pic = to_display(rm.filled, gains, white, seen_dim(rm))
    sx = max(1, round(720 / pic.shape[1]))
    sy = max(1, round(440 / pic.shape[0]))
    pic = np.asarray(
        cv2.resize(pic, (pic.shape[1] * sx, pic.shape[0] * sy), interpolation=cv2.INTER_NEAREST),
        np.uint8,
    )
    pic = np.asarray(
        cv2.copyMakeBorder(pic, 0, 26, 46, 0, cv2.BORDER_CONSTANT, value=(46, 46, 46)), np.uint8
    )
    h = pic.shape[0] - 26
    w = pic.shape[1] - 46
    if grid:
        line = (120, 140, 150)
        for t in range(-180, 181, 30):
            x = 46 + round((t + 180) / 360 * w)
            x = min(x, pic.shape[1] - 1)
            cv2.line(pic, (x, 0), (x, h - 1), line, 1)
            label = {0: "near", 90: "+90", -90: "-90", 180: "far", -180: "far"}.get(t, str(t))
            cv2.putText(
                pic,
                label,
                (max(46, x - 12), h + 18),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.4,
                (200, 200, 200),
                1,
            )
        for name, er in EDGES.items():
            if not name.endswith(("inner", "outer")):
                continue
            y = round((er - rm.r[0]) / (rm.r[-1] - rm.r[0]) * (h - 1))
            cv2.line(pic, (46, y), (pic.shape[1] - 1, y), (90, 110, 120), 1)
        for label, er in (("C", 1.39), ("B", 1.74), ("Cas", 1.99), ("A", 2.15)):
            y = round((er - rm.r[0]) / (rm.r[-1] - rm.r[0]) * (h - 1))
            cv2.putText(pic, label, (6, y + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (200, 200, 200), 1)
    return pic


def plan_picture(
    rm: RingMap,
    gains: list[float] | None,
    white: float,
    from_south: bool,
    size: int = 900,
    globe: NDArray[np.uint8] | None = None,
) -> NDArray[np.uint8]:
    """The rings seen from above the visible pole (a disc), near side (theta 0) at the bottom,
    filled cells dimmed. ``globe``: a BGR picture of the planet seen from that pole, drawn in
    the middle (radius 1)."""
    c = (size - 1) / 2.0
    scale = c / rm.r[-1]
    ys, xs = np.mgrid[0:size, 0:size].astype(np.float64)
    dx, dy = (xs - c) / scale, (ys - c) / scale
    rad = np.hypot(dx, dy)
    # theta 0 at the bottom; prograde is counter-clockwise from the north, clockwise from the south
    ang = np.degrees(np.arctan2(dx, dy))  # 0 = down, increasing counter-clockwise on screen
    theta = (-ang if from_south else ang + 0.0) % 360.0
    theta = (theta + 180.0) % 360.0 - 180.0
    n_r, n_t = rm.coverage.shape
    row = (rad - rm.r[0]) / (rm.r[-1] - rm.r[0]) * n_r - 0.5
    col = (theta + 180.0) / 360.0 * n_t - 0.5
    disp = to_display(rm.filled, gains, white, seen_dim(rm))
    pad = np.concatenate([disp[:, -1:], disp, disp[:, :1]], axis=1)
    out = cv2.remap(
        pad, (col + 1).astype(np.float32), row.astype(np.float32), cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0),
    )  # fmt: skip
    a_ring = np.interp(rad, rm.r, rm.alpha, left=0.0, right=0.0)
    out = np.where((a_ring > 0)[..., None], out, 0).astype(np.uint8)
    if globe is not None:
        g = cv2.resize(globe, (round(2 * scale / 0.92),) * 2, interpolation=cv2.INTER_AREA)
        gh = g.shape[0]
        y0 = round(c - (gh - 1) / 2)
        sub = out[y0 : y0 + gh, y0 : y0 + gh]
        yy, xx = np.mgrid[0:gh, 0:gh] - (gh - 1) / 2.0
        mask = (g.max(axis=2) > 0) | (np.hypot(yy, xx) < scale * 0.995)
        sub[mask] = g[: sub.shape[0], : sub.shape[1]][mask[: sub.shape[0], : sub.shape[1]]]
    return np.ascontiguousarray(out)


def profile_picture(rm: RingMap, gains: list[float] | None, white: float) -> NDArray[np.uint8]:
    """Brightness (per channel) and opacity across the rings, with the ring edges."""
    w, h, m = 900, 320, 40
    pic = np.full((h, w, 3), 30, np.uint8)
    prof = rm.profile * (
        np.asarray(gains, np.float32) if gains and rm.profile.shape[1] == len(gains) else 1.0
    )
    x = m + (rm.r - rm.r[0]) / (rm.r[-1] - rm.r[0]) * (w - 2 * m)

    def poly(v: Arr, colour: tuple[int, int, int]) -> None:
        y = h - m - np.clip(v, 0, 1.1) / 1.1 * (h - 2 * m)
        pts = np.stack([x, y], axis=1).astype(np.int32)
        cv2.polylines(pic, [pts], False, colour, 1, cv2.LINE_AA)

    for _name, er in EDGES.items():
        xe = round(m + (er - rm.r[0]) / (rm.r[-1] - rm.r[0]) * (w - 2 * m))
        cv2.line(pic, (xe, m // 2), (xe, h - m), (70, 80, 85), 1)
    cols = (
        [(80, 80, 255), (80, 220, 80), (255, 140, 80)] if prof.shape[1] == 3 else [(220, 220, 220)]
    )
    for ch in range(prof.shape[1]):
        poly(
            np.asarray(prof[:, ch], np.float64) / max(white, 1e-9), cols[ch]
        )  # channels are R, G, B
    poly(rm.alpha.astype(np.float64), (89, 122, 255))
    for label, er in (("C", 1.39), ("B", 1.74), ("Cassini", 1.97), ("A", 2.15)):
        xe = round(m + (er - rm.r[0]) / (rm.r[-1] - rm.r[0]) * (w - 2 * m))
        cv2.putText(
            pic, label, (xe - 10, h - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (210, 210, 210), 1
        )
    cv2.putText(pic, "brightness (R G B) and opacity across the rings", (m, 22),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (210, 210, 210), 1)  # fmt: skip
    return pic


# --- files --------------------------------------------------------------------------------


def ring_files(map_tif: Path) -> dict[str, Path]:
    """The ring products of a map (always those of the original, unprocessed map)."""
    from derot.core.postprocess.mapmode import original_map

    orig = original_map(map_tif)
    stem = orig.name.removesuffix(".tif")
    d = orig.parent
    return {
        "seen": d / f"{stem}_rings.tif",
        "filled": d / f"{stem}_rings_filled.tif",
        "strip": d / f"{stem}_rings.png",
        "plan": d / f"{stem}_rings_plan.png",
        "profile": d / f"{stem}_rings_profile.png",
        "log": d / f"{stem}.rings.json",
        "texture": d / f"{stem}_rings_texture.png",
    }


def has_rings(map_tif: Path) -> bool:
    f = ring_files(map_tif)
    return f["filled"].exists() and f["log"].exists()


def write_ring_products(
    rm: RingMap,
    map_tif: Path,
    scale: float,
    gains: list[float] | None,
    white: float,
    globe_pole: NDArray[np.uint8] | None,
    from_south: bool,
) -> list[Path]:
    """Ring TIFFs (16-bit, same counts as the map TIFF), PNGs and the log beside the map."""
    import tifffile

    f = ring_files(map_tif)

    def u16(a: NDArray[np.float32]) -> NDArray[np.uint16]:
        out: NDArray[np.uint16] = np.clip(np.rint(a * scale), 0, 65535).astype(np.uint16)
        return out

    for key, arr in (("seen", rm.image), ("filled", rm.filled)):
        data = u16(arr if arr.shape[2] > 1 else arr[..., 0])
        tifffile.imwrite(f[key], data, photometric="rgb" if data.ndim == 3 else "minisblack")
    w = white  # ring values and the map's white point share the stacks' scale
    cv2.imwrite(str(f["strip"]), strip_picture(rm, gains, w))
    cv2.imwrite(str(f["plan"]), plan_picture(rm, gains, w, from_south, globe=globe_pole))
    cv2.imwrite(str(f["profile"]), profile_picture(rm, gains, w))
    log = dict(rm.log)
    log.update(
        {"scale": scale, "display_balance": gains, "white": white * scale, "from_south": from_south}
    )
    f["log"].write_text(json.dumps(log, indent=1, default=float))
    return [f["seen"], f["filled"], f["strip"], f["plan"], f["profile"], f["log"]]


@dataclass
class RingTexture:
    """What the globe renderer needs: filled ring values in the map TIFF's counts, opacity."""

    filled: NDArray[np.float32]  # n_r x n_theta (x C)
    alpha: NDArray[np.float32]
    r: Arr
    theta: Arr
    log: dict[str, Any]


def load_rings(map_tif: Path, filled: Path | None = None) -> RingTexture:
    """The ring map of a map; ``filled``: a processed ring map to use instead of the original
    (same grid, opacity from the original's profile)."""
    import tifffile

    f = ring_files(map_tif)
    if not has_rings(map_tif):
        raise ValueError(f"{map_tif.name}: no ring map (remake the map of a Saturn night)")
    log = json.loads(f["log"].read_text())
    if filled is not None:
        log["processed_rings"] = filled.name
    data: NDArray[np.float32] = tifffile.imread(filled or f["filled"]).astype(np.float32)
    n_r, n_t = data.shape[:2]
    opts = RingOptions(
        res_r=(log["r_max"] - log["r_min"]) / n_r, res_theta=360.0 / n_t,
        r_min=log["r_min"], r_max=log["r_max"],
    )  # fmt: skip
    r, th = ring_grid(opts)
    return RingTexture(data, np.asarray(log["alpha"], np.float32), r, th, log)


def sample_rings(rt: RingTexture, rad: Arr, theta: Arr) -> tuple[NDArray[np.float32], Arr]:
    """Ring values (N x C) and opacity at radii / ring longitudes."""
    src = rt.filled if rt.filled.ndim == 3 else rt.filled[..., None]
    n_r, n_t = src.shape[:2]
    pad = np.concatenate([src[:, -1:], src, src[:, :1]], axis=1).astype(np.float32)
    row = (rad - rt.r[0]) / (rt.r[-1] - rt.r[0]) * (n_r - 1)
    col = (theta + 180.0) / 360.0 * n_t - 0.5 + 1
    npts = len(rad)
    side = max(1, math.ceil(math.sqrt(npts)))
    padn = side * side - npts
    mx = np.concatenate([col, np.zeros(padn)]).astype(np.float32).reshape(side, side)
    my = (
        np.concatenate([np.clip(row, 0, n_r - 1), np.zeros(padn)])
        .astype(np.float32)
        .reshape(side, side)
    )
    vals = cv2.remap(pad, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    vals = np.asarray(vals, np.float32).reshape(side * side, -1)[:npts]
    a = np.interp(rad, rt.r, rt.alpha, left=0.0, right=0.0)
    return vals, a


def ring_texture_png(rt: RingTexture, out: Path, lo: float, hi: float) -> Path:
    """8-bit BGRA ring texture for the app's 3D view: theta across (-180..180, 0 = toward the
    viewer), radius down (r_min..r_max), opacity in alpha, the globe's levels."""
    a = rt.filled if rt.filled.ndim == 3 else rt.filled[..., None]
    col = np.clip((a - lo) / max(hi - lo, 1e-9) * 255.0, 0, 255)
    col = np.repeat(col, 3, axis=2) if col.shape[2] == 1 else col[..., ::-1]
    alpha = np.repeat((rt.alpha * 255.0)[:, None], col.shape[1], axis=1)[..., None]
    bgra = np.concatenate([col, alpha], axis=2)
    cv2.imwrite(str(out), np.clip(np.rint(bgra), 0, 255).astype(np.uint8))
    return out


__all__ = [
    "B_INNER",
    "EDGES",
    "RING_EXTENT",
    "R_INNER",
    "R_OUTER",
    "RingMap",
    "RingOptions",
    "RingTexture",
    "build_ring_map",
    "has_rings",
    "load_rings",
    "plan_picture",
    "ray_hits_spheroid",
    "ring_files",
    "ring_grid",
    "ring_points",
    "ring_texture_png",
    "sample_rings",
    "strip_picture",
    "write_ring_products",
]
