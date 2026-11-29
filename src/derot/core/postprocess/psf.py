"""Point spread functions for deconvolution: Gaussian, Moffat, one measured on a moon in the
image itself, or one read from an image file (e.g. a star captured before/after the planet).

The moon PSF follows the idea demonstrated on Cloudy Nights (Borodog with David Biggs, Nov 2026):
a small moon is close to a point source, so the image already contains the real blur - seeing,
stacking and optical errors such as slight miscollimation, which make it asymmetric. Nothing
here comes from their code; the steps are the usual ones for an empirical PSF:

1. candidates at the ephemeris positions of the moons (or the brightest compact peaks in the sky
   without a measurement), refined to the actual peak;
2. moons whose disc is too large compared with the blur (Titan), too faint, or too close to the
   planet and rings are rejected, with the reason reported;
3. the planet's glow is removed with a robust plane fitted to an annulus around the moon;
4. the moon is centred with sub-pixel accuracy, its wings tapered (noise), negatives clipped and
   the kernel normalised to sum 1 - per colour channel when each channel has enough signal;
5. usable moons are averaged, weighted by signal-to-noise.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from derot.core.measure.model import Measurement
from derot.core.postprocess import ops

F32 = NDArray[np.float32]

MIN_SNR = 15.0  # peak / background noise of a usable moon
MIN_CHANNEL_SNR = 40.0  # per-channel kernels only above this (well clear of borderline
# cases, so neighbouring frames of an animation do not switch kernel type), else one for all
NOISE_THRESHOLD = 0.5  # soft threshold of the kernel, in background-noise sigmas
WING_SMOOTH = 0.7  # Gaussian sigma (px) smoothing the wings (not the core): noise down, energy kept
MAX_DISC_FRACTION = 0.6  # moon disc diameter / PSF FWHM above this: too large (Titan)


@dataclass
class PsfInfo:
    source: str  # gaussian | moffat | moon | file
    fwhm_px: float = 0.0
    ellipticity: float = 0.0  # 1 - minor/major axis of the kernel's second moments
    angle_deg: float = 0.0  # major axis, image-x through image-y (down)
    snr: float = 0.0
    radius_px: int = 0
    per_channel: bool = False
    moons: list[str] = field(default_factory=list)  # moons used
    stacks: int = 0  # derotated image: source stacks whose moons were used
    candidates: list[dict[str, Any]] = field(default_factory=list)  # every moon looked at
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


# --- analytic kernels -----------------------------------------------------------------------------


def gaussian(sigma: float) -> F32:
    return ops.gaussian_psf(sigma)


def moffat(fwhm: float, beta: float = 3.0) -> F32:
    """Moffat profile (1 + r^2/a^2)^-beta: a seeing blur with wider wings than a Gaussian."""
    beta = max(beta, 1.05)
    a = fwhm / (2 * math.sqrt(2 ** (1 / beta) - 1))
    r = max(3, math.ceil(4 * fwhm))
    ax = np.arange(-r, r + 1, dtype=np.float32)
    rr = ax[:, None] ** 2 + ax[None, :] ** 2
    k = (1 + rr / a**2) ** -beta
    return np.asarray(k / k.sum(), dtype=np.float32)


def moments(k: NDArray[Any]) -> tuple[float, float, float]:
    """(FWHM px, ellipticity, major-axis angle deg) from the kernel's second moments."""
    k2 = k.mean(axis=2) if k.ndim == 3 else k
    k2 = np.clip(k2, 0, None)
    s = float(k2.sum())
    if s <= 0:
        return 0.0, 0.0, 0.0
    h, w = k2.shape
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float64)
    cx, cy = float((k2 * xs).sum() / s), float((k2 * ys).sum() / s)
    dx, dy = xs - cx, ys - cy
    cxx = float((k2 * dx * dx).sum() / s)
    cyy = float((k2 * dy * dy).sum() / s)
    cxy = float((k2 * dx * dy).sum() / s)
    tr, det = cxx + cyy, cxx * cyy - cxy * cxy
    disc = math.sqrt(max(tr * tr / 4 - det, 0.0))
    l1, l2 = tr / 2 + disc, max(tr / 2 - disc, 1e-12)
    fwhm = 2.3548 * math.sqrt(math.sqrt(l1 * l2))
    ell = 1 - math.sqrt(l2 / l1) if l1 > 0 else 0.0
    ang = 0.5 * math.degrees(math.atan2(2 * cxy, cxx - cyy))
    return fwhm, ell, ang


