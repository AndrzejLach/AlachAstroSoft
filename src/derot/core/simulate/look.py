"""Matching the simulation to the image: sky, limb darkening, blur, levels, colour."""

from __future__ import annotations

from typing import Any

import numpy as np
from numpy.typing import NDArray

from derot.core.derotate.project import FrameGeometry
from derot.core.ephem.bodies import Planet
from derot.core.maps.build import PlanetMap
from derot.core.measure.model import Measurement
from derot.core.simulate.options import F32, Arr


def disc_mu(meas: Measurement, fg: FrameGeometry, w: int, h: int) -> tuple[Arr, NDArray[np.bool_]]:
    from derot.core.derotate.project import pixels_to_body

    ys, xs = np.mgrid[0:h, 0:w].astype(float)
    _, on, mu = pixels_to_body(fg, xs.ravel(), ys.ravel())
    return mu.reshape(h, w), on.reshape(h, w)


def sky_level(image: Arr, layers: dict[str, F32], meas: Measurement) -> Arr:
    """Median of the image well away from the planet, rings and moons, per channel."""
    img = image if image.ndim == 3 else image[..., None]
    h, w = img.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w]
    far = np.hypot(xs - meas.center_x, ys - meas.center_y) > 1.3 * meas.eq_radius_px
    empty = far & (layers["rings"] < 1e-3) & (layers["moons"] < 1e-3) & (layers["disc"] < 1e-3)
    if empty.sum() < 50:
        empty = layers["disc"] + layers["rings"] < 1e-3
    if empty.sum() < 10:
        return np.zeros(img.shape[2])
    out: Arr = np.median(img[empty], axis=0).astype(np.float64)
    return out


def _sky_far(image: Arr, meas: Measurement) -> Arr:
    """Median of the image beyond 1.3 (Saturn: 2.4) equatorial radii, per channel."""
    img = image if image.ndim == 3 else image[..., None]
    h, w = img.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w]
    far_r = 2.4 if meas.target is Planet.SATURN else 1.3
    far = np.hypot(xs - meas.center_x, ys - meas.center_y) > far_r * meas.eq_radius_px
    if far.sum() < 50:
        return np.zeros(img.shape[2])
    out: Arr = np.median(img[far], axis=0).astype(np.float64)
    return out


def fit_ld_k(image: Arr, meas: Measurement, fg: FrameGeometry, sky: Arr) -> float | None:
    """Minnaert k from the image's own disc (k = (p + 1) / 2, I ~ mu^p, as maps do)."""
    from derot.core.derotate.engine import fit_limb_darkening

    img = image if image.ndim == 3 else image[..., None]
    h, w = img.shape[:2]
    mu, on = disc_mu(meas, fg, w, h)
    lum = (img - sky[None, None, :]).mean(axis=2)
    sel = on & (mu > 0.15)
    if sel.sum() < 200:
        return None
    p = fit_limb_darkening(lum[sel], mu[sel])
    return (p + 1.0) / 2.0


def blur_edges(sim: F32, layers: dict[str, F32], sigma: float, inside: bool) -> F32:
    """Gaussian blur of the simulation. ``inside`` False: the disc's interior is kept sharp
    (a map made from stacks already holds their seeing blur) and only the limb, the sky side,
    rings beyond the globe and moons are blurred, fading in from 3 sigma inside the limb."""
    from scipy import ndimage

    out = ndimage.gaussian_filter(sim.astype(np.float64), (sigma, sigma, 0))
    if inside:
        return np.asarray(out, np.float32)
    dist = ndimage.distance_transform_edt(layers["disc"] > 0.5)
    keep = np.clip((dist - 1.5 * sigma) / (1.5 * sigma), 0.0, 1.0)
    # moons and their shadows are drawn sharp by the model: they always get the image's blur
    drawn = np.maximum(layers.get("moons", 0 * keep), layers.get("shadows", 0 * keep)) > 1e-3
    if drawn.any():
        near = ndimage.distance_transform_edt(~drawn)
        keep = keep * np.clip((near - 1.5 * sigma) / (1.5 * sigma), 0.0, 1.0)
    keep = keep[..., None]
    return np.asarray(sim * keep + out * (1.0 - keep), np.float32)


