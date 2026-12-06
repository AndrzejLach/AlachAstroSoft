"""Automatic limb fit: find the planet's centre and equatorial radius in an image.

Pipeline
1. Luminance, normalised; coarse centre = intensity-weighted centroid of the largest bright blob.
2. Axis direction on screen (mod 180 deg): Saturn from the ring's second moments, Jupiter from
   the belts' structure tensor, else from the session or 0.
3. Limb points: along N rays from the coarse centre, the sub-pixel position of the steepest
   brightness drop (the inflection point of a blurred step edge = the true edge).
4. Exclusions: points under Saturn's rings (|y| < ring band), the terminator side for planets
   with a phase (keep +-window around the bright limb), outliers (RANSAC).
5. Fit an ellipse of KNOWN axis ratio (apparent flattening from the ephemeris) and orientation:
   in a frame rotated to the axis and stretched by 1/(1-f) the limb is a circle. RANSAC over
   3-point circles, then robust least squares (soft-L1) on the inliers.
6. Quality: inlier share, residual RMS and edge contrast -> 0..1 score; low scores are flagged.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from astropy.time import Time
from numpy.typing import NDArray
from scipy import ndimage, optimize

from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import PlanetGeometry, Site, planet_geometry
from derot.core.measure.model import Measurement

Arr = NDArray[np.float64]


class FitError(RuntimeError):
    pass


@dataclass
class FitOptions:
    mirrored: bool | None = None  # None: unknown (assumed False, flagged)
    rotation_deg: float | None = None  # celestial north CCW from image-up; None: estimate axis
    radius_px: float | None = None  # fix the reported (true-limb) equatorial radius (batch mode)
    edge_radius_px: float | None = None  # fix the radius of the edge-point circle (batch mode)
    n_rays: int = 360
    ransac_iter: int = 300
    inlier_px: float = 0.8
    phase_window_deg: float = 80.0
    edge_sigma_px: float = 1.0
    edge_model: str = "profile"  # profile: fit a blurred limb-darkened edge; inflection: raw
    seed: int = 0


@dataclass
class FitResult:
    measurement: Measurement
    points: Arr  # all edge points (x, y)
    used: NDArray[np.bool_]  # points kept after exclusions
    inliers: NDArray[np.bool_]  # inliers of the final fit (subset of used)
    diagnostics: dict[str, Any] = field(default_factory=dict)


# --- image helpers -------------------------------------------------------------------------


def luminance(data: NDArray[Any]) -> Arr:
    a = data.astype(np.float64)
    if a.ndim == 3:
        a = a.mean(axis=2)
    lo = float(np.percentile(a, 5))
    hi = float(np.percentile(a, 99.95))
    if hi <= lo:
        raise FitError("image has no contrast")
    out: Arr = np.clip((a - lo) / (hi - lo), 0, None)
    return out


def coarse_blob(lum: Arr) -> tuple[float, float, float, NDArray[np.bool_]]:
    """Centre (x, y), equivalent radius and mask of the largest bright blob."""
    sm = ndimage.gaussian_filter(lum, 2.0)
    thr = 0.5 * (float(np.median(sm)) + float(np.percentile(sm, 99.5)))
    labels, n = ndimage.label(sm > thr)
    if n == 0:
        raise FitError("no planet found")
    sizes = ndimage.sum_labels(np.ones_like(sm), labels, index=np.arange(1, n + 1))
    k = int(np.argmax(sizes)) + 1
    mask = labels == k
    w = np.where(mask, sm, 0.0)
    tot = float(w.sum())
    ys, xs = np.indices(sm.shape)
    cx, cy = float((xs * w).sum() / tot), float((ys * w).sum() / tot)
    return cx, cy, math.sqrt(float(mask.sum()) / math.pi), mask


def moments_angle(mask: NDArray[np.bool_], weights: Arr) -> tuple[float, float]:
    """Major-axis angle (deg, CCW from image-right, mod 180) and elongation of a weighted blob."""
    ys, xs = np.nonzero(mask)
    w = weights[ys, xs]
    cx, cy = np.average(xs, weights=w), np.average(ys, weights=w)
    dx, dy = xs - cx, ys - cy
    cxx, cyy = np.average(dx * dx, weights=w), np.average(dy * dy, weights=w)
    cxy = np.average(dx * dy, weights=w)
    ang = -0.5 * math.degrees(math.atan2(2 * cxy, cxx - cyy))  # y down -> negate for CCW
    tr, det = cxx + cyy, cxx * cyy - cxy * cxy
    disc = math.sqrt(max(tr * tr / 4 - det, 0))
    l1, l2 = tr / 2 + disc, max(tr / 2 - disc, 1e-9)
    return ang, math.sqrt(l1 / l2)


def belt_axis_angle(lum: Arr, cx: float, cy: float, r: float) -> float:
    """Jupiter: belts run along the equator, so brightness gradients inside the disc point
    along the axis. Returns the axis angle (deg CCW from image-up, mod 180)."""
    sm = ndimage.gaussian_filter(lum, max(1.0, r / 60))
    gy, gx = np.gradient(sm)
    ys, xs = np.indices(lum.shape)
    inner = (xs - cx) ** 2 + (ys - cy) ** 2 < (0.6 * r) ** 2
    jxx, jyy, jxy = (gx * gx)[inner].sum(), (gy * gy)[inner].sum(), (gx * gy)[inner].sum()
    # dominant gradient direction (image coords, y down)
    theta = 0.5 * math.atan2(2 * jxy, jxx - jyy)
    gdir_ccw_from_right = -math.degrees(theta)
    return math.remainder(gdir_ccw_from_right - 90.0, 180.0)


def edge_points(
    lum: Arr,
    cx: float,
    cy: float,
    r0: float,
    n_rays: int,
    sigma: float,
    r_min: float = 0.3,
    r_max: float = 1.6,
) -> Arr:
    sm = ndimage.gaussian_filter(lum, sigma)
    step = 0.25
    radii = np.arange(r_min * r0, r_max * r0, step)
    ang = np.linspace(0, 2 * math.pi, n_rays, endpoint=False)
    xs = cx + np.outer(np.cos(ang), radii)
    ys = cy - np.outer(np.sin(ang), radii)
    prof = ndimage.map_coordinates(sm, [ys.ravel(), xs.ravel()], order=1, mode="nearest")
    prof = prof.reshape(n_rays, radii.size)
    d = np.gradient(prof, step, axis=1)
    i = np.argmin(d, axis=1)
    i = np.clip(i, 1, radii.size - 2)
    rows = np.arange(n_rays)
    y0, y1, y2 = d[rows, i - 1], d[rows, i], d[rows, i + 1]
    den = y0 - 2 * y1 + y2
    off = np.where(np.abs(den) > 1e-12, 0.5 * (y0 - y2) / den, 0.0)
    rr = radii[i] + np.clip(off, -1, 1) * step
    pts: Arr = np.stack([cx + np.cos(ang) * rr, cy - np.sin(ang) * rr, -y1], axis=1)
    return pts  # x, y, edge strength


# --- circle fitting in the axis-aligned, stretched frame ----------------------------------


def _to_frame(pts: Arr, cx: float, cy: float, axis_deg: float, k: float) -> Arr:
    """Rotate so the planet's axis points up and stretch the axis by 1/k (limb -> circle)."""
    a = math.radians(axis_deg)
    dx, dy = pts[:, 0] - cx, -(pts[:, 1] - cy)  # screen-up positive
    # rotate by -a: axis (-sin a, cos a) -> (0, 1)
    u = dx * math.cos(a) + dy * math.sin(a)
    v = -dx * math.sin(a) + dy * math.cos(a)
    out: Arr = np.stack([u, v / k], axis=1)
    return out