# --- empirical kernels ----------------------------------------------------------------------------


def _fit_plane(ys: NDArray[Any], xs: NDArray[Any], v: NDArray[Any]) -> NDArray[np.float64]:
    """Robust a + b x + c y (three sigma-clipping passes)."""
    a = np.column_stack([np.ones_like(xs), xs, ys]).astype(np.float64)
    keep = np.ones(len(v), dtype=bool)
    coef = np.zeros(3)
    for _ in range(3):
        if keep.sum() < 6:
            break
        coef, *_ = np.linalg.lstsq(a[keep], v[keep], rcond=None)
        res = v - a @ coef
        s = 1.4826 * float(np.median(np.abs(res[keep]))) + 1e-9
        keep = np.abs(res) < 3 * s
    return np.asarray(coef)


def _taper(r: int) -> F32:
    """Radial cosine taper: 1 inside 0.6 r, 0 at r."""
    ax = np.arange(-r, r + 1, dtype=np.float32)
    rr = np.sqrt(ax[:, None] ** 2 + ax[None, :] ** 2) / max(r, 1)
    t = np.clip((1 - rr) / 0.4, 0, 1)
    return np.asarray(0.5 - 0.5 * np.cos(np.pi * t), dtype=np.float32)


@dataclass
class Spot:
    """A point-like source, cleaned: per channel background-subtracted, centred on its centroid,
    cut to (2r+1)^2 and scaled to total (luminance) flux 1, with its noise in the same units."""

    chans: list[NDArray[np.float64]]
    noises: list[float]
    snrs: list[float]
    x: float
    y: float

    @property
    def snr(self) -> float:
        return float(np.mean(self.snrs))


MAX_WIDTH_RATIO = 1.4  # a moon this much wider than the sharpest one in the image: rejected
MIN_SPOT_SNR = 5.0  # a single moon cut-out below this is too faint to centre reliably


