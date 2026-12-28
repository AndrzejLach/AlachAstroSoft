"""Post-processing operations on planet images (float32, 0..1, H x W or H x W x 3 RGB).

Everything here works on any image; when a Measurement is available the planet mask is exact
(limb ellipse, Saturn's rings), otherwise it is found by thresholding.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from derot.core.ephem.bodies import Planet
from derot.core.measure.model import Measurement

F32 = NDArray[np.float32]

# --- conversion & masks ------------------------------------------------------------------------


@dataclass(frozen=True)
class FixedMask:
    """A planet mask given from outside instead of found from a limb or a threshold: the seen
    part of a planet map (core/postprocess/mapmode.py). ``inner`` fades inside its edges for
    sharpening; ``radius_px`` is the planet's radius in the image's pixels."""

    mask: NDArray[np.float32]
    inner: NDArray[np.float32]
    radius_px: float


_FIXED: ContextVar[FixedMask | None] = ContextVar("derot_fixed_mask", default=None)


@contextmanager
def fixed_mask(fm: FixedMask) -> Iterator[None]:
    """Every planet mask made inside this block (for images of the same size) is ``fm``."""
    token = _FIXED.set(fm)
    try:
        yield
    finally:
        _FIXED.reset(token)


def active_fixed_mask() -> FixedMask | None:
    return _FIXED.get()


def to_float(data: NDArray[Any]) -> tuple[F32, float]:
    """uint8/uint16/float -> float32 0..1, plus the scale to convert back."""
    if data.dtype == np.uint8:
        return (data.astype(np.float32) / 255.0), 255.0
    if data.dtype == np.uint16:
        return (data.astype(np.float32) / 65535.0), 65535.0
    a = data.astype(np.float32)
    top = float(a.max()) if a.size else 1.0
    return (a / top if top > 0 else a), top


def from_float(img: F32, scale: float = 65535.0) -> NDArray[Any]:
    out = np.clip(img, 0.0, 1.0) * scale
    return out.round().astype(np.uint16 if scale > 255 else np.uint8)


def luminance(img: F32) -> F32:
    if img.ndim == 2:
        return img
    out: F32 = (0.2126 * img[..., 0] + 0.7152 * img[..., 1] + 0.0722 * img[..., 2]).astype(
        np.float32
    )
    return out


def planet_mask(
    img: F32,
    m: Measurement | None = None,
    rings: bool = True,
    inner: bool = False,
    fade_px: float = 0.0,
) -> F32:
    """Soft mask (0..1) of the planet (globe, plus Saturn's rings when rings=True).
    inner=True fades to 0 just inside the limb (from 0.99 R inward over 0.04 R, or over
    ``fade_px`` when that is wider), for operations that must not touch the sky (sharpening)."""
    h, w = img.shape[:2]
    fm = _FIXED.get()
    if fm is not None and fm.mask.shape == (h, w):
        return fm.inner if inner else fm.mask
    if m is not None:
        ys, xs = np.mgrid[0:h, 0:w].astype(float)
        px, py = m.image_to_planet(xs, ys)
        r = np.sqrt(px**2 + (py / (1 - m.apparent_flattening)) ** 2)
        fade = max(0.04, fade_px / max(m.eq_radius_px, 1.0))
        globe = np.clip((0.99 - r) / fade, 0, 1) if inner else np.clip((1.02 - r) / 0.04, 0, 1)
        out = globe
        if rings and m.target is Planet.SATURN:
            from derot.core.ephem.geometry import planet_geometry
            from derot.core.ephem.rings import saturn_rings

            rg = saturn_rings(planet_geometry(Planet.SATURN, m.time))
            sb = max(abs(math.sin(math.radians(rg.b_earth_deg))), 1e-3)
            rho = np.sqrt(px**2 + (py / sb) ** 2)
            pad = -0.02 if inner else 0.03
            ring = (
                (rho > rg.edges[0].semi_major_radii - pad)
                & (rho < rg.edges[-1].semi_major_radii + pad)
            ).astype(np.float32)
            if inner:
                ring = ndimage.gaussian_filter(ring, 1.0)
            out = np.maximum(globe, ring)
        return np.asarray(out, dtype=np.float32)
    lum = ndimage.gaussian_filter(luminance(img), 2.0)
    thr = 0.5 * (float(np.median(lum)) + float(np.percentile(lum, 99.5)))
    hard = lum > thr * 0.6
    lab, n = ndimage.label(hard)
    if n:
        sizes = ndimage.sum_labels(hard, lab, range(1, n + 1))
        hard = lab == (1 + int(np.argmax(sizes)))
    if inner:
        hard = ndimage.binary_erosion(hard, iterations=3)
    soft = ndimage.gaussian_filter(hard.astype(np.float32), 2.0)
    return np.asarray(np.clip(soft * 1.5, 0, 1), dtype=np.float32)


def globe_mask(img: F32, m: Measurement | None) -> F32:
    return planet_mask(img, m, rings=False)


def surface_mask(img: F32, m: Measurement | None) -> F32:
    """The planet's own visible surface: the globe minus Saturn's rings where they pass in
    front of it (soft-edged). Surface-only steps (local contrast, palette) use it so the
    rings are left as they are and the globe's outline never shows on them."""
    globe = globe_mask(img, m)
    if m is None or m.target is not Planet.SATURN:
        return globe
    from derot.core.derotate.engine import ring_front_mask

    hard = ring_front_mask(m, img.shape[:2]).astype(np.float32)
    # widen by ~1 px and feather, so ring edges blurred by seeing stay out too
    front = np.asarray(
        cv2.GaussianBlur(cv2.dilate(hard, np.ones((3, 3), np.uint8)), (0, 0), 1.0),
        dtype=np.float32,
    )
    return np.asarray(globe * np.clip(1.0 - front, 0.0, 1.0), dtype=np.float32)


# --- à-trous wavelets (B3 spline), the RegiStax-style layers ------------------------------------

_B3 = np.array([1, 4, 6, 4, 1], dtype=np.float32) / 16.0


def _atrous_smooth(a: F32, level: int) -> F32:
    step = 2**level
    k = np.zeros(4 * step + 1, dtype=np.float32)
    k[::step] = _B3
    out = cv2.sepFilter2D(a, -1, k, k, borderType=cv2.BORDER_REFLECT)
    return np.asarray(out, dtype=np.float32)


def atrous(a: F32, levels: int = 6) -> tuple[list[F32], F32]:
    """Decompose a 2-D image into detail layers (fine -> coarse) and a residual."""
    layers, cur = [], a.astype(np.float32)
    for i in range(levels):
        sm = _atrous_smooth(cur, i)
        layers.append((cur - sm).astype(np.float32))
        cur = sm
    return layers, cur


def _edge_smooth(a: F32, level: int, sigma_r: float) -> F32:
    """One edge-avoiding à-trous step (Dammertz et al. 2010): the B3 5x5 kernel at spacing 2^level,
    each tap weighted by exp(-d^2 / 2 sigma_r^2) with d its difference to the centre, so light
    is not averaged across steep edges."""
    step = 2**level
    pad = 2 * step
    p = np.pad(a, pad, mode="reflect")
    h, w = a.shape
    acc = np.zeros_like(a, dtype=np.float32)
    wsum = np.zeros_like(a, dtype=np.float32)
    inv = 1.0 / (2.0 * sigma_r * sigma_r)
    for i, ky in enumerate(_B3):
        for j, kx in enumerate(_B3):
            y0, x0 = pad + (i - 2) * step, pad + (j - 2) * step
            sh = p[y0 : y0 + h, x0 : x0 + w]
            wt = (ky * kx) * np.exp(-((sh - a) ** 2) * inv)
            acc += wt * sh
            wsum += wt
    return np.asarray(acc / np.maximum(wsum, 1e-12), dtype=np.float32)


def atrous_edge(a: F32, levels: int, sigma_r: float) -> tuple[list[F32], F32]:
    """Edge-aware decomposition: like ``atrous`` (layers + residual sum back exactly), but steep
    edges (differences >> sigma_r) stay in the residual instead of the detail layers - so
    boosting the layers sharpens texture without halos along the edges."""
    layers, cur = [], a.astype(np.float32)
    for i in range(levels):
        sm = _edge_smooth(cur, i, sigma_r)
        layers.append((cur - sm).astype(np.float32))
        cur = sm
    return layers, cur


def _per_channel(img: F32, fn: Any) -> F32:
    if img.ndim == 2:
        return np.asarray(fn(img), dtype=np.float32)
    return np.stack([fn(img[..., c]) for c in range(img.shape[2])], axis=-1).astype(np.float32)


def layer_noise(a: F32, levels: int = 6, region: NDArray[Any] | None = None) -> list[float]:
    """Noise sigma per wavelet layer: MAD of the finest layer (inside ``region`` if given, else
    where the image has signal - a stacked sky can be perfectly black), scaled per layer."""
    layers, _ = atrous(a, levels)
    sel = region if region is not None else a > (0.05 * float(np.percentile(a, 99.5)))
    vals = np.abs(layers[0][sel]) if np.count_nonzero(sel) > 100 else np.abs(layers[0]).ravel()
    s1 = max(float(np.median(vals)) / 0.6745, 1e-6)
    # theoretical decay of white noise through the B3 à-trous filter bank
    decay = [1.0, 0.27, 0.12, 0.058, 0.029, 0.015, 0.008]
    return [s1 * decay[min(i, 6)] / decay[0] for i in range(levels)]


def wavelet_sharpen(
    img: F32,
    gains: list[float],
    thresholds: list[float] | None = None,
    mask: F32 | None = None,
    luminance: bool = False,
    edge_sigma: float = 0.0,
) -> F32:
    """Multiply each detail layer by its gain after soft-thresholding at k x its noise level.
    Gains of 1 leave the image unchanged; mask (0..1) limits the effect to the planet.
    ``luminance``: sharpen the brightness only and add the same change to every channel (colour
    is not sharpened: no colour fringes, no boosted colour noise). ``edge_sigma`` > 0: edge-aware
    layers (``atrous_edge``) with that edge contrast (absolute, in image units)."""
    n = len(gains)
    thr = thresholds or [0.0] * n

    def one(a: F32) -> F32:
        layers, res = atrous_edge(a, n, edge_sigma) if edge_sigma > 0 else atrous(a, n)
        noise = layer_noise(a, n)
        out = res.copy()
        for i, d in enumerate(layers):
            t = thr[i] * noise[i]
            if t > 0:
                d = np.sign(d) * np.maximum(np.abs(d) - t, 0.0)
            out += gains[i] * d
        return out.astype(np.float32)

    if luminance and img.ndim == 3:
        y = luminance_of(img)
        sharp = img + (one(y) - y)[..., None]
    else:
        sharp = _per_channel(img, one)
    if mask is not None:
        mm = mask[..., None] if img.ndim == 3 else mask
        sharp = img + (sharp - img) * mm
    return sharp.astype(np.float32)


def luminance_of(img: F32) -> F32:
    """Rec. 601 brightness (the same weights as the denoise brightness/colour split)."""
    return np.asarray(img @ np.array([0.299, 0.587, 0.114], np.float32), dtype=np.float32)


def denoise(img: F32, strength: float, levels: int = 3, mask: F32 | None = None) -> F32:
    """Soft-threshold the finest wavelet layers at strength x their noise level."""
    if strength <= 0:
        return img
    gains = [1.0] * levels
    return wavelet_sharpen(img, gains, [strength] * levels, mask)


# --- deconvolution --------------------------------------------------------------------------------


def gaussian_psf(sigma: float) -> F32:
    r = max(3, math.ceil(4 * sigma))
    ax = np.arange(-r, r + 1, dtype=np.float32)
    g = np.exp(-(ax[:, None] ** 2 + ax[None, :] ** 2) / (2 * sigma**2))
    out: F32 = (g / g.sum()).astype(np.float32)
    return out


def richardson_lucy(
    img: F32, sigma: float, iterations: int = 20, damping: float = 0.0, mask: F32 | None = None
) -> F32:
    """Richardson-Lucy deconvolution with a Gaussian PSF (sigma px). ``damping`` (0..1) blends
    each update back toward the previous estimate where the residual is within noise, which
    keeps noise from growing."""
    if sigma <= 0.2 or iterations <= 0:
        return img
    psf = gaussian_psf(sigma)

    def conv(a: F32) -> F32:
        return np.asarray(cv2.filter2D(a, -1, psf, borderType=cv2.BORDER_REFLECT), dtype=np.float32)

    def one(a: F32) -> F32:
        obs = np.clip(a, 1e-6, None).astype(np.float32)
        est = obs.copy()
        for _ in range(iterations):
            ratio = obs / np.clip(conv(est), 1e-6, None)
            new = est * conv(ratio)
            if damping > 0:
                new = est + (new - est) * (1.0 - damping)
            est = np.clip(new, 0.0, 2.0).astype(np.float32)
        return est

    out = _per_channel(img, one)
    if mask is not None:
        mm = mask[..., None] if img.ndim == 3 else mask
        out = img + (out - img) * mm
    return out.astype(np.float32)


# --- deringing ------------------------------------------------------------------------------------


def steep_edges(original: F32, mask: F32, threshold: float) -> NDArray[np.bool_]:
    """Steep edges on the planet (and rings): luminance gradient per pixel above ``threshold``
    times the planet's median brightness. The rings' shadow on the globe and the ring edges
    are steep (~0.15-0.2 on Saturn); belts and zones are gentle (< 0.05)."""
    inside = mask > 0.5
    if threshold <= 0 or not inside.any():
        return np.zeros(mask.shape, dtype=bool)
    lum = luminance(original) if original.ndim == 3 else original
    grad = ndimage.gaussian_gradient_magnitude(lum.astype(np.float32), 1.0)
    bright = max(float(np.median(lum[inside])), 1e-6)
    return np.asarray((grad > threshold * bright) & inside, dtype=bool)


def dering(
    original: F32,
    processed: F32,
    mask: F32,
    strength: float = 1.0,
    width_px: float = 3.0,
    edge_threshold: float = 0.0,
) -> F32:
    """Remove halos that sharpening creates along steep edges: the planet's outline (limb, ring
    edges) and, with ``edge_threshold`` > 0, steep edges on the disc (the rings' shadow on the
    globe). Near those edges the processed value is clamped to the local min/max of the
    original, so a sharpened edge can be steeper but never overshoots into a bright or dark rim."""
    if strength <= 0:
        return processed
    k = 3  # tight window: the local range of the original, so no new over/undershoot
    lo = _per_channel(
        original, lambda a: np.asarray(ndimage.minimum_filter(a, size=k), dtype=np.float32)
    )
    hi = _per_channel(
        original, lambda a: np.asarray(ndimage.maximum_filter(a, size=k), dtype=np.float32)
    )
    clamped = np.clip(processed, lo, hi)
    edge = np.abs(ndimage.gaussian_filter(mask, 1.0) - 0.5) < 0.49
    edge |= steep_edges(original, mask, edge_threshold)
    zone = ndimage.binary_dilation(edge, iterations=math.ceil(width_px) + 1).astype(np.float32)
    zone = ndimage.gaussian_filter(zone, width_px / 2) * strength
    zone = np.clip(zone, 0, 1)
    zz = zone[..., None] if processed.ndim == 3 else zone
    return np.asarray(processed * (1 - zz) + clamped * zz, dtype=np.float32)


# --- tone -----------------------------------------------------------------------------------------


def levels(
    img: F32,
    black: float,
    white: float,
    gamma: float = 1.0,
    brightness: float = 0.0,
    contrast: float = 0.0,
    pivot: float = 0.0,
    top: float = 1.0,
) -> F32:
    """black/white points (0..1), gamma (>1 brightens mid-tones), brightness/contrast (-1..1).
    ``pivot`` > 0: contrast spreads tones around this brightness, on the brightness only: black
    stays black (a soft limb is not cut) and colours keep their ratios (no cast). 0: the plain
    line through 0.5 on each channel (recipes saved before 2026-12-28).
    ``top`` > 1 keeps values above white for ``rolloff`` to bring back."""
    a = (img - black) / max(white - black, 1e-6)
    a = np.clip(a, 0.0, top) ** (1.0 / max(gamma, 1e-3))
    if contrast and pivot > 0:
        lum = np.maximum(luminance(a), 1e-6)
        low = pivot * (lum / pivot) ** (1.0 + contrast)
        new = np.where(lum < pivot, low, pivot + (lum - pivot) * (1.0 + contrast))
        ratio = new / lum
        a = a * (ratio if a.ndim == 2 else ratio[..., None])
    elif contrast:
        a = 0.5 + (a - 0.5) * (1.0 + contrast)
    a = a + brightness
    return np.asarray(np.clip(a, 0.0, top), dtype=np.float32)


ROLLOFF_KNEE = 0.8  # brightness below this is never changed by the highlight protection


def rolloff(img: F32, strength: float) -> F32:
    """Highlight protection: brightness above the knee is eased toward white instead of being cut
    off, so bright zones pushed past white keep their detail. The three channels are scaled
    together by their brightest one (no colour shift). 0 = off."""
    if strength <= 0:
        return img
    hi = img if img.ndim == 2 else img.max(axis=2)
    k, room = ROLLOFF_KNEE, 1.0 - ROLLOFF_KNEE
    eased = np.where(hi > k, k + room * (1.0 - np.exp(-(hi - k) / room)), hi)
    f = 1.0 + min(strength, 1.0) * (eased / np.maximum(hi, 1e-6) - 1.0)
    return np.asarray(img * (f if img.ndim == 2 else f[..., None]), dtype=np.float32)


def local_contrast(
    img: F32, strength: float, radius_px: float, mask: F32 | None = None, top: float = 1.0
) -> F32:
    """Boost local contrast of luminance only (colour untouched), e.g. to bring out belts:
    L' = L + strength x (L - local mean), inside the mask. With a mask the local mean is taken
    over the masked surface only (rings and sky do not bleed in) and the boost fades out over
    two radii toward the mask's edges (no dark rim at the limb, no outline on the rings)."""
    if strength <= 0:
        return img
    lum = luminance(img)
    if mask is None:
        base = cv2.GaussianBlur(lum, (0, 0), radius_px)
    else:  # local average of the masked surface only: rings and sky do not bleed in
        wgt = np.clip(mask, 0.0, 1.0).astype(np.float32)
        num = cv2.GaussianBlur(lum * wgt, (0, 0), radius_px)
        den = cv2.GaussianBlur(wgt, (0, 0), radius_px)
        base = np.where(den > 1e-4, num / np.maximum(den, 1e-4), lum)
    new = lum + strength * (lum - base)
    if mask is not None:
        # fade out toward every edge of the surface (limb, ring band) over two radii: there
        # the brightness falls for geometric reasons, which is not detail to boost
        inside = (mask > 0.5).astype(np.uint8)
        dist = cv2.distanceTransform(inside, cv2.DIST_L2, 5)
        t = np.clip(dist / max(2.0 * radius_px, 1.0), 0.0, 1.0)
        new = lum + (new - lum) * mask * (t * t * (3 - 2 * t))
    if img.ndim == 2:
        return np.clip(new, 0, top).astype(np.float32)
    ratio = (np.clip(new, 0, None) + 1e-4) / (lum + 1e-4)
    return np.clip(img * ratio[..., None], 0, top).astype(np.float32)


# --- colour ---------------------------------------------------------------------------------------


def channel_shifts(img: F32, mask: F32 | None = None) -> list[tuple[float, float]]:
    """Sub-pixel shift (dx, dy) of R and B relative to G by phase correlation.

    The channels are windowed only (Hanning); multiplying them by the same planet mask would
    add an identical, unshifted edge to both and bias the shift toward zero. ``mask`` is used
    only to crop a box around the planet.
    """
    if img.ndim != 3:
        return []
    sub = _planet_box(img, mask)
    win = cv2.createHanningWindow((sub.shape[1], sub.shape[0]), cv2.CV_32F)

    def prep(a: NDArray[Any]) -> NDArray[np.float32]:
        sm = cv2.GaussianBlur(np.ascontiguousarray(a, dtype=np.float32), (0, 0), 1.0)
        return np.ascontiguousarray(sm * win, dtype=np.float32)

    g = prep(sub[..., 1])
    out = []
    for c in (0, 2):
        (dx, dy), _ = cv2.phaseCorrelate(g, prep(sub[..., c]))
        out.append((float(dx), float(dy)))
    return out


def _planet_box(img: NDArray[Any], mask: F32 | None) -> NDArray[Any]:
    """Crop around the planet with a margin of half its size, so the window's taper (needed
    for phase correlation) falls on the sky and not on the limb."""
    if mask is None or not (mask > 0.5).any():
        return img
    ys, xs = np.nonzero(mask > 0.5)
    pad = max(16, int(0.5 * max(xs.max() - xs.min(), ys.max() - ys.min())))
    y0, y1 = max(0, ys.min() - pad), min(img.shape[0], ys.max() + pad)
    x0, x1 = max(0, xs.min() - pad), min(img.shape[1], xs.max() + pad)
    return img[y0:y1, x0:x1]


def align_channels(img: F32, shifts: list[tuple[float, float]]) -> F32:
    if img.ndim != 3 or not shifts:
        return img
    out = img.copy()
    for c, (dx, dy) in zip((0, 2), shifts, strict=True):
        mat = np.array([[1, 0, -dx], [0, 1, -dy]], dtype=np.float32)
        out[..., c] = cv2.warpAffine(
            img[..., c],
            mat,
            (img.shape[1], img.shape[0]),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REFLECT,
        )
    return out


def white_balance(img: F32, gains: tuple[float, float, float]) -> F32:
    if img.ndim != 3:
        return img
    return np.clip(img * np.array(gains, dtype=np.float32), 0, 1).astype(np.float32)


def gray_world_gains(img: F32, mask: F32) -> tuple[float, float, float]:
    if img.ndim != 3:
        return (1.0, 1.0, 1.0)
    sel = mask > 0.5
    means = [float(np.median(img[..., c][sel])) for c in range(3)]
    g = means[1]
    return tuple(g / m if m > 0 else 1.0 for m in means)  # type: ignore[return-value]


def saturation_hue(img: F32, saturation: float = 1.0, hue_deg: float = 0.0) -> F32:
    if img.ndim != 3 or (saturation == 1.0 and hue_deg == 0.0):
        return img
    lab = cv2.cvtColor(np.clip(img, 0, 1).astype(np.float32), cv2.COLOR_RGB2Lab)
    a, b = lab[..., 1], lab[..., 2]
    if hue_deg:
        t = math.radians(hue_deg)
        a, b = a * math.cos(t) - b * math.sin(t), a * math.sin(t) + b * math.cos(t)
    lab[..., 1], lab[..., 2] = a * saturation, b * saturation
    return np.clip(cv2.cvtColor(lab, cv2.COLOR_Lab2RGB), 0, 1).astype(np.float32)


# --- moons ---------------------------------------------------------------------------------------


def outside_weight(img: F32, m: Measurement | None, protect_px: float) -> F32:
    """1 in the sky, 0 on the planet (and Saturn's rings) and in a protected band around it,
    so lifting faint things never brightens the planet's glow."""
    inside = planet_mask(img, m, rings=True) > 0.5
    r = max(1, round(protect_px))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    grown = cv2.dilate(inside.astype(np.uint8), k).astype(np.float32)
    soft = cv2.GaussianBlur(grown, (0, 0), max(1.0, r / 2))
    return np.asarray(1.0 - np.clip(soft, 0, 1), dtype=np.float32)


def stretch_k(strength: float) -> float:
    """strength 0..1 -> asinh softening factor 1..1000."""
    return float(10 ** (3.0 * np.clip(strength, 0.0, 1.0)))


def _local_peaks(lum: NDArray[np.float64], size_px: float) -> tuple[Any, Any]:
    """Split brightness into a smooth local background (grey opening: removes anything smaller
    than ``size_px``, such as moons) and the small bright things on top of it."""
    r = max(2, round(size_px / 2))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    base = cv2.morphologyEx(lum.astype(np.float32), cv2.MORPH_OPEN, k)
    base = cv2.GaussianBlur(base, (0, 0), max(1.0, r / 3)).astype(np.float64)
    base = np.minimum(base, lum)
    return base, lum - base


def moon_size_px(m: Measurement | None) -> float:
    """Feature size that counts as 'small' (a bit larger than the biggest moon disc)."""
    if m is None:
        return 21.0
    return float(np.clip(0.12 * m.eq_radius_px, 9.0, 41.0))


def _peak_floor(
    peaks: NDArray[np.float64], base: NDArray[np.float64], sky: Any
) -> tuple[NDArray[np.float64], float, NDArray[np.float64]]:
    """Smoothed peaks (noise is single pixels, a moon is several), their median in the sky and
    a LOCAL noise map: the planet's halo is noisier than the far sky. The map is a median of
    absolute deviations over a window that a moon is too small to dominate."""
    ps = cv2.GaussianBlur(peaks.astype(np.float32), (0, 0), 1.0).astype(np.float64)
    vals = ps[sky]
    med = float(np.median(vals)) if vals.size else 0.0
    dev = np.abs(ps - med).astype(np.float32)
    h, w = dev.shape
    f = 4
    small = cv2.resize(dev, (max(1, w // f), max(1, h // f)), interpolation=cv2.INTER_AREA)
    mad = ndimage.median_filter(small, size=9)
    mad = cv2.resize(mad, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float64)
    floor_noise = float(1.4826 * np.median(dev[sky])) if vals.size else 0.0
    noise = np.maximum(1.4826 * mad, floor_noise)
    return ps, med, noise


def highlight_moons(
    img: F32, m: Measurement | None, strength: float = 0.5, protect_px: float = 6.0
) -> F32:
    """Lift small faint objects off the planet (moons) with an asinh stretch of what stands
    above their local background - the planet's seeing halo is local background, so it is not
    brightened, and only features several pixels wide and clearly above the halo's noise are
    lifted. The planet, its rings and a band around the limb stay exactly as they are; colour
    ratios are kept."""
    if strength <= 0:
        return img
    w = outside_weight(img, m, protect_px)
    if float(w.max()) <= 0:
        return img
    lum = luminance(img).astype(np.float64)
    base, peaks = _local_peaks(lum, moon_size_px(m))
    ps, med, noise = _peak_floor(peaks, base, w > 0.99)
    floor_map = med + 4.0 * np.maximum(noise, 1e-5)
    sel = np.clip((ps - floor_map) / floor_map, 0.0, 1.0)
    sel = sel * sel * (3 - 2 * sel)
    floor = float(np.median(floor_map[w > 0.99])) if (w > 0.99).any() else med
    span = max(1.0 - floor, 1e-6)
    x = np.clip((peaks - floor) / span, 0.0, 1.0)
    k = stretch_k(strength)
    lifted = np.maximum(floor + span * np.arcsinh(k * x) / np.arcsinh(k), peaks)
    new_lum = np.clip(base + peaks + sel * (lifted - peaks), 0, 1)
    gain = np.where(lum > 1e-6, new_lum / np.maximum(lum, 1e-6), 1.0)
    gain = 1.0 + w * (gain - 1.0)
    out = img * (gain[..., None] if img.ndim == 3 else gain)
    return np.asarray(np.clip(out, 0, 1), dtype=np.float32)


def auto_moon_strength(img: F32, m: Measurement | None, protect_px: float) -> float:
    """Strength that lifts the brightest small object off the planet to about half the planet's
    typical brightness (0 when nothing stands out of the noise)."""
    w = outside_weight(img, m, protect_px)
    sky = w > 0.99
    if sky.sum() < 100:
        return 0.0
    lum = luminance(img).astype(np.float64)
    base, peaks = _local_peaks(lum, moon_size_px(m))
    ps, med, noise_map = _peak_floor(peaks, base, sky)
    snr_map = np.where(sky, (ps - med) / np.maximum(noise_map, 1e-5), 0.0)
    if float(snr_map.max()) < 8:
        return 0.0
    top = float(np.max(np.where(snr_map >= 8, ps, med))) - med
    noise = float(np.median(noise_map[sky]))
    globe = planet_mask(img, m, rings=False) > 0.5
    planet = float(np.median(lum[globe])) if globe.any() else float(lum.max())
    if planet <= 0:
        return 0.0
    floor = 5.0 * noise
    span = max(1.0 - med - floor, 1e-6)
    x = max((top - floor) / span, 1e-6)
    target = min(0.5 * planet / span, 0.95)
    if x >= target:
        return 0.0
    lo, hi = 0.0, 1.0
    for _ in range(30):  # stretched(x) grows with strength: bisect
        mid = (lo + hi) / 2
        k = stretch_k(mid)
        if np.arcsinh(k * x) / np.arcsinh(k) < target:
            lo = mid
        else:
            hi = mid
    return round(hi, 3)


# --- RGB alignment of source stacks ---------------------------------------------------------------


def _edges(a: NDArray[np.float32]) -> NDArray[np.float32]:
    s = cv2.GaussianBlur(a, (0, 0), 1.0)
    gx = cv2.Sobel(s, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(s, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    return np.asarray(mag / max(float(mag.max()), 1e-9), dtype=np.float32)


def ls_shift(ref: NDArray[Any], img: NDArray[Any], mask: NDArray[Any] | None = None,
             iters: int = 8) -> tuple[float, float] | None:  # fmt: skip
    """Shift (dx, dy) of ``img`` relative to ``ref`` (same planet in two channels): Gauss-Newton
    on every pixel of the planet box, img(x) ~ a ref(x - d) + c, with Fourier shifts. The gain and
    offset absorb the channels' different brightness. Accurate to ~0.01 px on synthetic planets;
    phase correlation (``channel_shifts``) missed a 2.8 px red-blue offset on real Saturn stacks
    (2026-12-03). None when it does not converge."""
    if mask is not None and (mask > 0.5).any():
        box = _planet_box(np.dstack([ref, img, mask]), mask)
    else:
        box = np.dstack([ref, img])
    r = cv2.GaussianBlur(np.ascontiguousarray(box[..., 0], dtype=np.float32), (0, 0), 1.0)
    b = cv2.GaussianBlur(np.ascontiguousarray(box[..., 1], dtype=np.float32), (0, 0), 1.0)
    h, w = r.shape
    if h < 16 or w < 16:
        return None
    m = 6  # ignore the border (shifted-in pixels)
    # the box's edge is sky, so the Fourier shift's wrap-around is harmless
    fr = np.fft.rfft2(r - float(np.median(r)))
    ky = np.fft.fftfreq(h)[:, None]
    kx = np.fft.rfftfreq(w)[None, :]
    sl = (slice(m, h - m), slice(m, w - m))
    bb = b[sl].ravel().astype(np.float64)
    dx = dy = 0.0
    for _ in range(iters):
        rs = np.fft.irfft2(fr * np.exp(-2j * np.pi * (kx * dx + ky * dy)), s=(h, w))
        grads: list[NDArray[np.float64]] = list(np.gradient(rs))
        gy, gx = grads[0], grads[1]
        rr = rs[sl].ravel()
        # img ~ a*(rs - gx*ddx - gy*ddy) + c   (moving right by ddx changes rs by -gx*ddx)
        design = np.stack([rr, np.ones_like(rr), -gx[sl].ravel(), -gy[sl].ravel()], axis=1)
        sol, *_ = np.linalg.lstsq(design, bb, rcond=None)
        a = float(sol[0])
        if not np.isfinite(sol).all() or a <= 1e-6:
            return None
        ddx, ddy = float(sol[2]) / a, float(sol[3]) / a
        dx += ddx
        dy += ddy
        if abs(dx) > w / 4 or abs(dy) > h / 4:
            return None
        if math.hypot(ddx, ddy) < 1e-3:
            break
    return dx, dy


def rgb_shifts(img: F32, mask: F32 | None = None) -> dict[str, Any]:
    """Shift (dx, dy) of R and B relative to G. Least squares on the planet box (``ls_shift``);
    when it fails for a channel, the older estimate: phase correlation of the whole disc refined by
    the per-channel gradient magnitude (``agree`` = both channels came from least squares)."""
    if img.ndim != 3:
        return {"r": (0.0, 0.0), "b": (0.0, 0.0), "agree": True, "method": "mono"}
    if mask is None:
        mask = planet_mask(img)
    ls = [ls_shift(img[..., 1], img[..., c], mask) for c in (0, 2)]
    if ls[0] is not None and ls[1] is not None:
        return {"r": ls[0], "b": ls[1], "agree": True, "method": "lsq+lsq"}
    old = _rgb_shifts_pc(img, mask)
    final = [v if v is not None else old[k] for v, k in zip(ls, ("r", "b"), strict=True)]
    methods = [
        "lsq" if v is not None else m for v, m in zip(ls, old["method"].split("+"), strict=True)
    ]
    return {"r": final[0], "b": final[1], "agree": False, "method": "+".join(methods)}


def _rgb_shifts_pc(img: F32, mask: F32) -> dict[str, Any]:
    """The pre-2026-12-04 estimate (phase correlation): fallback only."""
    sub = _planet_box(img, mask)
    win = cv2.createHanningWindow((sub.shape[1], sub.shape[0]), cv2.CV_32F)
    eg = np.ascontiguousarray(_edges(sub[..., 1]) * win)
    edge = []
    for c in (0, 2):
        (dx, dy), _ = cv2.phaseCorrelate(eg, np.ascontiguousarray(_edges(sub[..., c]) * win))
        edge.append((float(dx), float(dy)))
    whole = channel_shifts(img, mask)
    # the whole-disc correlation is stable even on soft frames (coarse); the edges refine it
    # when they agree with it, and are ignored when noise gave them a stray peak
    final, methods = [], []
    for e, w in zip(edge, whole, strict=True):
        if math.hypot(e[0] - w[0], e[1] - w[1]) <= 1.0:
            final.append(e)
            methods.append("edges")
        else:
            final.append(w)
            methods.append("disc")
    agree = methods == ["edges", "edges"]
    return {"r": final[0], "b": final[1], "agree": agree, "method": "+".join(methods)}


def align_stack(data: NDArray[Any], shifts: list[list[float]] | list[tuple[float, float]]) -> Any:
    """Apply R/B shifts to a stack in its own dtype (no rescaling)."""
    if data.ndim != 3 or not shifts:
        return data
    out = align_channels(data.astype(np.float32), [tuple(s) for s in shifts])  # type: ignore[misc]
    if np.issubdtype(data.dtype, np.integer):
        top = np.iinfo(data.dtype).max
        return np.clip(np.round(out), 0, top).astype(data.dtype)
    return out.astype(data.dtype)


# --- background & glow ---------------------------------------------------------------------------


def _object_mask(img: F32, m: Measurement | None, grow_px: float) -> NDArray[np.bool_]:
    """The planet (with Saturn's rings), grown by ``grow_px``: never treated as sky."""
    inside = (planet_mask(img, m, rings=True) > 0.5).astype(np.uint8)
    r = max(1, round(grow_px))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    return np.asarray(cv2.dilate(inside, k) > 0)


def sky_gradient(img: F32, m: Measurement | None, grow_px: float = 8.0) -> F32:
    """A smooth background (2nd-order polynomial per channel) fitted to the sky around the
    planet - light pollution, moonlight, a tilted sky after stacking."""
    h, w = img.shape[:2]
    sky = ~_object_mask(img, m, grow_px)
    ys, xs = np.nonzero(sky)
    if ys.size < 200:
        return np.zeros_like(img)
    step = max(1, ys.size // 20000)  # a sample is plenty for 6 coefficients
    ys, xs = ys[::step], xs[::step]
    u, v = xs / w - 0.5, ys / h - 0.5
    design = np.stack([np.ones_like(u), u, v, u * u, u * v, v * v], axis=1)
    gy, gx = np.mgrid[0:h, 0:w]
    gu, gv = gx / w - 0.5, gy / h - 0.5
    full = np.stack([np.ones_like(gu), gu, gv, gu * gu, gu * gv, gv * gv], axis=-1)
    chans = [img] if img.ndim == 2 else [img[..., c] for c in range(img.shape[2])]
    out = []
    for ch in chans:
        vals = ch[ys, xs].astype(np.float64)
        # robust: two passes, dropping stars/moons and noise spikes above the first fit
        coef, *_ = np.linalg.lstsq(design, vals, rcond=None)
        resid = vals - design @ coef
        keep = resid < 2.5 * 1.4826 * float(np.median(np.abs(resid - np.median(resid))) + 1e-9)
        coef, *_ = np.linalg.lstsq(design[keep], vals[keep], rcond=None)
        out.append((full @ coef).astype(np.float32))
    grad = out[0] if img.ndim == 2 else np.stack(out, axis=-1)
    return np.asarray(grad, dtype=np.float32)


def glow_profile(
    img: F32, m: Measurement | None, protect_px: float, max_px: float
) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    """Glow around the planet ("ghost", scattered light, a stacking halo) as brightness vs
    distance from the planet's edge: the median per 1-px ring (moons are too small to move a
    median), made to fall monotonically. Returns (distance map, glow image to subtract)."""
    inside = (planet_mask(img, m, rings=True) > 0.5).astype(np.uint8)
    dist = cv2.distanceTransform(1 - inside, cv2.DIST_L2, 5).astype(np.float32)
    lum = luminance(img)
    chans = [img] if img.ndim == 2 else [img[..., c] for c in range(img.shape[2])]
    edges = np.arange(0.0, max_px + 1.0, 1.0)
    glows = []
    for ch in chans:
        prof = np.zeros(edges.size)
        for i, d0 in enumerate(edges):
            sel = (dist > d0) & (dist <= d0 + 1.0)
            prof[i] = float(np.median(ch[sel])) if sel.sum() > 30 else 0.0
        far = float(np.median(ch[dist > max_px])) if (dist > max_px).sum() > 100 else 0.0
        prof = np.maximum(prof - far, 0.0)
        prof = np.minimum.accumulate(prof)  # glow only falls with distance
        glow = np.interp(dist, edges, prof, right=0.0).astype(np.float32)
        glow[dist <= 0] = 0.0
        glows.append(glow)
    del lum
    g = glows[0] if img.ndim == 2 else np.stack(glows, axis=-1)
    return dist, np.asarray(g, dtype=np.float32)


def remove_background(
    img: F32,
    m: Measurement | None,
    gradient: float = 1.0,
    glow: float = 0.8,
    protect_px: float = 6.0,
) -> F32:
    """Subtract the sky gradient everywhere (scaled by ``gradient``) and the glow around the
    planet outside it (``glow``), fading the glow removal in from ``protect_px`` to twice that
    beyond the edge so the planet's own soft limb is kept. The far sky ends up at zero."""
    out = img.astype(np.float32)
    grow = max(protect_px, 2.0)
    if gradient > 0:
        out = out - gradient * sky_gradient(out, m, grow)
    if glow > 0:
        h, w = img.shape[:2]
        max_px = 0.35 * min(h, w)
        dist, g = glow_profile(out, m, protect_px, max_px)
        t = np.clip((dist - protect_px) / max(protect_px, 1.0), 0.0, 1.0)
        fade = t * t * (3 - 2 * t)
        out = out - glow * (g * (fade[..., None] if out.ndim == 3 else fade))
    return np.asarray(np.clip(out, 0.0, 1.0), dtype=np.float32)


# --- RGB balance (per-channel levels) -------------------------------------------------------------


def rgb_balance_levels(
    img: F32, m: Measurement | None, grow_px: float = 8.0
) -> tuple[list[float], list[float]]:
    """Per-channel black and white points: black = the sky's median in that channel (a neutral
    black background), white = the planet's 99.5th percentile in that channel, so the
    channels' histograms line up (as WaveSharp's automatic RGB balance does)."""
    if img.ndim != 3:
        return [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]
    obj = _object_mask(img, m, grow_px)
    planet = planet_mask(img, m, rings=True) > 0.5
    sky = ~obj
    black, white = [], []
    for c in range(3):
        ch = img[..., c]
        b = float(np.median(ch[sky])) if sky.sum() > 100 else 0.0
        wv = float(np.percentile(ch[planet], 99.5)) if planet.sum() > 50 else float(ch.max())
        black.append(round(b, 4))
        white.append(round(max(wv, b + 0.02), 4))
    return black, white


def apply_rgb_balance(img: F32, black: list[float], white: list[float]) -> F32:
    """Map each channel's [black, white] onto [0, the channels' mean white]: the background
    becomes neutral black and the highlights match, without changing overall brightness."""
    if img.ndim != 3:
        return img
    top = float(np.mean([w - b for b, w in zip(black, white, strict=True)]))
    out = np.empty_like(img)
    for c in range(3):
        span = max(white[c] - black[c], 1e-4)
        out[..., c] = (img[..., c] - black[c]) / span * top
    return np.asarray(np.clip(out, 0.0, 1.0), dtype=np.float32)


# --- histogram ------------------------------------------------------------------------------------


def histogram(img: F32, bins: int = 256) -> dict[str, Any]:
    """Counts per bin (0..1) for R, G, B and luminance, plus the share of clipped pixels at
    each end - for the Process tab's histogram."""
    a = np.clip(img, 0.0, 1.0)
    out: dict[str, Any] = {"bins": bins}
    chans = (
        {"l": luminance(a)}
        if a.ndim == 2
        else {"r": a[..., 0], "g": a[..., 1], "b": a[..., 2], "l": luminance(a)}
    )
    for k, ch in chans.items():
        counts, _ = np.histogram(ch, bins=bins, range=(0.0, 1.0))
        out[k] = counts.astype(int).tolist()
    lum = chans["l"]
    out["clipped_black_pct"] = round(100.0 * float(np.mean(lum <= 0.0)), 3)
    out["clipped_white_pct"] = round(100.0 * float(np.mean(a >= 1.0)), 3)
    return out