def _from_frame(
    u: float, v: float, cx: float, cy: float, axis_deg: float, k: float
) -> tuple[float, float]:
    a = math.radians(axis_deg)
    v = v * k
    dx = u * math.cos(a) - v * math.sin(a)
    dy = u * math.sin(a) + v * math.cos(a)
    return cx + dx, cy - dy


def _circle3(p: Arr) -> tuple[float, float, float] | None:
    (x1, y1), (x2, y2), (x3, y3) = p
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-9:
        return None
    s1, s2, s3 = x1 * x1 + y1 * y1, x2 * x2 + y2 * y2, x3 * x3 + y3 * y3
    ux = (s1 * (y2 - y3) + s2 * (y3 - y1) + s3 * (y1 - y2)) / d
    uy = (s1 * (x3 - x2) + s2 * (x1 - x3) + s3 * (x2 - x1)) / d
    return ux, uy, math.hypot(x1 - ux, y1 - uy)


def _centres2(p: Arr, r: float) -> list[tuple[float, float, float]]:
    (x1, y1), (x2, y2) = p
    dx, dy = x2 - x1, y2 - y1
    d = math.hypot(dx, dy)
    if d < 1e-6 or d > 2 * r:
        return []
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    hgt = math.sqrt(max(r * r - d * d / 4, 0.0))
    ox, oy = -dy / d * hgt, dx / d * hgt
    return [(mx + ox, my + oy, r), (mx - ox, my - oy, r)]