def measure_spot(
    img: F32, x: float, y: float, radius: int, avoid: NDArray[np.bool_] | None = None
) -> tuple[Spot | None, dict[str, Any]]:
    """Clean the point-like source near (x, y): background plane from an annulus (radius ..
    radius+4 px, pixels in ``avoid`` left out), sub-pixel centring, flux normalisation."""
    h, w = img.shape[:2]
    lum = ops.luminance(img) if img.ndim == 3 else img
    # refine to the brightest smoothed pixel within 4 px of the prediction
    sm = ndimage.gaussian_filter(lum, 1.0)
    xi, yi = round(x), round(y)
    y0, y1, x0, x1 = max(0, yi - 4), min(h, yi + 5), max(0, xi - 4), min(w, xi + 5)
    if y1 <= y0 or x1 <= x0:
        return None, {"reason": "outside the image"}
    win = sm[y0:y1, x0:x1]
    py, px = np.unravel_index(int(np.argmax(win)), win.shape)
    yi, xi = y0 + int(py), x0 + int(px)
    bg_w = 4
    big = radius + bg_w
    if yi - big < 0 or xi - big < 0 or yi + big >= h or xi + big >= w:
        return None, {"reason": "too close to the image edge"}
    sl = (slice(yi - big, yi + big + 1), slice(xi - big, xi + big + 1))
    crop = img[sl].astype(np.float64)
    ax = np.arange(-big, big + 1)
    yy, xx = np.meshgrid(ax, ax, indexing="ij")
    rr = np.hypot(yy, xx)
    ring = (rr > radius) & (rr <= big)
    core = rr <= radius
    if avoid is not None:
        av = avoid[sl]
        if (av & core).any():
            return None, {"reason": "too close to the planet or rings"}
        ring &= ~av
        if ring.sum() < 0.5 * ((rr > radius) & (rr <= big)).sum():
            return None, {"reason": "too close to the planet or rings"}
    chans = [crop[..., c] for c in range(crop.shape[2])] if crop.ndim == 3 else [crop]
    subs, snrs, noises = [], [], []
    for ch in chans:
        coef = _fit_plane(yy[ring], xx[ring], ch[ring])
        sub = ch - (coef[0] + coef[1] * xx + coef[2] * yy)
        noise = 1.4826 * float(np.median(np.abs(sub[ring] - np.median(sub[ring])))) + 1e-9
        snrs.append(float(sub[core].max()) / noise)
        subs.append(sub)
        noises.append(noise)
    pos = np.clip(np.mean(subs, axis=0), 0, None) * core
    flux = float(pos.sum())
    if flux <= 0:
        return None, {"reason": "no signal"}
    cy, cx = float((pos * yy).sum() / flux), float((pos * xx).sum() / flux)
    cut = slice(bg_w, -bg_w)
    out = [ndimage.shift(sub, (-cy, -cx), order=3, mode="nearest")[cut, cut] / flux for sub in subs]
    spot = Spot(out, [n / flux for n in noises], snrs, xi + cx, yi + cy)
    return spot, {"x": spot.x, "y": spot.y, "snr": round(spot.snr, 1)}


def _core_flux(c: NDArray[Any]) -> float:
    """A channel's flux for normalising: the positive light within the cut-out's radius (a plain
    sum can be ~0 when the background is slightly over-subtracted, which blew up the noise)."""
    r = c.shape[0] // 2
    ax = np.arange(-r, r + 1)
    core = np.hypot(*np.meshgrid(ax, ax, indexing="ij")) <= r
    return max(float(np.clip(c, 0, None)[core].sum()), 1e-9)


def combine_spots(spots: list[Spot], weights: list[float]) -> Spot:
    """Weighted mean of cleaned cut-outs (same size): signal adds, noise averages down."""
    wsum = float(sum(weights))
    nch = min(len(sp.chans) for sp in spots)
    chans, noises, snrs = [], [], []
    for c in range(nch):
        acc = sum(sp.chans[c] * w for sp, w in zip(spots, weights, strict=True)) / wsum
        noise = (
            float(
                np.sqrt(sum((sp.noises[c] * w) ** 2 for sp, w in zip(spots, weights, strict=True)))
            )
            / wsum
        )
        chans.append(np.asarray(acc))
        noises.append(noise)
        snrs.append(float(np.max(acc)) / max(noise, 1e-12))
    return Spot(chans, noises, snrs, spots[0].x, spots[0].y)


def finish_kernel(spot: Spot) -> F32:
    """Kernel from a cleaned spot: one per channel when each has S/N >= MIN_CHANNEL_SNR (else
    the channels summed), wings smoothed, soft threshold, taper, normalised to sum 1."""
    radius = spot.chans[0].shape[0] // 2
    ax = np.arange(-radius, radius + 1)
    yy, xx = np.meshgrid(ax, ax, indexing="ij")
    rr = np.hypot(yy, xx)
    chans, noises = spot.chans, spot.noises
    per_channel = len(chans) == 3 and min(spot.snrs) >= MIN_CHANNEL_SNR
    if not per_channel and len(chans) > 1:  # one kernel from the summed channels: more signal
        chans = [np.mean(chans, axis=0)]
        noises = [float(np.sqrt(np.mean(np.square(noises))) / np.sqrt(len(noises)))]
    taper = _taper(radius)
    out = []
    for sub, noise in zip(chans, noises, strict=True):
        # wings: smoothed (noise down, their light kept), then a light soft threshold
        if WING_SMOOTH > 0:
            sm_sub = ndimage.gaussian_filter(sub, WING_SMOOTH)
            wgt = np.clip((rr - 0.25 * radius) / (0.35 * radius), 0, 1)
            sub = sub * (1 - wgt) + sm_sub * wgt
        k = np.clip(sub - NOISE_THRESHOLD * noise, 0, None) * taper
        ks = float(k.sum())
        out.append(k / ks if ks > 0 else k)
    if per_channel:
        return np.stack(out, axis=-1).astype(np.float32)
    return np.asarray(out[0] / max(float(out[0].sum()), 1e-12), dtype=np.float32)


