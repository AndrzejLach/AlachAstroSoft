"""Denoising: wavelet soft thresholding (the original method) or non-local means, on the
brightness, plus separate colour-noise reduction, optionally after variance stabilisation.

- **Photon noise model** (variance stabilisation): stacked photon noise grows with brightness
  (variance ~ signal). The square root makes it about equal everywhere (the idea of the Anscombe
  transform; the camera gain is unknown, so the plain root of the 0..1 data is used), so a
  denoiser treats the bright equator and the dark limb alike. Inverse: the square.
- **Brightness / colour split**: Y = 0.299 R + 0.587 G + 0.114 B, colour = (B - Y, R - Y). The
  planet's colour changes slowly across the disc while most visible grain is colour speckle, so
  the colour channels are smoothed much more strongly than the brightness.
- **Non-local means** (Buades, Coll & Morel 2005; OpenCV's fast implementation): each pixel is
  averaged with pixels whose neighbourhood looks alike, which keeps belt edges and ring divisions.
- **Noise level**: Donoho's robust estimator, median |diagonal Haar detail| / 0.6745, on the planet.
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from derot.core.postprocess import ops

F32 = NDArray[np.float32]

METHODS = ("wavelet", "nlm")
NOISE_MODELS = ("photon", "uniform")
_Y = np.array([0.299, 0.587, 0.114], dtype=np.float32)
NLM_H = 2.5  # non-local means h per unit strength, in noise sigmas
_EPS = 1e-4  # offset under the square root (keeps the inverse stable at black)


def noise_sigma(a: F32, region: NDArray[np.bool_] | None = None) -> float:
    """Pixel noise sigma (Donoho): diagonal detail of 2x2 blocks, median absolute / 0.6745."""
    h, w = (a.shape[0] // 2) * 2, (a.shape[1] // 2) * 2
    b = a[:h, :w].astype(np.float64)
    hh = (b[0::2, 0::2] - b[0::2, 1::2] - b[1::2, 0::2] + b[1::2, 1::2]) / 2
    if region is not None:
        sel = region[:h:2, :w:2] & region[1:h:2, 1:w:2]
        if sel.sum() > 50:
            hh = hh[sel]
    return max(float(np.median(np.abs(hh))) / 0.6745, 1e-7)


def stabilise(img: F32) -> F32:
    return np.asarray(np.sqrt(np.clip(img, 0, None) + _EPS), dtype=np.float32)


def unstabilise(t: F32) -> F32:
    return np.asarray(np.clip(t * t - _EPS, 0, None), dtype=np.float32)


def split(img: F32) -> tuple[F32, F32]:
    """RGB -> (Y, colour (B - Y, R - Y))."""
    y = np.asarray(img @ _Y, dtype=np.float32)
    c = np.stack([img[..., 2] - y, img[..., 0] - y], axis=-1).astype(np.float32)
    return y, c


def merge(y: F32, c: F32) -> F32:
    b = y + c[..., 0]
    r = y + c[..., 1]
    g = (y - _Y[0] * r - _Y[2] * b) / _Y[1]
    return np.stack([r, g, b], axis=-1).astype(np.float32)


def nlm(a: F32, strength: float, sigma: float) -> F32:
    """Non-local means on one channel (0..~1 floats, through 16 bits). Strength 1 = h of 2.5 x the
    noise sigma (OpenCV's L1 patch distance): on Saturn 2026-11-08 that removed as much noise as
    the wavelet method at 0.8 while keeping all of the 2-8 px structure (wavelet: 97 %)."""
    if strength <= 0:
        return a
    lo, hi = float(a.min()), float(a.max())
    span = max(hi - lo, 1e-9)
    u16 = np.clip((a - lo) / span * 65535, 0, 65535).astype(np.uint16)
    h = float(strength * NLM_H * sigma / span * 65535)
    out = cv2.fastNlMeansDenoising(
        u16, h=[h], templateWindowSize=5, searchWindowSize=15, normType=cv2.NORM_L1
    )
    return np.asarray(out.astype(np.float32) / 65535 * span + lo, dtype=np.float32)


def denoise(
    img: F32,
    method: str = "wavelet",
    strength: float = 1.0,
    chroma: float = 0.0,
    noise_model: str = "uniform",
    mask: F32 | None = None,
    levels: int = 3,
) -> F32:
    """Denoise the brightness with ``method`` at ``strength`` (x the noise) and the colour with
    ``chroma`` (0 = untouched). ``noise_model`` "photon" evens the noise out first. With a mono
    image, or "wavelet" + "uniform" + chroma 0, this is exactly the original per-channel wavelet
    denoise. ``mask`` (0..1) limits the effect to the planet."""
    if method not in METHODS:
        raise ValueError(f"denoise method: {', '.join(METHODS)} (not {method!r})")
    if noise_model not in NOISE_MODELS:
        raise ValueError(f"noise model: {', '.join(NOISE_MODELS)} (not {noise_model!r})")
    if strength <= 0 and chroma <= 0:
        return img
    colour = img.ndim == 3 and img.shape[2] == 3
    if method == "wavelet" and noise_model == "uniform" and (chroma <= 0 or not colour):
        return ops.denoise(img, strength, levels, mask)  # the original method, unchanged
    work = stabilise(img) if noise_model == "photon" else img.astype(np.float32)
    region = (mask > 0.5) if mask is not None else None

    def bright(a: F32) -> F32:
        if strength <= 0:
            return a
        if method == "nlm":
            return nlm(a, strength, noise_sigma(a, region))
        return ops.denoise(a, strength, levels)

    if colour:
        y, c = split(work)
        y = bright(y)
        if chroma > 0:  # colour: heavier and over more (coarser) layers than the brightness
            c = ops.denoise(c, 2.5 * chroma, levels + 1)
        out = merge(y, c)
    else:
        out = bright(work if work.ndim == 2 else work[..., 0])
        if work.ndim == 3:
            out = out[..., None]
    if noise_model == "photon":
        out = unstabilise(out)
    if mask is not None:
        mm: Any = mask[..., None] if img.ndim == 3 else mask
        out = img + (out - img) * mm
    return np.asarray(out, dtype=np.float32)


def chroma_noise_ratio(img: F32, region: NDArray[np.bool_] | None = None) -> float:
    """Colour noise relative to brightness noise (for Auto): sigma(colour) / sigma(Y)."""
    if img.ndim != 3 or img.shape[2] != 3:
        return 0.0
    y, c = split(img)
    sy = noise_sigma(y, region)
    sc = 0.5 * (noise_sigma(c[..., 0], region) + noise_sigma(c[..., 1], region))
    return sc / max(sy, 1e-9)