def fit_circle(
    q: Arr, radius: float | None, iters: int, thr: float, rng: np.random.Generator, r_guess: float
) -> tuple[float, float, float, NDArray[np.bool_]]:
    n = len(q)
    if n < 8:
        raise FitError("too few limb points")
    best: tuple[int, tuple[float, float, float]] | None = None
    for _ in range(iters):
        if radius is None:
            c = _circle3(q[rng.choice(n, 3, replace=False)])
            cands = [] if c is None else [c]
        else:  # known radius: two points give (up to) two centres
            cands = _centres2(q[rng.choice(n, 2, replace=False)], radius)
        for ux, uy, r in cands:
            if not (0.5 * r_guess < r < 1.6 * r_guess):
                continue
            res = np.abs(np.hypot(q[:, 0] - ux, q[:, 1] - uy) - r)
            cnt = int((res < thr).sum())
            if best is None or cnt > best[0]:
                best = (cnt, (ux, uy, r))
    if best is None:
        raise FitError("RANSAC found no circle")
    ux, uy, r = best[1]
    inl = np.abs(np.hypot(q[:, 0] - ux, q[:, 1] - uy) - r) < thr * 2
    qi = q[inl]

    def resid(p: Arr) -> Arr:
        rr = radius if radius is not None else p[2]
        out: Arr = np.hypot(qi[:, 0] - p[0], qi[:, 1] - p[1]) - rr
        return out

    p0 = np.array([ux, uy] + ([] if radius is not None else [r]))
    sol = optimize.least_squares(resid, p0, loss="soft_l1", f_scale=thr / 2)
    ux, uy = float(sol.x[0]), float(sol.x[1])
    r = float(radius if radius is not None else sol.x[2])
    final = np.abs(np.hypot(q[:, 0] - ux, q[:, 1] - uy) - r) < thr
    return ux, uy, r, final


def _edge_model(rho: Arr, r: float, sigma: float, k_ld: float, i0: float, bg: float) -> Arr:
    """1-D radial profile of a limb-darkened disc edge blurred by a Gaussian (sigma px)."""
    step = 0.05
    half = 4 * max(sigma, 0.3)
    grid = np.arange(rho.min() - half - 1, rho.max() + half + 1, step)
    mu = np.sqrt(np.clip(1 - (grid / r) ** 2, 0, 1))
    disc = np.where(grid < r, mu**k_ld, 0.0)
    kx = np.arange(-half, half + step, step)
    kern = np.exp(-0.5 * (kx / max(sigma, 0.3)) ** 2)
    kern /= kern.sum()
    blurred = np.convolve(disc, kern, mode="same")
    out: Arr = bg + i0 * np.interp(rho, grid, blurred)
    return out