def kernel_from_spot(
    img: F32, x: float, y: float, radius: int, avoid: NDArray[np.bool_] | None = None
) -> tuple[F32 | None, dict[str, Any]]:
    """Empirical kernel of the point-like source near (x, y) (measure_spot + finish_kernel)."""
    spot, facts = measure_spot(img, x, y, radius, avoid)
    if spot is None:
        return None, facts
    k = finish_kernel(spot)
    facts["per_channel"] = k.ndim == 3
    return k, facts


def moon_candidates(img: F32, m: Measurement | None) -> list[dict[str, Any]]:
    """Predicted moon positions (ephemeris) with their disc size in px; without a measurement,
    the brightest compact peaks in the sky."""
    h, w = img.shape[:2]
    out: list[dict[str, Any]] = []
    if m is not None:
        from derot.core.ephem.bodies import MOONS
        from derot.core.ephem.moons import moon_positions

        if m.target in MOONS:
            g, moons = moon_positions(m.target, m.time)
            scale = m.eq_radius_px / g.eq_radius_arcsec
            km_per_arcsec = g.distance_au * 149_597_870.7 / 206_264.806
            for mo, data in zip(moons, MOONS[m.target], strict=True):
                x, y = m.sky_to_image(mo.offset.east_arcsec, mo.offset.north_arcsec, scale)
                x, y = float(x), float(y)
                if not (0 <= x < w and 0 <= y < h):
                    continue
                disc = 2 * data.radius_km / km_per_arcsec * scale
                why = None
                if mo.in_transit or mo.occulted:
                    why = "in front of or behind the planet"
                elif mo.eclipsed:
                    why = "in the planet's shadow"
                out.append({"name": mo.name, "x": x, "y": y, "disc_px": round(disc, 2), "why": why})
            return out
    lum = ops.luminance(img) if img.ndim == 3 else img
    mask = ops.planet_mask(img, m) > 0.02
    sm = ndimage.gaussian_filter(lum, 1.0)
    peaks = (sm == ndimage.maximum_filter(sm, size=9)) & ~ndimage.binary_dilation(
        mask, iterations=6
    )
    sky = sm[~mask]
    thr = float(np.median(sky)) + 8 * 1.4826 * float(np.median(np.abs(sky - np.median(sky))))
    ys, xs = np.nonzero(peaks & (sm > thr))
    order = np.argsort(-sm[ys, xs])[:6]
    for i, k in enumerate(order):
        out.append(
            {"name": f"peak {i + 1}", "x": float(xs[k]), "y": float(ys[k]), "disc_px": 0.0,
             "why": None}
        )  # fmt: skip
    return out