def match_look(
    sim: F32,
    layers: dict[str, F32],
    image: Arr,
    meas: Measurement,
    blur_px: float,
    blur_inside: bool = True,
) -> tuple[F32, dict[str, Any]]:
    """Blur the simulation like the image and scale it to the image's levels: sky = the
    image's sky, the disc's 99.5th percentile = the image's (pixels on the lit disc, no rings,
    moons or shadows), per channel."""
    img = np.asarray(image, np.float64)
    img = img if img.ndim == 3 else img[..., None]
    out = sim.astype(np.float64)
    if blur_px > 0:
        out = blur_edges(sim, layers, blur_px, blur_inside).astype(np.float64)
    sky = sky_level(img, layers, meas)
    disc = (
        (layers["disc"] > 0.999)
        & (layers["rings"] < 1e-3)
        & (layers["moons"] < 1e-3)
        & (layers["shadows"] < 1e-3)
    )
    lum = out.mean(axis=2)
    disc &= lum > 0.2 * (float(np.percentile(lum[disc], 99.5)) if disc.any() else 0.0)
    if out.shape[2] == 1 and img.shape[2] > 1:
        out = np.repeat(out, img.shape[2], axis=2)
    gains = []
    for c in range(out.shape[2]):
        ci = min(c, img.shape[2] - 1)
        if disc.sum() < 50:
            gains.append(1.0)
            continue
        want = float(np.percentile(img[..., ci][disc], 99.5)) - float(sky[ci])
        have = float(np.percentile(out[..., c][disc], 99.5))
        gains.append(want / have if have > 0 else 1.0)
    g = np.asarray(gains)
    res = out * g[None, None, :] + sky[None, None, : out.shape[2]]
    info = {"gains": [float(x) for x in g], "sky": [float(x) for x in sky], "blur_px": blur_px}
    return res.astype(np.float32), info


def matched_blur(sim: F32, image: Arr, meas: Measurement) -> float:
    """Gaussian sigma (px) that gives the simulation the image's limb blur: derotation's
    estimator (limb_blur_px) is run on the image and on the blurred simulation, so its own
    bias (limb darkening, its smoothing) cancels."""
    from scipy import ndimage

    from derot.core.derotate.engine import limb_blur_px

    target = limb_blur_px(image, meas)
    if target <= 0:
        return 0.0
    lum = sim.mean(axis=2).astype(np.float64) if sim.ndim == 3 else sim.astype(np.float64)

    def est(s: float) -> float:
        return limb_blur_px(ndimage.gaussian_filter(lum, s) if s > 0 else lum, meas)

    lo, hi = 0.0, 2.0 * target
    if est(lo) >= target:
        return 0.0
    for _ in range(4):  # widen when needed
        if est(hi) >= target:
            break
        hi *= 2.0
    f_lo, f_hi = est(lo), est(hi)
    for _ in range(8):
        mid = (lo + hi) / 2.0
        f = est(mid)
        if f < target:
            lo, f_lo = mid, f
        else:
            hi, f_hi = mid, f
    # the estimator moves in quarter pixels: interpolate inside the last bracket
    return lo + (hi - lo) * (target - f_lo) / (f_hi - f_lo) if f_hi > f_lo else (lo + hi) / 2.0


def match_score(sim: F32, layers: dict[str, F32], image: Arr) -> float | None:
    """Normalised cross-correlation of image and simulation brightness on the disc."""
    img = np.asarray(image, np.float64)
    a = img.mean(axis=2) if img.ndim == 3 else img
    b = sim.mean(axis=2) if sim.ndim == 3 else sim
    sel = (layers["disc"] > 0.999) & (layers["moons"] < 1e-3)
    if sel.sum() < 100:
        return None
    x, y = a[sel] - a[sel].mean(), b[sel] - b[sel].mean()
    den = float(np.sqrt((x * x).sum() * (y * y).sum()))
    return float((x * y).sum() / den) if den > 0 else None


def grey_map(m: PlanetMap) -> PlanetMap:
    """The map's brightness alone (every channel the same), so the levels match gives the
    planet the image's colour."""
    from dataclasses import replace

    if m.image.ndim != 3 or m.image.shape[2] == 1:
        return m
    lum = m.image.mean(axis=2, keepdims=True)
    return replace(m, image=np.repeat(lum, m.image.shape[2], axis=2).astype(np.float32))


def apply_look(
    sim: F32,
    layers: dict[str, F32],
    info: dict[str, Any] | None,
    blur_px: float,
    inside: bool,
    image: NDArray[Any],
) -> F32:
    """The look fitted at the image's size (``match_look``'s info) on a bigger simulation."""
    out = blur_edges(sim, layers, blur_px, inside) if blur_px > 0 else sim
    if info is None:
        return out
    g = np.asarray(info["gains"], np.float64)
    sky = np.asarray(info["sky"], np.float64)
    out64 = out.astype(np.float64)
    if out64.shape[2] == 1 and g.size > 1:
        out64 = np.repeat(out64, g.size, axis=2)
    res = out64 * g[None, None, :] + sky[None, None, : out64.shape[2]]
    return res.astype(np.float32)