def refine_radius_profile(
    lum: Arr, cx: float, cy: float, axis: float, k: float, r0: float, angles: Arr
) -> dict[str, float] | None:
    """Fit the edge model to brightness sampled along the given directions (circle frame).
    Returns the unbiased equatorial radius plus the fitted seeing and limb darkening."""
    if len(angles) < 20:
        return None
    if len(angles) > 120:  # plenty for a 5-parameter fit, keeps the multi-start fast
        angles = angles[np.linspace(0, len(angles) - 1, 120).astype(int)]
    rho = np.arange(0.45 * r0, 1.25 * r0, 0.25)
    uu = np.outer(np.cos(angles), rho)
    vv = np.outer(np.sin(angles), rho)
    a = math.radians(axis)
    v = vv * k
    dx = uu * math.cos(a) - v * math.sin(a)
    dy = uu * math.sin(a) + v * math.cos(a)
    vals = ndimage.map_coordinates(
        lum, [(cy - dy).ravel(), (cx + dx).ravel()], order=1, mode="nearest"
    ).reshape(uu.shape)
    # normalise each ray by its own plateau so bands and phase shading do not bias the fit
    plateau = np.median(vals[:, : max(3, len(rho) // 6)], axis=1, keepdims=True)
    ok = plateau[:, 0] > 0.05
    if ok.sum() < 20:
        return None
    norm = (vals[ok] / plateau[ok]).ravel()
    rr = np.tile(rho, int(ok.sum()))

    def resid(p: Arr) -> Arr:
        out: Arr = _edge_model(rr, p[0], p[1], p[2], p[3], p[4]) - norm
        return out

    lo = [0.85 * r0, 0.2, 0.0, 0.3, -0.2]
    hi = [1.15 * r0, 8.0, 2.0, 5.0, 0.5]
    best = None
    # blur and limb darkening trade off against each other: start from several corners
    for sig0 in (0.8, 1.8, 3.0, 4.5):
        for k0 in (0.25, 0.8):
            p0 = np.array([r0 + 0.5 * sig0, sig0, k0, 1.3, 0.0])
            try:
                cand = optimize.least_squares(
                    resid, p0, bounds=(lo, hi), loss="soft_l1", f_scale=0.1, max_nfev=200
                )
            except ValueError:
                continue
            if best is None or cand.cost < best.cost:
                best = cand
    if best is None:
        return None
    sol = best
    return {"radius": float(sol.x[0]), "sigma": float(sol.x[1]), "k_ld": float(sol.x[2])}


# --- main entry ----------------------------------------------------------------------------


def axis_angle_from_rotation(rotation_deg: float, mirrored: bool, p_deg: float) -> float:
    return rotation_deg - p_deg if mirrored else rotation_deg + p_deg


def rotation_from_axis(axis_deg: float, mirrored: bool, p_deg: float) -> float:
    return axis_deg + p_deg if mirrored else axis_deg - p_deg


def fit_limb(
    data: NDArray[Any],
    planet: Planet,
    time: Time,
    time_source: str = "",
    site: Site | None = None,
    opts: FitOptions | None = None,
    geometry: PlanetGeometry | None = None,
) -> FitResult:
    opts = opts or FitOptions()
    g = geometry or planet_geometry(planet, time, site)
    k = 1.0 - g.apparent_flattening
    lum = luminance(data)
    cx, cy, r_blob, mask = coarse_blob(lum)
    diag: dict[str, Any] = {"coarse": (cx, cy, r_blob)}

    mirrored = bool(opts.mirrored) if opts.mirrored is not None else False
    ring_b = g.de_centric_deg if planet is Planet.SATURN else None

    # --- axis direction on screen (mod 180) ---
    if opts.rotation_deg is not None:
        axis = axis_angle_from_rotation(opts.rotation_deg, mirrored, g.pole_pa_deg)
        axis_src = "given"
    elif planet is Planet.SATURN:
        ang, elong = moments_angle(mask, ndimage.gaussian_filter(lum, 2.0))
        if elong >= 1.3:
            axis = math.remainder(ang, 180.0)  # ring line (CCW from right) == axis (CCW from up)
            axis_src = f"rings (elongation {elong:.2f})"
        else:  # rings nearly edge-on or faint: use the belts like Jupiter
            axis = belt_axis_angle(lum, cx, cy, r_blob / 1.3)
            axis_src = "belts"
    elif planet is Planet.JUPITER:
        axis = belt_axis_angle(lum, cx, cy, r_blob)
        axis_src = "belts"
    else:
        axis = axis_angle_from_rotation(0.0, mirrored, g.pole_pa_deg)
        axis_src = "assumed"
    diag["axis_source"] = axis_src

    # --- coarse radius: for Saturn the blob includes the rings ---
    sigma_e = max(opts.edge_sigma_px, r_blob / 70.0)  # smooth in proportion to the disc size
    pts = edge_points(
        lum, cx, cy, r_blob, opts.n_rays, sigma_e, r_max=1.6 if ring_b is None else 3.0
    )
    q0 = _to_frame(pts, cx, cy, axis, k)
    rad0 = np.hypot(q0[:, 0], q0[:, 1])
    used = np.ones(len(pts), dtype=bool)
    if ring_b is not None:
        sb = abs(math.sin(math.radians(ring_b)))
        r_est = float(np.percentile(rad0, 25))  # most rays off the rings hit the globe
        band = (2.30 * sb + 0.10) * r_est
        used &= np.abs(q0[:, 1] * k) > band
        r_est = float(np.median(rad0[used])) if used.sum() > 20 else r_est
        pts = edge_points(lum, cx, cy, r_est, opts.n_rays, sigma_e, r_max=1.35)
        q0 = _to_frame(pts, cx, cy, axis, k)
        used = np.abs(q0[:, 1] * k) > band
        r_guess = r_est
    else:
        r_guess = float(np.median(rad0))

    round_orient: tuple[bool, float, float] | None = None
    # --- phase: drop the dark side only where the terminator really moves the edge ---
    defect_px = r_guess * (1.0 - math.cos(math.radians(g.phase_angle_deg)))
    diag["terminator_offset_px"] = defect_px
    if defect_px > 1.0:
        ang_pts = np.arctan2(-(pts[:, 1] - cy), pts[:, 0] - cx)
        strength = np.clip(pts[:, 2], 0, None)
        win = math.radians(opts.phase_window_deg)

        def side_score(c: float) -> float:
            return float(strength[np.abs(np.angle(np.exp(1j * (ang_pts - c)))) < win].sum())

        def bright_dir(rotation: float, mir: bool) -> float:
            m_tmp = _measurement(planet, time, time_source, g, cx, cy, r_guess, rotation, mir)
            bx, by = m_tmp.sky_to_image(
                math.sin(math.radians(g.bright_limb_pa_deg)),
                math.cos(math.radians(g.bright_limb_pa_deg)),
                1.0,
            )
            return math.atan2(-(by - cy), bx - cx)

        if opts.mirrored is not None and opts.rotation_deg is not None:
            bdir = bright_dir(opts.rotation_deg, mirrored)
            diag["bright_limb"] = "ephemeris"
        elif axis_src != "assumed":
            # axis known mod 180 (rings/belts): only 2 (or 4 with unknown mirror) candidates
            mirrors = [mirrored] if opts.mirrored is not None else [False, True]
            cands = [
                bright_dir(rotation_from_axis(axis + flip, mi, g.pole_pa_deg), mi)
                for mi in mirrors
                for flip in (0.0, 180.0)
            ]
            # the sunlit side is brighter just inside the limb than the terminator side;
            # sample around a quick all-points circle (terminator bias ~1 px is fine here)
            sm_l = ndimage.gaussian_filter(lum, 2.0)
            try:
                u0, v0, rq, _ = fit_circle(
                    _to_frame(pts[used], cx, cy, axis, k),
                    None,
                    150,
                    max(1.0, 0.01 * r_guess),
                    np.random.default_rng(2),
                    r_guess,
                )
                qx, qy = _from_frame(u0, v0, cx, cy, axis, k)
            except FitError:
                qx, qy, rq = cx, cy, r_guess

            def lit_score(c: float) -> float:
                aa = c + np.radians(np.linspace(-30, 30, 25))
                rr_ = np.linspace(0.88, 0.97, 4) * rq
                xs_ = qx + np.outer(np.cos(aa), rr_)
                ys_ = qy - np.outer(np.sin(aa), rr_)
                v = ndimage.map_coordinates(sm_l, [ys_.ravel(), xs_.ravel()], order=1)
                return float(np.mean(v))

            scores = [lit_score(c) for c in cands]
            best_i = int(np.argmax(scores))
            bdir = cands[best_i]
            diag["bright_limb"] = "ephemeris+brightness"
            # which half-turn of the axis (and mirror) the sunlit side implies: batch mode votes
            flips = [(mi, flip) for mi in mirrors for flip in (0.0, 180.0)]
            diag["sunlit_half_turn"] = {
                "mirrored": flips[best_i][0],
                "flip": flips[best_i][1],
                "rotation_deg": rotation_from_axis(
                    axis + flips[best_i][1], flips[best_i][0], g.pole_pa_deg
                ),
                "margin": float(max(scores) - sorted(scores)[-2]),
            }
        else:  # the limb is a sharp edge, the terminator a soft one: pick the sharpest side
            cands_a = np.radians(np.arange(0, 360, 1))
            bdir = float(max(cands_a, key=side_score))
            diag["bright_limb"] = "image"
            # a round planet (no rings or belts to give the axis): the sunlit limb alone fixes the
            # rotation for a given mirror state (a mirror about the Sun line keeps the bright limb
            # where it is, so the mirror state is derot.toml's or assumed unmirrored); batch votes
            mi = bool(mirrored) if opts.mirrored is not None else False
            b0, b90 = bright_dir(0.0, mi), bright_dir(90.0, mi)
            sense = 1.0 if math.remainder(b90 - b0, 2 * math.pi) > 0 else -1.0
            rot = math.degrees(sense * math.remainder(bdir - b0, 2 * math.pi)) % 360.0
            lit, dark = side_score(bdir), side_score(bdir + math.pi)
            round_orient = (mi, b0, sense)
            diag["sunlit_half_turn"] = {
                "mirrored": mi,
                "flip": 0.0,
                "rotation_deg": rot,
                "margin": float((lit - dark) / max(lit + dark, 1e-9)),
                "mirror_assumed": opts.mirrored is None,
            }
        ang_pts = np.arctan2(-(pts[:, 1] - cy), pts[:, 0] - cx)
        dang = np.abs(np.angle(np.exp(1j * (ang_pts - bdir))))
        used &= dang < math.radians(opts.phase_window_deg)

    # --- robust fit in the circle frame ---
    q = _to_frame(pts[used], cx, cy, axis, k)
    rng = np.random.default_rng(opts.seed)
    thr = max(opts.inlier_px, 0.008 * r_guess)  # pixel noise grows with image scale
    ux, uy, r, inl_used = fit_circle(q, opts.edge_radius_px, opts.ransac_iter, thr, rng, r_guess)
    fx, fy = _from_frame(ux, uy, cx, cy, axis, k)
    r_edge = r
    if round_orient is not None:
        # the light's centre of mass leans from the disc centre toward the Sun (on the Sun
        # line by symmetry): a finer bright-limb direction than the sharpest-edge search
        _, b0_, sense_ = round_orient
        yy, xx = np.mgrid[0 : lum.shape[0], 0 : lum.shape[1]]
        inside = np.hypot(xx - fx, yy - fy) < 1.1 * r
        bg = float(np.median(lum[~inside])) if (~inside).any() else 0.0
        w = np.clip(lum - bg, 0, None) * inside
        if w.sum() > 0:
            mx, my = float((w * xx).sum() / w.sum()), float((w * yy).sum() / w.sum())
            if math.hypot(mx - fx, my - fy) > 0.02 * r:
                bdir_c = math.atan2(-(my - fy), mx - fx)
                rot_c = math.degrees(sense_ * math.remainder(bdir_c - b0_, 2 * math.pi)) % 360.0
                diag["sunlit_half_turn"]["rotation_deg"] = rot_c
    if opts.radius_px is not None:
        r = opts.radius_px
    elif opts.edge_model == "profile":
        ang_in = np.arctan2(q[inl_used, 1] - uy, q[inl_used, 0] - ux)
        prof = refine_radius_profile(lum, fx, fy, axis, k, r, ang_in)
        if prof is not None:
            r = prof["radius"]
            diag.update(seeing_sigma_px=prof["sigma"], limb_darkening=prof["k_ld"])
    diag["edge_radius_px"] = r_edge
    inliers = np.zeros(len(pts), dtype=bool)
    inliers[np.flatnonzero(used)[inl_used]] = True

    # residuals of the edge points against the EDGE circle (not the true-limb radius)
    resid = np.hypot(q[inl_used, 0] - ux, q[inl_used, 1] - uy) - r_edge
    rms = float(np.sqrt(np.mean(resid**2))) if inl_used.any() else float("inf")
    share = float(inl_used.sum()) / max(1, int(used.sum()))
    coverage = float(inl_used.sum()) / opts.n_rays
    contrast = float(np.median(pts[inliers, 2])) * r if inliers.any() else 0.0
    # centre uncertainty ~ rms / sqrt(n), inflated when only an arc of the limb is usable
    n_in = max(1, int(inl_used.sum()))
    centre_sigma = rms / math.sqrt(n_in) * math.sqrt(2.0) / min(1.0, coverage / 0.5)
    quality = float(
        np.clip(share, 0, 1)
        * math.exp(-centre_sigma / 0.3)
        * min(1.0, contrast / 0.5)
        * min(1.0, coverage / 0.3)
    )
    diag.update(
        rms_px=rms,
        inlier_share=share,
        coverage=coverage,
        edge_contrast=contrast,
        centre_sigma_px=centre_sigma,
    )

    rotation = (
        opts.rotation_deg
        if opts.rotation_deg is not None
        else rotation_from_axis(axis, mirrored, g.pole_pa_deg)
    )
    m = _measurement(planet, time, time_source, g, fx, fy, r, rotation, mirrored)
    m.quality = round(quality, 3)
    m.needs_review = quality < 0.4 or coverage < 0.25
    m.image_size = (int(data.shape[1]), int(data.shape[0]))
    m.fit = {
        "axis_source": axis_src,
        "orientation_known": opts.mirrored is not None
        and (opts.rotation_deg is not None or axis_src.startswith("rings") or axis_src == "belts"),
        "mirror_known": opts.mirrored is not None,
        **{
            k2: (round(v, 4) if isinstance(v, float) else v)
            for k2, v in diag.items()
            if k2 not in ("coarse",)
        },
        "radius_fixed": opts.radius_px is not None or opts.edge_radius_px is not None,
        "points_used": int(used.sum()),
        "inliers": int(inliers.sum()),
    }
    return FitResult(m, pts[:, :2], used, inliers, diag)


def _measurement(
    planet: Planet,
    time: Time,
    time_source: str,
    g: PlanetGeometry,
    cx: float,
    cy: float,
    r: float,
    rotation: float,
    mirrored: bool,
) -> Measurement:
    return Measurement(
        target=planet,
        time=time,
        time_source=time_source,
        center_x=cx,
        center_y=cy,
        eq_radius_px=r,
        rotation_deg=math.remainder(rotation, 360.0),
        mirrored=mirrored,
        apparent_flattening=g.apparent_flattening,
        pole_pa_deg=g.pole_pa_deg,
        ephemeris={
            "cm": {kk: round(v, 3) for kk, v in g.cm_deg.items()},
            "de": round(g.de_centric_deg, 4),
            "ds": round(g.ds_centric_deg, 4),
            "eq_diameter_arcsec": round(g.eq_diameter_arcsec, 4),
            "phase_deg": round(g.phase_angle_deg, 3),
            "bright_limb_pa_deg": round(g.bright_limb_pa_deg, 2),
        },
    )