def moon_spots(
    img: F32, m: Measurement | None, radius: int
) -> tuple[list[tuple[Spot, str]], list[dict[str, Any]]]:
    """Cleaned cut-outs of the usable moons in one image, and every candidate's verdict."""
    avoid = ndimage.binary_dilation(ops.planet_mask(img, m) > 0.05, iterations=2)
    good: list[tuple[Spot, str]] = []
    verdicts: list[dict[str, Any]] = []
    for c in moon_candidates(img, m):
        verdict = dict(c)
        verdicts.append(verdict)
        if c["why"]:
            continue
        spot, facts = measure_spot(img, c["x"], c["y"], radius, avoid)
        verdict.update({kk: v for kk, v in facts.items() if kk != "reason"})
        if spot is None:
            verdict["why"] = facts["reason"]
            continue
        if spot.snr < MIN_SPOT_SNR:
            verdict["why"] = f"too faint (S/N {spot.snr:.0f})"
            continue
        fwhm = moments(finish_kernel(spot))[0]
        verdict["fwhm_px"] = round(fwhm, 2)
        if c["disc_px"] > MAX_DISC_FRACTION * fwhm:
            verdict["why"] = (
                f"disc too large ({c['disc_px']:.1f} px vs blur {fwhm:.1f} px): not a point"
            )
            continue
        good.append((spot, c["name"]))
        verdict["_fwhm"] = fwhm
    # a point source cannot be sharper than the blur: one much wider than the sharpest moon here
    # is extended or polluted (ring light next to it) - not the PSF
    if len(good) > 1:
        sharpest = min(v["_fwhm"] for v in verdicts if "_fwhm" in v)
        keep = []
        for sp, name in good:
            v = next(v for v in verdicts if v.get("name") == name and "_fwhm" in v)
            if v["_fwhm"] > MAX_WIDTH_RATIO * sharpest:
                v["why"] = (
                    f"wider than the sharpest moon ({v['_fwhm']:.1f} vs {sharpest:.1f} px): "
                    "not a point"
                )
            else:
                keep.append((sp, name))
        good = keep
    for v in verdicts:
        v.pop("_fwhm", None)
    return good, verdicts


def _psf_radius(radius: int, seeing_sigma: float) -> int:
    return radius or int(np.clip(round(1.6 * 2.3548 * max(seeing_sigma, 0.5) + 3), 6, 25))


def _finish_info(info: PsfInfo, spot: Spot) -> tuple[F32 | None, PsfInfo]:
    info.snr = round(spot.snr, 1)
    if spot.snr < MIN_SNR:
        info.note = f"moons too faint (S/N {spot.snr:.0f} < {MIN_SNR:.0f})"
        return None, info
    kern = finish_kernel(spot)
    info.fwhm_px, info.ellipticity, info.angle_deg = (round(v, 3) for v in moments(kern))
    info.per_channel = kern.ndim == 3
    return kern, info


def moon_psf(
    img: F32, m: Measurement | None, radius: int = 0, seeing_sigma: float = 1.5
) -> tuple[F32 | None, PsfInfo]:
    """The PSF measured on the image's own moons (see the module docstring). ``radius`` 0 = auto
    (about 3x the seeing FWHM). Usable moons are co-added (weights S/N^2) before the kernel is
    made, so faint moons add up. Returns (kernel or None, info with every candidate's verdict)."""
    r = _psf_radius(radius, seeing_sigma)
    info = PsfInfo("moon", radius_px=r)
    good, info.candidates = moon_spots(img, m, r)
    if not good:
        info.note = "no usable moon"
        return None, info
    spot = combine_spots([sp for sp, _ in good], [sp.snr**2 for sp, _ in good])
    info.moons = sorted({n for _, n in good})
    return _finish_info(info, spot)


def file_psf(path: str | Path, radius: int = 0) -> tuple[F32 | None, PsfInfo]:
    """PSF from an image of a star (or any point source): the brightest spot, cleaned and
    centred like a moon. A small image that already is a PSF works as well."""
    from derot.core.io.images import read_image

    info = PsfInfo("file")
    p = Path(path).expanduser()
    if not p.exists():
        info.note = f"no such file: {p}"
        return None, info
    img, _ = ops.to_float(read_image(p).data)
    lum = ops.luminance(img) if img.ndim == 3 else img
    y, x = np.unravel_index(int(np.argmax(ndimage.gaussian_filter(lum, 1.0))), lum.shape)
    h, w = lum.shape
    r = radius or int(min(25, max(4, min(x, y, w - 1 - x, h - 1 - y) - 4)))
    k, facts = kernel_from_spot(img, float(x), float(y), r)
    if k is None:
        info.note = facts.get("reason", "no point source found")
        return None, info
    info.radius_px = r
    info.snr = float(facts["snr"])
    info.per_channel = k.ndim == 3
    info.fwhm_px, info.ellipticity, info.angle_deg = (round(v, 3) for v in moments(k))
    return k, info


