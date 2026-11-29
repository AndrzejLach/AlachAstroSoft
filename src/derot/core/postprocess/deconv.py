"""Deconvolution methods with any PSF (Gaussian, Moffat, measured on a moon, from a file).

- Richardson-Lucy (Richardson 1972, Lucy 1974) with optional damping toward the previous
  estimate (keeps noise from growing).
- Richardson-Lucy with total-variation regularisation (Dey et al. 2006, Microsc. Res. Tech.
  69:260): the update is divided by 1 - lambda * div(grad u / |grad u|), which suppresses noise
  amplification and ringing while keeping edges.
- Wiener filter (one pass, frequency domain): X = conj(H) Y / (|H|^2 + K).

Kernels are applied as true convolutions (cv2.filter2D correlates, so the forward blur uses the
flipped kernel) - this matters for asymmetric PSFs such as a moon with slight miscollimation.
A kernel may be 2-D (all channels) or k x k x 3 (one per channel).
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

F32 = NDArray[np.float32]

METHODS = ("rl", "rltv", "wiener")


def _kernel_for(psf: NDArray[Any], c: int) -> F32:
    k = psf[..., c] if psf.ndim == 3 else psf
    return np.asarray(k / max(float(k.sum()), 1e-12), dtype=np.float32)


def _convolve(a: F32, k: F32) -> F32:
    return np.asarray(
        cv2.filter2D(a, -1, k[::-1, ::-1].copy(), borderType=cv2.BORDER_REFLECT), np.float32
    )


def _correlate(a: F32, k: F32) -> F32:
    return np.asarray(cv2.filter2D(a, -1, k, borderType=cv2.BORDER_REFLECT), np.float32)


def _tv_divergence(u: F32, eps: float = 1e-3) -> F32:
    """div(grad u / |grad u|) with forward/backward differences."""
    ux = np.diff(u, axis=1, append=u[:, -1:])
    uy = np.diff(u, axis=0, append=u[-1:, :])
    norm = np.sqrt(ux * ux + uy * uy + eps * eps)
    nx, ny = ux / norm, uy / norm
    div = np.diff(nx, axis=1, prepend=nx[:, :1]) + np.diff(ny, axis=0, prepend=ny[:1, :])
    return np.asarray(div, dtype=np.float32)


def richardson_lucy(a: F32, k: F32, iterations: int, damping: float = 0.0, tv: float = 0.0) -> F32:
    """One channel. ``tv`` > 0: total-variation regularised (Dey et al.)."""
    obs = np.clip(a, 1e-6, None).astype(np.float32)
    est = obs.copy()
    for _ in range(max(0, iterations)):
        ratio = obs / np.clip(_convolve(est, k), 1e-6, None)
        upd = _correlate(ratio, k)
        if tv > 0:
            denom = 1.0 - tv * _tv_divergence(est)
            upd = upd / np.clip(denom, 0.2, None)  # keep the regulariser from flipping signs
        new = est * upd
        if damping > 0:
            new = est + (new - est) * (1.0 - damping)
        est = np.clip(new, 0.0, 2.0).astype(np.float32)
    return est


def wiener(a: F32, k: F32, nsr: float = 0.01) -> F32:
    """One channel, Wiener filter with noise-to-signal ``nsr`` (relative to |H| max = 1). The
    image is mirror-padded so the FFT's wrap-around does not ring at the borders."""
    pad = max(k.shape) * 2
    p = np.pad(a, pad, mode="reflect").astype(np.float32)
    h, w = p.shape
    kk = np.zeros((h, w), np.float32)
    kh, kw = k.shape
    kk[:kh, :kw] = k
    kk = np.roll(kk, (-(kh // 2), -(kw // 2)), axis=(0, 1))  # kernel centre at (0, 0)
    hf = np.fft.rfft2(kk)
    yf = np.fft.rfft2(p)
    xf = np.conj(hf) * yf / (np.abs(hf) ** 2 + max(nsr, 1e-6))
    out = np.fft.irfft2(xf, s=(h, w))[pad:-pad, pad:-pad]
    return np.asarray(np.clip(out, 0.0, 2.0), dtype=np.float32)


def deconvolve(
    img: F32,
    psf: NDArray[Any],
    method: str = "rl",
    iterations: int = 12,
    damping: float = 0.0,
    tv: float = 0.002,
    nsr: float = 0.01,
    mask: F32 | None = None,
) -> F32:
    """Deconvolve every channel with its kernel; blended in by ``mask`` (planet) if given."""
    if method not in METHODS:
        raise ValueError(f"deconvolution method: {', '.join(METHODS)} (not {method!r})")
    chans = [img[..., c] for c in range(img.shape[2])] if img.ndim == 3 else [img]
    out = []
    for c, a in enumerate(chans):
        k = _kernel_for(psf, c if psf.ndim == 3 else 0)
        if method == "wiener":
            out.append(wiener(a, k, nsr))
        else:
            out.append(richardson_lucy(a, k, iterations, damping, tv if method == "rltv" else 0.0))
    res = np.stack(out, axis=-1) if img.ndim == 3 else out[0]
    if mask is not None:
        mm = mask[..., None] if img.ndim == 3 else mask
        res = img + (res - img) * mm
    return np.asarray(res, dtype=np.float32)
