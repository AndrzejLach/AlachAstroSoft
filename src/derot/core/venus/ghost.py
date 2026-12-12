"""The IR ghost in UV images of Venus, and its removal (docs/design/venus-uvir.md).

A UV filter that leaks near-IR lets a second, IR image of the planet through. Atmospheric
dispersion puts it beside the UV image (toward the horizon, further out as the planet sinks),
so the stack shows the planet plus a dimmer, shifted copy.

With an IR stack of the night (the usual case: the filters alternate), the UV stack is fitted as
two copies of that IR stack, the planet and the ghost, plus a wider halo of the planet's own and
the sky:

    seen = b + a0 G_s0(T(x - p)) + h G_sh(T(x - p)) + a1 G_s1(T(x - p - d))

so the ghost's shape, phase and halo come from real IR light and nothing is assumed about the
light beside the disc. Without one, the ghost is a shifted copy of the UV image itself and the
fit asks for the light beside the disc to be round (seeing halo) once it is gone: rougher, the
fall-back. A fit that does not at least halve the ghost's light is refused and the image left as
it was. Only the ghost (a1 term) is subtracted.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray
from scipy import ndimage, optimize

F32 = NDArray[np.float32]
DEGHOST_DIR = "deghost"
DEGHOST_LOG = "deghost.json"
DEGHOST_VERSION = 1
OFF_DISC = 1.02  # light beyond this many radii counts as "beside the disc" (the round
# fall-off of the limb is in the halo term, so the fit may start right at the limb)
MIN_GAIN = 0.5  # the fit must leave at most this share of the light beside the disc
FIT_OUTSIDE = 3.0  # px: the planet's outline (the IR stack at the planet) widened by this blur
PLANET_EDGE = 0.02  # ... and left out of the ghost fit down to this share of its brightness


@dataclass
class Disc:
    cy: float
    cx: float
    r: float
    peak: float


@dataclass
class GhostFit:
    """One stack's ghost: offset (px, image axes, y down), strength relative to the template,
    blur (px), the light beside the disc before and after (share of the disc's mean)."""

    dx: float = 0.0
    dy: float = 0.0
    amp: float = 0.0
    sigma: float = 0.0
    background: float = 0.0
    before: float = 0.0
    after: float = 0.0
    template: str = "self"
    ok: bool = False
    note: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def offset(self) -> float:
        return math.hypot(self.dx, self.dy)


def _mono(img: NDArray[Any]) -> F32:
    a = np.asarray(img, np.float32)
    return a.mean(axis=2).astype(np.float32) if a.ndim == 3 else a


def find_disc(img: NDArray[Any]) -> Disc:
    """The planet's own disc: centre from the bright core (above 80 % of the peak) around the
    brightest pixel, which the dimmer ghost does not reach; radius from the blob above 60 %,
    stretched to the half-light limb. On a ghosted image the radius can come out a little large;
    the fit finds the disc again on the cleaned image."""
    a = cv2.GaussianBlur(_mono(img), (0, 0), 1.0)
    a = a - float(np.percentile(a, 5))
    # where: the brightest spot of a strongly blurred copy, away from the frame's edges (stacks
    # often carry saturated pixels there); then the brightest pixel near it
    e = max(3, int(0.03 * min(a.shape)))
    inside = np.zeros(a.shape, bool)
    inside[e:-e, e:-e] = True
    wide = cv2.GaussianBlur(a, (0, 0), max(3.0, 0.02 * min(a.shape)))
    wy, wx = np.unravel_index(int(np.argmax(np.where(inside, wide, -np.inf))), a.shape)
    near = np.zeros(a.shape, bool)
    k = max(4, int(0.05 * min(a.shape)))
    near[max(wy - k, 0) : wy + k + 1, max(wx - k, 0) : wx + k + 1] = True
    near &= inside
    iy, ix = np.unravel_index(int(np.argmax(np.where(near, a, -np.inf))), a.shape)
    peak = float(a[iy, ix])
    if peak <= 0:
        return Disc(a.shape[0] / 2, a.shape[1] / 2, 1.0, 0.0)
    _, core = cv2.connectedComponents((a > 0.8 * peak).astype(np.uint8))
    ys, xs = np.nonzero(core == core[iy, ix])
    w = a[ys, xs]
    cy, cx = float(np.average(ys, weights=w)), float(np.average(xs, weights=w))
    _, blob = cv2.connectedComponents((a > 0.6 * peak).astype(np.uint8))
    r = math.sqrt(float((blob == blob[iy, ix]).sum()) / math.pi) * 1.12
    return Disc(cy, cx, max(r, 1.0), peak)


def _radius_map(shape: tuple[int, ...], d: Disc) -> F32:
    yy, xx = np.mgrid[0 : shape[0], 0 : shape[1]].astype(np.float32)
    out: F32 = np.hypot(yy - d.cy, xx - d.cx).astype(np.float32)
    return out


def ghost_score(img: NDArray[Any]) -> float:
    """Light beside the disc in its strongest direction (24 sectors, 1.25-2.6 radii), minus the
    sectors' median, as a share of the disc's peak: a ghost makes one direction bright, the
    seeing halo of a clean image is round. Separates UV from IR stacks within a night."""
    a = cv2.GaussianBlur(_mono(img), (0, 0), 1.0)
    a = a - float(np.percentile(a, 5))
    d = find_disc(img)
    if d.peak <= 0:
        return 0.0
    yy, xx = np.mgrid[0 : a.shape[0], 0 : a.shape[1]]
    r = np.hypot(yy - d.cy, xx - d.cx)
    th = np.arctan2(yy - d.cy, xx - d.cx)
    ring = (r > 1.25 * d.r) & (r < 2.6 * d.r)
    if ring.sum() < 48:
        return 0.0
    bins = ((th[ring] + np.pi) / (2 * np.pi) * 24).astype(int) % 24
    prof = np.bincount(bins, a[ring], 24) / np.maximum(np.bincount(bins, None, 24), 1)
    return float((prof.max() - np.median(prof)) / d.peak)


def _soft_disc(shape: tuple[int, ...], d: Disc, inner: float = 1.06, outer: float = 1.2) -> F32:
    r = _radius_map(shape, d)
    out: F32 = np.clip((outer * d.r - r) / ((outer - inner) * d.r), 0.0, 1.0).astype(np.float32)
    return out


def _halo(x: F32, r: F32, beside: NDArray[np.bool_]) -> F32:
    """The round part of the light beside the disc (seeing halo + sky): the median at each
    radius. The ghost fills only some directions at a radius, so the median passes it by."""
    ri = r.astype(np.int32)
    sel = ri[beside]
    vals = x[beside]
    order = np.argsort(sel, kind="stable")
    sel, vals = sel[order], vals[order]
    edges = np.flatnonzero(np.diff(sel)) + 1
    radii = np.split(sel, edges)
    groups = np.split(vals, edges)
    rr = np.array([g[0] for g in radii], np.float32)
    med = np.array([np.median(g) for g in groups], np.float32)
    out: F32 = np.interp(r, rr, med).astype(np.float32) if rr.size else np.zeros_like(x)
    return out


def _model(t: NDArray[Any], dx: float, dy: float, amp: float, sigma: float) -> F32:
    """The ghost: the template shifted (sub-pixel), blurred and scaled. Computed in float64 so
    the solver's small steps change it."""
    g = ndimage.shift(np.asarray(t, np.float64), (dy, dx), order=3, mode="constant", cval=0.0)
    if sigma > 0.05:
        g = ndimage.gaussian_filter(g, sigma, mode="constant", truncate=4.0)
    out: F32 = (amp * g).astype(np.float32)
    return out


def _first_guess(off: F32, t: F32, d: Disc) -> tuple[float, float]:
    """Displacement that best lines the template up with the light beside the disc."""
    h, w = off.shape
    fa = np.fft.rfft2(off, s=(2 * h, 2 * w))
    fb = np.fft.rfft2(t, s=(2 * h, 2 * w))
    cc = np.fft.irfft2(fa * np.conj(fb), s=(2 * h, 2 * w))
    cc = np.roll(np.roll(cc, h, axis=0), w, axis=1)  # zero shift at (h, w)
    yy, xx = np.mgrid[0 : 2 * h, 0 : 2 * w]
    dist = np.hypot(yy - h, xx - w)
    cc[(dist < 0.3 * d.r) | (dist > 4.0 * d.r)] = -np.inf
    iy, ix = np.unravel_index(int(np.argmax(cc)), cc.shape)
    return float(ix - w), float(iy - h)


def _clean(a: F32, p: NDArray[np.float64] | list[float]) -> F32:
    """The image without its own ghost for p = (dx, dy, amp, sigma): seen = U + G(U), solved as
    U = seen - G(seen) + G(G(seen)) - ... (the terms shrink by amp each time)."""
    dx, dy, amp, sigma = (float(v) for v in p)
    u = a.astype(np.float64)
    term = a.astype(np.float64)
    for _ in range(3):
        term = -_model(term, dx, dy, amp, sigma).astype(np.float64)
        u = u + term
    res: F32 = u.astype(np.float32)
    return res


def _xcorr_peak(img: F32, t: F32, exclude: tuple[float, float] | None = None,
                rmin: float = 0.0) -> tuple[float, float]:  # fmt: skip
    """Shift of ``t`` that best lines it up with ``img`` (whole pixels); with ``exclude`` = a
    shift already used, shifts closer than ``rmin`` to it are skipped."""
    h, w = img.shape
    fa = np.fft.rfft2(img, s=(2 * h, 2 * w))
    fb = np.fft.rfft2(t, s=(2 * h, 2 * w))
    cc = np.fft.irfft2(fa * np.conj(fb), s=(2 * h, 2 * w))
    cc = np.roll(np.roll(cc, h, axis=0), w, axis=1)
    if exclude is not None:
        yy, xx = np.mgrid[0 : 2 * h, 0 : 2 * w]
        cc[np.hypot(yy - h - exclude[1], xx - w - exclude[0]) < rmin] = -np.inf
    iy, ix = np.unravel_index(int(np.argmax(cc)), cc.shape)
    return float(ix - w), float(iy - h)


def _fit_with_ir(
    a: F32, ir: NDArray[Any], fit: GhostFit, signed: bool = False, outside_only: bool = True
) -> GhostFit:
    """Two copies of the IR stack: the planet itself (stands in for the UV disc's outline and
    halo; same phase, same scale) and the ghost. seen = b + a0 G_s0(T(x - p0)) + a1 G_s1(T(x - p0
    - d)). No assumption about the shape of the light beside the disc."""
    t = _mono(ir)
    t = t - float(np.percentile(t, 5))
    e = max(3, int(0.03 * min(t.shape)))  # stacks often carry hot pixels on their edges
    t[:e] = t[-e:] = 0.0
    t[:, :e] = t[:, -e:] = 0.0
    t = (np.clip(t, 0.0, None) / max(find_disc(t).peak, 1e-9)).astype(np.float32)
    if t.shape != a.shape:  # same scale, other crop: pad or cut around the IR disc
        td = find_disc(t)
        m = np.array([[1, 0, a.shape[1] / 2 - td.cx], [0, 1, a.shape[0] / 2 - td.cy]], np.float32)
        t = np.asarray(
            cv2.warpAffine(t, m, (a.shape[1], a.shape[0]), flags=cv2.INTER_LINEAR, borderValue=0.0),
            np.float32,
        )
    peak = max(find_disc(a).peak, 1e-9)
    an = (a / peak).astype(np.float32)
    h, w = a.shape
    e = max(3, int(0.02 * min(h, w)))
    p0 = _xcorr_peak(an, t)
    d = find_disc(t)
    main = _model(t, p0[0], p0[1], 1.0, 0.0)
    a0 = float(np.sum(main * an) / max(float(np.sum(main * main)), 1e-9))
    rest = (an - a0 * main).astype(np.float32)
    g = _xcorr_peak(np.clip(rest, 0, None).astype(np.float32), t, exclude=(p0[0], p0[1]),
                    rmin=0.3 * d.r)  # fmt: skip
    d0 = (g[0] - p0[0], g[1] - p0[1])
    ghost0 = _model(t, g[0], g[1], 1.0, 0.0)
    a1 = float(np.sum(ghost0 * rest) / max(float(np.sum(ghost0 * ghost0)), 1e-9))
    weight = np.ones_like(an)
    weight[:e] = weight[-e:] = 0.0
    weight[:, :e] = weight[:, -e:] = 0.0
    inner = main > 0.6 * float(main.max())
    # the ghost is fitted beside the planet only: inside it (and its blurred limb) UV and IR
    # differ for real (markings, a softer UV terminator), and letting the planet steer the
    # ghost over-subtracted a crescent beside the limb (2026-06-19). Telling UV from IR
    # (``outside_only=False``) keeps the planet at a lower weight: a ghost lying on the disc
    # is evidence there, not a removal to get right
    beside = weight.copy()
    weight[inner] = 0.3
    if outside_only:  # the planet copy is placed with the whole image, then held
        planet = cv2.GaussianBlur(main, (0, 0), FIT_OUTSIDE)
        beside[planet > PLANET_EDGE * float(planet.max())] = 0.0
    sw = np.sqrt(weight)

    def parts(q: NDArray[np.float64]) -> tuple[F32, F32]:
        # the UV planet: IR outline + a wider halo of its own (UV light scatters more)
        x0, y0, q0, s0, dx, dy, q1, s1, _, qh, sh = (float(v) for v in q)
        m0 = _model(t, x0, y0, q0, s0) + _model(t, x0, y0, qh, sh)
        return m0, _model(t, x0 + dx, y0 + dy, q1, s1)

    def resid(q: NDArray[np.float64]) -> NDArray[np.float64]:
        m0, m1 = parts(q)
        return np.asarray(((an - m0 - m1 - q[8]) * sw).ravel(), np.float64)

    xs = np.array([1, 1, 0.05, 0.5, 1, 1, 0.02, 0.5, 0.01, 0.02, 1.0])
    ds = np.array([1e-3, 1e-3, 1e-3, 1e-2, 1e-3, 1e-3, 1e-3, 1e-2, 1e-3, 1e-3, 1e-2])

    lim = 6.0 * d.r
    q = np.array([p0[0], p0[1], max(a0, 0.1), 1.0, d0[0], d0[1], float(np.clip(a1, 0.01, 1.0)),
                  1.5, 0.0, 0.02, 0.4 * d.r])  # fmt: skip
    lo = np.array([-lim, -lim, 0.05, 0.0, -lim, -lim, -1.0 if signed else 0.0, 0.0, -0.2, 0.0,
                   0.15 * d.r])  # fmt: skip
    hi = np.array([lim, lim, 5.0, 0.5 * d.r, lim, lim, 2.0, 0.6 * d.r, 0.2, 1.0, 1.5 * d.r])
    span = hi - lo
    q = np.clip(q, lo + 1e-6 * span, hi - 1e-6 * span)  # first guesses may lie outside
    sol = optimize.least_squares(
        resid, q, bounds=(lo, hi), x_scale=xs, diff_step=ds, max_nfev=300
    )  # fmt: skip
    q = sol.x
    if outside_only:
        # then everything again beside the planet only, from there, but the halo's width
        # held: a halo of strength 0 has any width, and the fit wandered to its limit. The
        # planet copy stays free: soft (raw) stacks need its blur to fit the limb's tail
        free = np.arange(0, 10)
        sw = np.sqrt(beside)
        q = np.clip(q, lo + 1e-6 * span, hi - 1e-6 * span)

        def resid2(v: NDArray[np.float64]) -> NDArray[np.float64]:
            qq = q.copy()
            qq[free] = v
            return resid(qq)

        sol = optimize.least_squares(
            resid2, q[free], bounds=(lo[free], hi[free]), x_scale=xs[free], diff_step=ds[free],
            max_nfev=100,
        )  # fmt: skip
        q[free] = sol.x
        weight = beside
    m0, m1 = parts(q)
    fit.dx, fit.dy = float(q[4]), float(q[5])
    # ghost relative to the planet; the planet's scale comes from inside the disc, since the
    # fit itself sees only the light beside it
    lit = (an - q[8] - m1)[inner]  # the planet without the ghost lying on it
    level = float(np.sum(main[inner] * lit) / max(float(np.sum(main[inner] ** 2)), 1e-9))
    fit.amp = float(q[6] / max(level, 1e-6)) if outside_only else float(q[6] / (q[2] + q[9]))
    fit.sigma = float(q[7])
    fit.background = float(q[8] * peak)
    ghost = (m1 * peak).astype(np.float32)
    # judged where the ghost lies: what is left of it after removal, relative to the ghost
    where = (weight > 0.5) & (m1 > 0.1 * max(float(m1.max()), 1e-9)) & (m0 < 0.3 * float(m0.max()))
    if where.sum() < 20:
        where = (weight > 0.5) & (m1 > 0.1 * max(float(m1.max()), 1e-9))
    base = (an - m0 - q[8])[where]
    disc_mean = float(an[inner].mean()) if inner.any() else 1.0
    fit.before = float(np.sqrt(np.mean(base**2)) / disc_mean) if where.any() else 0.0
    fit.after = float(np.sqrt(np.mean((base - m1[where]) ** 2)) / disc_mean) if where.any() else 0.0
    # how well the two copies explain the whole image (share of the disc): small for a UV stack
    # fitted with an IR template, large the other way round (its ghost has nowhere to go)
    full = weight > 0.5
    fit.extra["residual"] = round(
        float(np.sqrt(np.mean(((an - m0 - m1 - q[8])[full]) ** 2)) / disc_mean), 5
    )
    cx, cy = d.cx + q[0], d.cy + q[1]
    fit.extra["disc"] = [round(cx, 2), round(cy, 2), round(d.r, 2)]
    fit.extra["planet_blur"] = round(float(q[3]), 3)
    fit.extra["uv_halo"] = [round(float(q[9] / max(level, 1e-6)), 4), round(float(q[10]), 2)]
    fit.extra["ghost_share"] = round(float(m1.sum() / max(level * float(main.sum()), 1e-9)), 4)
    fit.extra["_ghost"] = ghost
    if fit.amp < 0.01 or not where.any():
        fit.note = "no ghost"
    elif fit.after > MIN_GAIN * fit.before:
        fit.note = f"fit refused: ghost light {fit.before:.3f} -> {fit.after:.3f}"
    else:
        fit.ok = True
    return fit


def fit_ghost(
    img: NDArray[Any],
    template: NDArray[Any] | None = None,
    guess: tuple[float, float] | None = None,
    signed: bool = False,
    outside_only: bool = True,
) -> GhostFit:
    """Fit the ghost of one UV image. ``template``: an IR stack of the same night and image
    scale (any crop); None uses the UV image itself. ``guess``: a starting offset (dx, dy) for
    the fit without a template. ``signed``: the ghost copy may be negative (to tell which of
    two stacks carries the ghost: one fitted with the other gives a positive copy, the other
    way round a negative one). ``outside_only``: fit the ghost beside the planet only (for removal);
    False also weighs the disc, where an overlapping ghost is evidence (filter suggestion).

    Without a template the criterion is: once the ghost is gone, the light beside the disc is
    round (the seeing halo and the limb's own fall-off, the median at each radius)."""
    a = _mono(img)
    a = a - float(np.percentile(a, 5))
    fit = GhostFit(template="ir" if template is not None else "self")
    if template is not None:
        return _fit_with_ir(a, template, fit, signed, outside_only)
    d = find_disc(a)

    def frame(dd: Disc) -> tuple[F32, NDArray[np.bool_], float]:
        rr = _radius_map(a.shape, dd)
        bes = (rr > OFF_DISC * dd.r) & (rr < 5.0 * dd.r)
        e = max(3, int(0.02 * min(a.shape)))
        bes[:e] = bes[-e:] = False
        bes[:, :e] = bes[:, -e:] = False
        inner = rr < 0.8 * dd.r
        return rr, bes, float(a[inner].mean()) if inner.any() else dd.peak

    r, beside, disc_mean = frame(d)
    if beside.sum() < 50 or disc_mean <= 0:
        fit.note = "too little sky beside the disc"
        return fit
    halo0 = _halo(a, r, beside)
    if guess is None:
        seed = (a * _soft_disc(a.shape, d)).astype(np.float32)
        guess = _first_guess(((a - halo0) * beside).astype(np.float32), seed, d)
    g1 = _model(a * _soft_disc(a.shape, d), guess[0], guess[1], 1.0, 1.0)
    amp0 = float(np.sum((g1 * (a - halo0))[beside]) / max(float(np.sum((g1 * g1)[beside])), 1e-9))
    p = np.array([guess[0], guess[1], float(np.clip(amp0, 0.02, 0.9)), 1.0])
    for _ in range(2):  # fit, find the disc on the cleaned image, fit again
        lim = 5.0 * d.r

        def resid(q: NDArray[np.float64], r: F32 = r, beside: NDArray[np.bool_] = beside,
                  inner: NDArray[np.bool_] = r < 0.8 * d.r) -> NDArray[np.float64]:  # fmt: skip
            u = _clean(a, q)
            # relative to the cleaned disc: a fit that only dims the whole image gains nothing
            scale = max(float(u[inner].mean()), 1e-6)
            return np.asarray((u - _halo(u, r, beside))[beside] / scale, np.float64)

        sol = optimize.least_squares(
            resid, p, bounds=([-lim, -lim, 0.0, 0.0], [lim, lim, 0.95, 0.6 * d.r]),
            x_scale=[1.0, 1.0, 0.05, 0.5], diff_step=[1e-3, 1e-3, 1e-3, 1e-2], max_nfev=120,
        )  # fmt: skip
        p = sol.x
        u = _clean(a, p)
        d = find_disc(u)
        r, beside, disc_mean = frame(d)
    fit.dx, fit.dy, fit.amp, fit.sigma = (float(v) for v in p)
    u = _clean(a, p)
    ghost = (a - u).astype(np.float32)
    halo = _halo(u, r, beside)
    fit.background = float(np.median(halo[r > 4.0 * d.r])) if (r > 4.0 * d.r).any() else 0.0
    # judged where the ghost lies beside the disc: noise and stacking edges elsewhere are not
    # the ghost's and no ghost model removes them
    where = beside & (ghost > 0.1 * max(float(ghost.max()), 1e-9))
    if where.sum() < 20:
        where = beside
    halo0 = _halo(a, r, beside)
    fit.before = float(np.sqrt(np.mean((a - halo0)[where] ** 2)) / disc_mean)
    u_mean = max(float(u[r < 0.8 * d.r].mean()), 1e-9)
    fit.after = float(np.sqrt(np.mean((u - halo)[where] ** 2)) / u_mean)
    fit.extra["beside_all"] = [
        round(float(np.sqrt(np.mean((a - halo0)[beside] ** 2)) / disc_mean), 4),
        round(float(np.sqrt(np.mean((u - halo)[beside] ** 2)) / u_mean), 4),
    ]
    fit.extra["disc"] = [round(d.cx, 2), round(d.cy, 2), round(d.r, 2)]
    fit.extra["ghost_share"] = round(float(ghost.sum() / max(float(u[r < d.r].sum()), 1e-9)), 4)
    if fit.amp < 0.01:
        fit.note = "no ghost"
    elif fit.after > MIN_GAIN * fit.before:
        fit.note = f"fit refused: light beside the disc {fit.before:.3f} -> {fit.after:.3f}"
    else:
        fit.ok = True
    fit.extra["_ghost"] = ghost  # removed before saving
    return fit


def remove(img: NDArray[Any], fit: GhostFit) -> NDArray[Any]:
    """The image without the fitted ghost, in its own type and scale (unchanged if the fit was
    refused)."""
    ghost = fit.extra.get("_ghost")
    if not fit.ok or ghost is None:
        return img
    src = np.asarray(img)
    g = ghost if src.ndim == 2 else ghost[..., None]
    out = src.astype(np.float32) - np.asarray(g, np.float32)
    if np.issubdtype(src.dtype, np.integer):
        info = np.iinfo(src.dtype)
        out = np.clip(np.rint(out), info.min, info.max)
    res: NDArray[Any] = out.astype(src.dtype)
    return res


def fit_record(fit: GhostFit) -> dict[str, Any]:
    rec = asdict(fit)
    rec["extra"] = {k: v for k, v in fit.extra.items() if not k.startswith("_")}
    for k in ("dx", "dy", "amp", "sigma", "background", "before", "after"):
        rec[k] = round(float(rec[k]), 4)
    return rec


def write_log(folder: Path, records: dict[str, Any]) -> Path:
    p = folder / DEGHOST_LOG
    p.write_text(json.dumps(records, indent=1))
    return p


def _read_exact(path: Path) -> NDArray[Any]:
    """Pixels as stored (TIFF via tifffile, PNG via OpenCV, BGR kept): written back unchanged."""
    if path.suffix.lower() in (".tif", ".tiff"):
        import tifffile

        return np.asarray(tifffile.imread(path))
    data = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if data is None:
        raise OSError(f"cannot read {path}")
    return np.asarray(data)


def _write_exact(path: Path, data: NDArray[Any]) -> None:
    if path.suffix.lower() in (".tif", ".tiff"):
        import tifffile

        tifffile.imwrite(path, data, photometric="rgb" if data.ndim == 3 else "minisblack")
    elif not cv2.imwrite(str(path), data):
        raise OSError(f"cannot write {path}")


@dataclass
class DeghostResult:
    folder: Path  # where the cleaned stacks are
    fits: dict[str, GhostFit] = field(default_factory=dict)  # file name -> fit
    templates: dict[str, str] = field(default_factory=dict)  # file name -> IR file used
    notes: list[str] = field(default_factory=list)

    @property
    def cleaned(self) -> int:
        return sum(f.ok for f in self.fits.values())


def uv_and_ir(folder: Path, ir_dir: Path | None = None) -> tuple[Path, list[Any], list[Any]]:
    """The UV folder to clean and the UV and IR stacks (StackPair lists) for ``folder``: a UV
    folder (``uv``, ``filters/UV``) with its IR sibling or ``ir_dir``; or a folder whose
    filters are set in derot.toml, which is split first (``filters.split_folder``)."""
    from derot.core.venus import filters as fl

    if fl.filter_from_folder(folder.name) != "UV" and fl.filter_config(folder):
        rows = fl.classify(folder, score=False)
        assign = {r.tag: r.filter for r in rows}
        if "UV" not in assign.values():
            raise ValueError(f"{folder}: no stack is tagged UV in derot.toml [filters]")
        dirs = fl.split_folder(folder, rows, assign)
        folder = dirs["UV"]
    elif fl.filter_from_folder(folder.name) != "UV":
        raise ValueError(
            f"{folder} is not a UV folder: tag the stacks first (derot filters {folder} --write)"
        )
    ir_folder = ir_dir or fl.sibling_filter_dir(folder, "IR")
    ir = fl.stacks_in(ir_folder) if ir_folder is not None and ir_folder.is_dir() else []
    return folder, fl.stacks_in(folder), ir


def deghost_folder(
    folder: Path,
    ir_dir: Path | None = None,
    template: str = "auto",
    out: Path | None = None,
    progress: Any = None,
) -> DeghostResult:
    """Remove the ghost from every UV stack (raw and sharpened twin each fitted on its own)
    into ``<uv folder>/deghost/`` (or ``out``) + ``deghost.json``. Template: ``auto`` (the IR
    stack nearest in time when there is one, else the stack itself), ``ir``, ``self``. A stack
    whose fit is refused is linked unchanged. The originals are never changed."""
    from derot.core.derotate.session import _dump_toml
    from derot.core.io.timestamps import capture_time

    if template not in ("auto", "ir", "self"):
        raise ValueError(f"template must be auto, ir or self, not {template!r}")
    uv_folder, uv, ir = uv_and_ir(folder, ir_dir)
    if template == "ir" and not ir:
        raise ValueError(f"{uv_folder}: no IR stacks found for the template (use --ir DIR)")
    use_ir = bool(ir) and template != "self"
    dest = out or uv_folder / DEGHOST_DIR
    dest.mkdir(parents=True, exist_ok=True)
    res = DeghostResult(dest)
    if not uv:
        res.notes.append(f"{uv_folder}: no UV stacks")
        return res
    ir_times = [capture_time(p.primary).time.jd for p in ir]
    cache: dict[Path, NDArray[Any]] = {}
    for n, pr in enumerate(uv):
        t = capture_time(pr.primary).time.jd
        near = ir[min(range(len(ir)), key=lambda i: abs(ir_times[i] - t))] if use_ir else None
        for kind, f in (("raw", pr.raw), ("conv", pr.conv)):
            if f is None:
                continue
            if progress is not None:
                progress(f"{n + 1}/{len(uv)} {f.name}")
            tf = None
            if near is not None:
                tf = (near.raw if kind == "raw" else near.conv) or near.primary
                if tf not in cache:
                    cache[tf] = _read_exact(tf)
            data = _read_exact(f)
            fit = fit_ghost(data, cache[tf] if tf is not None else None)
            target = dest / f.name
            if target.is_symlink() or target.exists():
                target.unlink()
            if fit.ok:
                _write_exact(target, remove(data, fit))
            else:
                target.symlink_to(f.resolve())
            res.fits[f.name] = fit
            if tf is not None:
                res.templates[f.name] = tf.name
    from derot.core.venus.filters import inherited_config

    settings = inherited_config(uv_folder)
    if settings:
        (dest / "derot.toml").write_text(_dump_toml(settings))
    log = {
        "version": DEGHOST_VERSION,
        "source": str(uv_folder),
        "template": template,
        "stacks": {
            name: {**fit_record(fit), "template_file": res.templates.get(name)}
            for name, fit in res.fits.items()
        },
    }
    write_log(dest, log)
    return res


__all__ = [
    "DEGHOST_DIR",
    "DeghostResult",
    "Disc",
    "GhostFit",
    "deghost_folder",
    "find_disc",
    "fit_ghost",
    "ghost_score",
    "remove",
    "uv_and_ir",
]