def kernel_png(k: NDArray[Any], size: int = 160) -> bytes:
    """Enlarged view of a kernel (sqrt stretch so the wings show), for the UI."""
    import cv2

    a = k if k.ndim == 3 else np.repeat(k[..., None], 3, axis=2)
    a = np.sqrt(np.clip(a / max(float(a.max()), 1e-12), 0, 1))
    small = np.ascontiguousarray((a[..., ::-1] * 255).astype(np.uint8))
    big = cv2.resize(small, (size, size), interpolation=cv2.INTER_NEAREST)
    ok, buf = cv2.imencode(".png", big)
    return bytes(buf) if ok else b""


# --- the PSF of a derotated image, from the moons of its source stacks ----------------------------

_STACK_CACHE: dict[tuple[Any, ...], tuple[F32 | None, PsfInfo]] = {}


def derotation_log(path: str | Path) -> dict[str, Any] | None:
    """The ``<image>.derot-log.json`` written next to a derotated image (None if not one)."""
    import json

    p = Path(path)
    log = p.with_name(p.name + ".derot-log.json")
    if not log.exists():
        return None
    try:
        d = json.loads(log.read_text())
    except (OSError, ValueError):
        return None
    return d if isinstance(d.get("frames"), list) else None


def find_source(derotated: Path, name: str) -> Path | None:
    """A source stack named in a derotation log: derotated images live in <session>/derotated/
    (or deeper, e.g. rolling-N5/raw), raw twins may sit in a sibling folder of the session."""
    for anc in list(derotated.parents)[:5]:
        cand = anc / name
        if cand.exists():
            return cand
        try:
            for sib in anc.iterdir():
                if sib.is_dir() and (sib / name).exists():
                    return sib / name
        except OSError:
            continue
    return None


def _offset_map(m: Measurement) -> NDArray[np.float64]:
    """Linear map sky offset (east, north) in units of the planet's radius -> image offset (px)."""
    x0, y0 = m.sky_to_image(0.0, 0.0, m.eq_radius_px)
    xe, ye = m.sky_to_image(1.0, 0.0, m.eq_radius_px)
    xn, yn = m.sky_to_image(0.0, 1.0, m.eq_radius_px)
    return np.array([[float(xe) - x0, float(xn) - x0], [float(ye) - y0, float(yn) - y0]])


def reorient_kernel(k: F32, src: Measurement, out: Measurement, normalise: bool = True) -> F32:
    """A PSF measured in a source stack, expressed in the output image's orientation and scale
    (derotated images may be rotated, unmirrored and resampled). ``normalise`` False: a plain
    linear resample (noisy cut-outs keep their negative values and their flux)."""
    import cv2

    mat = _offset_map(out) @ np.linalg.inv(_offset_map(src))  # src px offset -> out px offset
    if np.allclose(mat, np.eye(2), atol=1e-6):
        return k
    gain = float(np.sqrt(abs(np.linalg.det(mat))))
    r = k.shape[0] // 2
    rn = max(r, int(np.ceil(r * max(gain, 1.0))))
    size = 2 * rn + 1
    aff = np.hstack([mat, (np.array([rn, rn]) - mat @ np.array([r, r]))[:, None]])

    def warp(a: NDArray[Any]) -> NDArray[Any]:
        w = cv2.warpAffine(a.astype(np.float32), aff, (size, size), flags=cv2.INTER_CUBIC)
        if not normalise:
            return w / max(gain * gain, 1e-12)  # flux kept when the scale changes
        w = np.clip(w, 0, None)
        return w / max(float(w.sum()), 1e-12)

    if k.ndim == 3:
        return np.stack([warp(k[..., c]) for c in range(k.shape[2])], -1).astype(np.float32)
    return np.asarray(warp(k), dtype=np.float32)


def stacked_moon_psf(
    path: str | Path, out_m: Measurement, radius: int = 0, seeing_sigma: float = 1.5
) -> tuple[F32 | None, PsfInfo]:
    """The PSF of a derotated image from the moons of its source stacks: each stack's moon
    cut-outs are cleaned, turned into the output's orientation and scale, and co-added with the
    stacking weights from the derotation log (moons within one stack by S/N^2). A derotated
    image's moons come from the reference frame only, so the image itself shows just that
    frame's blur; the stacks together show the blur of the combination - and a moon too faint
    in any single stack adds up over the stacks."""
    from derot.core.io.images import read_image
    from derot.core.measure.model import load_sidecar, sidecar_path

    p = Path(path)
    log = derotation_log(p)
    r = _psf_radius(radius, seeing_sigma)
    info = PsfInfo("moon", radius_px=r)
    if log is None:
        info.note = "not a derotated image"
        return None, info
    key = (str(p), p.stat().st_mtime, r, out_m.eq_radius_px, out_m.rotation_deg, out_m.mirrored)
    if key in _STACK_CACHE:
        return _STACK_CACHE[key]
    spots: list[Spot] = []
    weights: list[float] = []
    names: set[str] = set()
    used_stacks = missing = 0
    for fr in log["frames"]:
        src = find_source(p, str(fr.get("image", "")))
        sc = sidecar_path(src) if src is not None else None
        if src is None or sc is None or not sc.exists():
            missing += 1
            continue
        sm = load_sidecar(sc)
        img, _ = ops.to_float(read_image(src).data)
        # the cut-out radius in the source's pixels (the output may be resampled)
        r_src = max(4, round(r * sm.eq_radius_px / max(out_m.eq_radius_px, 1e-6)))
        good, verdicts = moon_spots(img, sm, r_src)
        info.candidates += [dict(v, stack=src.name) for v in verdicts]
        if not good:
            continue
        used_stacks += 1
        w_stack = float(fr.get("mean_weight", fr.get("quality", 1.0)) or 1.0)
        tot = sum(sp.snr**2 for sp, _ in good)
        for sp, name in good:
            names.add(name)
            # each channel to flux 1 (its noise with it), then into the output's orientation and
            # scale (reorient_kernel keeps the flux at 1)
            flux = [_core_flux(c) for c in sp.chans]
            noises = [n / f for n, f in zip(sp.noises, flux, strict=True)]
            chans = [
                reorient_kernel(np.asarray(c / f, np.float32), sm, out_m, normalise=False)
                for c, f in zip(sp.chans, flux, strict=True)
            ]
            size = chans[0].shape[0]
            if size != 2 * r + 1:  # bring every cut-out to the output radius
                pad = (2 * r + 1 - size) // 2
                chans = [np.pad(c, pad) if pad > 0 else c[-pad:pad, -pad:pad] for c in chans]
            spots.append(
                Spot([np.asarray(c, np.float64) for c in chans], noises, sp.snrs, sp.x, sp.y)
            )
            weights.append(w_stack * sp.snr**2 / tot)
    if not spots:
        info.note = "no usable moon in the source stacks" + (
            f" ({missing} not found)" if missing else ""
        )
        _STACK_CACHE[key] = (None, info)
        return None, info
    combined = combine_spots(spots, weights)
    info.moons = sorted(names)
    info.stacks = used_stacks
    kern, info = _finish_info(info, combined)
    if kern is not None:
        info.note = f"{used_stacks} of {len(log['frames'])} stacks" + (
            f" ({missing} not found)" if missing else ""
        )
    _STACK_CACHE[key] = (kern, info)
    if len(_STACK_CACHE) > 32:
        _STACK_CACHE.pop(next(iter(_STACK_CACHE)))
    return kern, info
