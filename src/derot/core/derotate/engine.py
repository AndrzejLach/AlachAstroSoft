"""Derotate and stack measured images of one planet to a single reference epoch.

For every output pixel on the planet's disc at the reference epoch we find the body-fixed point
it shows (exact orthographic projection, longitude system S), carry it to every source image's
epoch (fixed in S, so the planet's rotation is undone), sample the source there and take a
weighted mean:
  weight = (fit quality x sharpness) x limb feather (emission cosine in that source)
           x visibility x (not a moon or moon shadow on the disc)
Each source is brightness-matched to the reference frame before stacking. Everything off the
disc - sky, moons, Saturn's rings - comes from the reference frame (the source nearest the
reference epoch), so moons sit at their real positions and cannot ghost. The globe is blended
into that frame across a soft limb zone, and for Saturn the near half of the rings is kept on
top of the globe.
"""

from __future__ import annotations

import dataclasses
import itertools
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.derotate.project import (
    FrameGeometry,
    body_to_pixels,
    frame_geometry,
    pixels_to_body,
)
from derot.core.ephem.bodies import MOONS, Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.moons import moon_positions
from derot.core.ephem.rings import saturn_rings
from derot.core.ephem.rotation import (
    IAU,
    JUPITER_II,
    SATURN_III,
    VENUS_CLOUDS,
    LongitudeSystem,
)
from derot.core.measure.model import Measurement

Arr = NDArray[np.float64]


def default_derotation_system(planet: Planet) -> LongitudeSystem:
    if planet is Planet.JUPITER:
        return JUPITER_II
    if planet is Planet.SATURN:
        return SATURN_III
    if planet is Planet.VENUS:
        return VENUS_CLOUDS
    return IAU


@dataclass
class Frame:
    data: NDArray[Any]  # H x W or H x W x 3
    meas: Measurement
    name: str = ""


@dataclass
class DerotateOptions:
    view: str = "corrected"  # corrected: unmirrored, planet axis up | captured: as the reference
    size: tuple[int, int] | None = None  # output (width, height); None: reference size
    # image scale of the output (px per arcsec); None: the reference frame's. Set to share one
    # output frame between filter sets (UV and IR derotated onto the same disc)
    scale_px_per_arcsec: float | None = None
    system: LongitudeSystem | None = None
    feather: tuple[float, float] = (0.12, 0.40)  # mu range over which a source fades in
    limb_blend: tuple[float, float] = (0.04, 0.18)  # mu range where the globe meets the ref frame
    moon_mask_px: float = 4.0  # margin around on-disc moons and shadows
    stack_background: bool = True  # stack sky and rings too (aligned on the sky)
    limb_darkening: float | None = None  # Minnaert-like exponent k; None: fit on the reference
    min_weight: float = 1e-3
    align_rgb: bool = True  # align R and B to G in every source stack first (dispersion)
    ld_fit_mu_min: float = 0.15  # fit the limb-darkening exponent from this mu inward
    # Power model only: fade the mu**k correction out toward the limb (mu range). Near the
    # limb the seeing blur, not geometry, sets the brightness; full mu**k correction there -
    # weighted toward sources seeing the point farther from their limb - left a dark ring just
    # inside the limb on soft (raw) stacks (2026-11-28, Saturn 2026-11-27). The default
    # "profile" model fixes that properly (measured falloff near the limb).
    # "auto": within ~half a blur width of the limb (blur measured on the reference frame's
    # limb profile, see auto_ld_taper); a (lo, hi) mu range; or None: full correction.
    ld_taper: tuple[float, float] | str | None = "auto"
    # "profile": correct each sample by the reference frame's own brightness-vs-mu curve
    # (limb darkening AND that image's blur); "power": I ~ mu**k (the fade above applies).
    ld_model: str = "profile"


@dataclass
class DerotateResult:
    image: NDArray[np.float32]  # same channel count as the input, 0..65535 scale
    measurement: Measurement  # describes the output image at the reference epoch
    coverage: NDArray[np.float32]  # summed weight per pixel (0 off the disc)
    log: dict[str, Any] = field(default_factory=dict)


def _smoothstep(x: Arr, a: float, b: float) -> Arr:
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    out: Arr = t * t * (3 - 2 * t)
    return out


def _sample(
    img: NDArray[Any], mx: NDArray[Any], my: NDArray[Any], shape: tuple[int, int]
) -> NDArray[np.float32]:
    """Bicubic sample of img at float pixel coords (pixel-centre origin), reshaped to shape."""
    h, w = shape
    mapx = mx.reshape(h, w).astype(np.float32)
    mapy = my.reshape(h, w).astype(np.float32)
    src = img.astype(np.float32)
    out = cv2.remap(
        src,
        mapx,
        mapy,
        interpolation=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    return np.asarray(out, dtype=np.float32)


def output_measurement(
    ref: Measurement, epoch: Time, opts: DerotateOptions, size: tuple[int, int]
) -> Measurement:
    g = planet_geometry(ref.target, epoch)
    w, h = size
    if opts.view == "captured":
        mirrored, rotation = ref.mirrored, ref.rotation_deg
        cx, cy = ref.center_x, ref.center_y
    else:  # unmirrored, the planet's north pole straight up (WinJUPOS-style output)
        mirrored, rotation = False, -g.pole_pa_deg
        cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    scale = opts.scale_px_per_arcsec or ref.eq_radius_px / (
        ref.ephemeris.get("eq_diameter_arcsec", g.eq_diameter_arcsec) / 2
    )
    return Measurement(
        target=ref.target,
        time=epoch,
        time_source="derotation reference",
        center_x=cx,
        center_y=cy,
        eq_radius_px=scale * g.eq_radius_arcsec,
        rotation_deg=rotation,
        mirrored=mirrored,
        apparent_flattening=g.apparent_flattening,
        pole_pa_deg=g.pole_pa_deg,
        method="derotated",
        image_size=(w, h),
        ephemeris={
            "cm": {k: round(v, 3) for k, v in g.cm_deg.items()},
            "de": round(g.de_centric_deg, 4),
            "eq_diameter_arcsec": g.eq_diameter_arcsec,
        },
    )


def fit_limb_darkening(values: Arr, mu: Arr, mu_min: float = 0.15) -> float:
    """Fit I = I0 * mu**k on the disc (median per mu bin, log-log slope), from mu_min inward:
    closer to the limb the seeing blur, not limb darkening, sets the falloff."""
    edges = np.linspace(mu_min, 1.0, 12)
    xs, ys = [], []
    for a, b in itertools.pairwise(edges):
        sel = (mu >= a) & (mu < b)
        if sel.sum() > 30:
            med = float(np.median(values[sel]))
            if med > 0:
                xs.append(math.log((a + b) / 2))
                ys.append(math.log(med))
    if len(xs) < 4:
        return 0.0
    k = float(np.polyfit(xs, ys, 1)[0])
    return float(np.clip(k, 0.0, 1.5))


def limb_blur_px(img: NDArray[Any], m: Measurement) -> float:
    """Edge blur (Gaussian sigma, px) of the limb in ``img``, from the OUTER side of the
    brightness gradient across the limb (azimuthally averaged, away from Saturn's ring band):
    outside the limb only seeing blur shapes it, while inside limb darkening adds its own
    falloff. sigma = distance from the gradient peak to where it falls to exp(-1/2)."""
    from scipy import ndimage

    lum = img.mean(axis=2) if img.ndim == 3 else img
    r_px = m.eq_radius_px
    step = 0.25 / max(r_px, 1.0)  # quarter-pixel samples
    rs = np.arange(0.8, 1.3, step)
    fl = 1.0 - m.apparent_flattening
    ang = np.linspace(0, 2 * math.pi, 90, endpoint=False)
    if m.target is Planet.SATURN:
        ang = ang[np.abs(np.sin(ang)) > 0.6]
    prof = []
    for r in rs:
        x, y = m.planet_to_image(r * np.cos(ang), r * fl * np.sin(ang))
        prof.append(
            float(
                ndimage.map_coordinates(
                    lum.astype(np.float64), [np.asarray(y), np.asarray(x)], order=1, mode="nearest"
                ).mean()
            )
        )
    g = -np.gradient(ndimage.gaussian_filter1d(np.array(prof), 2.0))
    near = (rs > 0.9) & (rs < 1.1)
    if not near.any() or g[near].max() <= 0:
        return 0.0
    i0 = int(np.flatnonzero(near)[np.argmax(g[near])])
    level = g[i0] * math.exp(-0.5)
    out = np.flatnonzero(g[i0:] < level)
    if not out.size:
        return 0.0
    return float((rs[i0 + out[0]] - rs[i0]) * r_px)


LD_TAPER_BLUR_WIDTHS = 0.5  # tuned on sharp synthetic truth + Saturn 2026-11-27 raw stacks


def auto_ld_taper(
    blur_px: float, r_px: float, widths: float | None = None
) -> tuple[float, float] | None:
    """mu range over which to fade the limb-darkening correction: from ``widths`` blur widths
    inside the limb (full correction) to half that (none). Near the limb a small step in
    radius is a large step in mu, so half a blur width already covers the zone where blur,
    not limb darkening, sets the brightness; sharp large discs get almost no fade."""
    if blur_px <= 0 or r_px <= 0:
        return None
    w = min((widths or LD_TAPER_BLUR_WIDTHS) * blur_px / r_px, 0.6)

    def mu_at(depth: float) -> float:
        return math.sqrt(max(0.0, 1.0 - (1.0 - depth) ** 2))

    lo, hi = mu_at(w / 2), mu_at(w)
    return (lo, hi) if hi - lo > 1e-3 else None


def brightness_profile(values: Arr, mu: Arr, bins: int = 40) -> tuple[Arr, Arr]:
    """Median brightness per mu bin (monotone toward the centre), as (mu, brightness)."""
    edges = np.linspace(0.0, 1.0, bins + 1)
    centres, meds = [], []
    for a, b in itertools.pairwise(edges):
        sel = (mu >= a) & (mu < b)
        if sel.sum() > 20:
            centres.append((a + b) / 2)
            meds.append(float(np.median(values[sel])))
    if len(centres) < 4:
        return np.array([0.0, 1.0]), np.array([1.0, 1.0])
    prof = np.maximum.accumulate(np.array(meds))  # brighter toward the centre, never less
    prof = np.maximum(prof, 0.02 * float(prof.max()))
    return np.array(centres), prof


def limb_profile(
    values: Arr, mu: Arr, k: float, blur_px: float, r_px: float, widths: float = 3.0
) -> tuple[Arr, Arr]:
    """Brightness-vs-mu model for the correction: I ~ mu**k across the disc, and within
    ``widths`` blur widths of the limb the measured falloff (limb darkening + this image's
    blur), blended smoothly. The interior keeps the clean power law (bands on the planet
    must not bend it); the limb gets what the image really shows."""
    mus = np.linspace(0.0, 1.0, 201)
    model = np.clip(mus, 0.02, 1.0) ** k
    c, meas = brightness_profile(values, mu)
    inner = c > 0.5
    scale = float(np.median(meas[inner] / np.clip(c[inner], 0.02, 1) ** k)) if inner.any() else 1.0
    measured = np.interp(mus, c, meas) / max(scale, 1e-9)
    depth = min(widths * max(blur_px, 0.0) / max(r_px, 1.0), 0.6)
    mu_hi = math.sqrt(max(0.0, 1.0 - (1.0 - depth) ** 2))
    w = 1.0 - _smoothstep(mus, 0.6 * mu_hi, mu_hi) if mu_hi > 1e-3 else np.zeros_like(mus)
    prof = model * (1.0 - w) + np.clip(measured, 0.02, 1.5) * w
    return mus, np.maximum(prof, 0.02)


def _moon_mask(fg_meas: Measurement, shape: tuple[int, int], margin: float) -> NDArray[np.bool_]:
    """Pixels covered by moons in transit or their shadows on the disc (this frame)."""
    h, w = shape
    mask = np.zeros((h, w), dtype=bool)
    if fg_meas.target not in MOONS:
        return mask
    g, moons = moon_positions(fg_meas.target, fg_meas.time)
    scale = fg_meas.eq_radius_px / g.eq_radius_arcsec
    ys, xs = np.ogrid[0:h, 0:w]
    km_per_arcsec = g.distance_au * 149_597_870.7 / 206_264.806
    for mo, data in zip(moons, MOONS[fg_meas.target], strict=True):
        r_px = data.radius_km / km_per_arcsec * scale + margin
        spots = []
        if mo.in_transit:
            spots.append((mo.offset.east_arcsec, mo.offset.north_arcsec))
        if mo.shadow is not None:
            spots.append((mo.shadow.east_arcsec, mo.shadow.north_arcsec))
        for e, n in spots:
            x, y = fg_meas.sky_to_image(e, n, scale)
            mask |= (xs - float(x)) ** 2 + (ys - float(y)) ** 2 <= r_px**2
    return mask


def _moon_spots_out(
    frame_meas: Measurement, out_m: Measurement, shape: tuple[int, int], margin: float
) -> NDArray[np.bool_]:
    """Output-grid pixels near every moon (and on-disc shadow) as seen at frame_meas.time."""
    h, w = shape
    mask = np.zeros((h, w), dtype=bool)
    if frame_meas.target not in MOONS:
        return mask
    g, moons = moon_positions(frame_meas.target, frame_meas.time)
    scale = out_m.eq_radius_px / g.eq_radius_arcsec
    km_per_arcsec = g.distance_au * 149_597_870.7 / 206_264.806
    ys, xs = np.ogrid[0:h, 0:w]
    for mo, data in zip(moons, MOONS[frame_meas.target], strict=True):
        r_px = data.radius_km / km_per_arcsec * scale + margin
        spots = [(mo.offset.east_arcsec, mo.offset.north_arcsec)]
        if mo.shadow is not None:
            spots.append((mo.shadow.east_arcsec, mo.shadow.north_arcsec))
        for e_, n_ in spots:
            x, y = out_m.sky_to_image(e_, n_, scale)
            if -50 < float(x) < w + 50 and -50 < float(y) < h + 50:
                mask |= (xs - float(x)) ** 2 + (ys - float(y)) ** 2 <= r_px**2
    return mask


def ring_front_mask(m: Measurement, shape: tuple[int, int]) -> NDArray[np.bool_]:
    """Saturn: pixels where the near half of the rings lies in front of the globe."""
    h, w = shape
    ys, xs = np.mgrid[0:h, 0:w].astype(float)
    px, py = m.image_to_planet(xs, ys)
    rg = saturn_rings(planet_geometry(Planet.SATURN, m.time))
    sb = max(abs(math.sin(math.radians(rg.b_earth_deg))), 1e-6)
    rho = np.sqrt(px**2 + (py / sb) ** 2)
    inner, outer = rg.edges[0].semi_major_radii, rg.edges[-1].semi_major_radii
    near = py * np.sign(rg.b_earth_deg) < 0
    disc = px**2 + (py / (1 - m.apparent_flattening)) ** 2 < 1.02
    out: NDArray[np.bool_] = (rho > inner - 0.02) & (rho < outer + 0.02) & near & disc
    return out


@dataclass
class _FramePlan:
    name: str
    meas: Measurement
    shape: tuple[int, int]  # (h, w) of the source
    px: NDArray[np.float32]  # source pixel for every on-disc output pixel
    py: NDArray[np.float32]
    mu: NDArray[np.float32]  # emission cosine in the source
    weight: NDArray[np.float32]  # quality x sharpness x feather x visibility x not-a-moon
    bg: tuple[NDArray[np.float32], NDArray[np.float32], NDArray[np.float32]] | None = None


@dataclass
class DerotationPlan:
    """All geometry of one derotation: depends only on the measurements, never on pixels, so
    the same plan derotates the raw stacks and their sharpened twins identically."""

    planet: Planet
    system: LongitudeSystem
    opts: DerotateOptions
    epoch: Time
    out_m: Measurement
    shape: tuple[int, int]  # output (h, w)
    on_idx: NDArray[np.intp]
    mu_out: Arr
    order: list[int]  # input index of each planned frame, reference first
    frames: list[_FramePlan]
    ref_map: tuple[NDArray[np.float32], NDArray[np.float32], NDArray[np.bool_]]
    keep_ref: NDArray[np.float32]  # soft mask where the reference frame wins (full grid)


def plan_derotation(
    metas: list[Measurement],
    shapes: list[tuple[int, int]],
    epoch: Time,
    opts: DerotateOptions | None = None,
    names: list[str] | None = None,
) -> DerotationPlan:
    """Geometry for derotating frames with these measurements and (h, w) sizes."""
    if not metas:
        raise ValueError("no frames to derotate")
    opts = opts or DerotateOptions()
    names = names or [m.image for m in metas]
    planet = metas[0].target
    if any(m.target is not planet for m in metas):
        raise ValueError("all frames must show the same planet")
    system = opts.system or default_derotation_system(planet)

    # reference frame: nearest in time (quality breaks near-ties)
    def ref_key(i: int) -> float:
        m = metas[i]
        return float(abs((m.time - epoch).sec)) - 30.0 * (m.quality or 0.0)

    ri = min(range(len(metas)), key=ref_key)
    ref_m = metas[ri]
    rh, rw = shapes[ri]
    w, h = opts.size or (rw, rh)
    out_m = output_measurement(ref_m, epoch, opts, (w, h))

    # output grid -> body points at the reference epoch
    fg_out = frame_geometry(out_m, system)
    ys, xs = np.mgrid[0:h, 0:w].astype(float)
    b, on, mu_out = pixels_to_body(fg_out, xs.ravel(), ys.ravel())
    on_idx = np.flatnonzero(on)

    # where the reference frame is sampled for the off-disc scene
    e, n = out_m.image_to_sky(xs.ravel(), ys.ravel(), out_m.eq_radius_px)
    rx, ry = (np.asarray(v) for v in ref_m.sky_to_image(e, n, ref_m.eq_radius_px))
    outside_ref = ((rx < 0) | (ry < 0) | (rx > rw - 1) | (ry > rh - 1)).reshape(h, w)
    ref_map = (rx.astype(np.float32), ry.astype(np.float32), outside_ref)

    order = [ri] + [i for i in range(len(metas)) if i != ri]
    ref_moon_spots = (
        _moon_spots_out(ref_m, out_m, (h, w), opts.moon_mask_px + 3)
        if len(metas) > 1 and opts.stack_background
        else None
    )
    frames: list[_FramePlan] = []
    for i in order:
        m = metas[i]
        fh, fw = shapes[i]
        fg = frame_geometry(m, system)
        px, py, mu = body_to_pixels(fg, b[on_idx])
        mapx = np.full(h * w, -10.0)
        mapy = np.full(h * w, -10.0)
        mapx[on_idx], mapy[on_idx] = px, py
        inside = (mapx > 1) & (mapy > 1) & (mapx < fw - 2) & (mapy < fh - 2)
        mu_full = np.zeros(h * w)
        mu_full[on_idx] = mu
        base_w = m.fit.get("weight")  # fit quality x relative sharpness
        if base_w is None:
            base_w = m.quality if m.quality is not None else 0.7
        weight = float(base_w) * _smoothstep(mu_full, *opts.feather) * inside
        moons = _moon_mask(m, (fh, fw), opts.moon_mask_px)
        if moons.any():
            hit = _sample(moons.astype(np.float32), mapx, mapy, (h, w)).ravel() > 0.25
            weight[hit] = 0.0
        bg = None
        if ref_moon_spots is not None and i != ri:
            bx, by = (np.asarray(v) for v in m.sky_to_image(e, n, m.eq_radius_px))
            ok = ((bx > 1) & (by > 1) & (bx < fw - 2) & (by < fh - 2)).reshape(h, w)
            spots = ref_moon_spots | _moon_spots_out(m, out_m, (h, w), opts.moon_mask_px + 3)
            # soft-edged exclusion so the reference-only patch around a moon has no hard border
            soft = cv2.GaussianBlur(spots.astype(np.float32), (0, 0), 2.0)
            q = m.quality if m.quality is not None else 0.7
            wq = ok * q * np.clip(1.0 - 2.0 * soft, 0.0, 1.0)
            bg = (bx.astype(np.float32), by.astype(np.float32), wq.astype(np.float32))
        frames.append(
            _FramePlan(
                names[i],
                m,
                (fh, fw),
                np.asarray(px, np.float32),
                np.asarray(py, np.float32),
                np.asarray(mu, np.float32),
                weight[on_idx].astype(np.float32),
                bg,
            )
        )

    # keep the reference frame where it must win: moons/shadows on the disc, Saturn's near rings
    keep = _moon_mask(out_m, (h, w), opts.moon_mask_px)
    if planet is Planet.SATURN:
        keep |= ring_front_mask(out_m, (h, w))
    keep_ref: NDArray[np.float32] = np.zeros(h * w, np.float32)
    if keep.any():
        keep_ref = np.asarray(
            cv2.GaussianBlur(keep.astype(np.float32), (0, 0), 1.0), np.float32
        ).ravel()
    return DerotationPlan(
        planet,
        system,
        opts,
        epoch,
        out_m,
        (h, w),
        on_idx,
        mu_out,
        order,
        frames,
        ref_map,
        keep_ref,
    )


@dataclass
class Calibration:
    """The two pixel-dependent choices of a render (limb-darkening exponent, per-frame
    brightness gains). Fitted on the main input and reused for its twin."""

    k_ld: float
    gains: list[list[float]]  # per planned frame (reference first), per channel
    taper: tuple[float, float] | None = None  # limb-darkening fade (mu range)


def render(
    plan: DerotationPlan,
    datas: list[NDArray[Any]],
    calib: Calibration | None = None,
    progress: Callable[[str], None] | None = None,
) -> tuple[DerotateResult, Calibration]:
    """Derotate ``datas`` (in the order of the measurements given to plan_derotation)."""
    opts, (h, w), on_idx, mu_out = plan.opts, plan.shape, plan.on_idx, plan.mu_out
    if len(datas) != len(plan.frames):
        raise ValueError("one image per planned frame")
    for fp, i in zip(plan.frames, plan.order, strict=True):
        if tuple(datas[i].shape[:2]) != fp.shape:
            raise ValueError(f"{fp.name}: image size differs from the planned frame")
    ref_data = datas[plan.order[0]]
    channels = 1 if ref_data.ndim == 2 else ref_data.shape[2]

    # reference frame resampled into the output view (background, moons, rings, limb)
    rx, ry, outside_ref = plan.ref_map
    background = _sample(ref_data, rx, ry, (h, w))
    if background.ndim == 2:
        background = background[..., None]
    if outside_ref.any():
        corners = np.concatenate(
            [
                ref_data[:8, :8].reshape(-1, channels),
                ref_data[-8:, -8:].reshape(-1, channels),
            ]
        ).astype(np.float32)
        background[outside_ref] = np.median(corners, axis=0)

    # stack the off-disc scene (sky, Saturn's rings) over all frames, aligned on the sky: it
    # does not rotate. Around moons only the reference frame counts, so moons cannot ghost.
    if any(fp.bg is not None for fp in plan.frames):
        bg_acc = background.astype(np.float64)
        bg_w = np.ones((h, w))
        for fp, i in zip(plan.frames, plan.order, strict=True):
            if fp.bg is None:
                continue
            bx, by, wq = fp.bg
            samp = _sample(datas[i], bx, by, (h, w))
            samp = samp[..., None] if samp.ndim == 2 else samp
            bg_acc += wq[..., None] * samp
            bg_w += wq
        background = (bg_acc / bg_w[..., None]).astype(np.float32)

    # limb darkening: a surface point looks dimmer near the limb; correct each source sample by
    # (mu_out / mu_source) ** k so points seen at different emission angles agree
    if calib is not None:
        k_ld = calib.k_ld
    elif opts.limb_darkening is not None:
        k_ld = opts.limb_darkening
    else:
        bg_flat = background.reshape(h * w, -1).mean(axis=1)
        k_ld = fit_limb_darkening(
            bg_flat[on_idx].astype(np.float64), mu_out[on_idx], opts.ld_fit_mu_min
        )
    taper: tuple[float, float] | None
    blur: float | None = None
    if calib is not None:
        taper = calib.taper
    elif opts.ld_taper == "auto":
        blur = limb_blur_px(ref_data, plan.frames[0].meas)
        taper = auto_ld_taper(blur, plan.frames[0].meas.eq_radius_px)
    else:
        taper = opts.ld_taper if not isinstance(opts.ld_taper, str) else None
    profile: tuple[Arr, Arr] | None = None
    if opts.ld_model == "profile" and opts.limb_darkening is None:
        # measured on each render's own data: the sharpened twins fall off differently
        bg_lum = background.reshape(h * w, -1).mean(axis=1)
        own_blur = limb_blur_px(ref_data, plan.frames[0].meas)
        blur = own_blur if blur is None else blur
        profile = limb_profile(
            bg_lum[on_idx].astype(np.float64),
            mu_out[on_idx],
            k_ld,
            own_blur,
            plan.frames[0].meas.eq_radius_px,
        )
    acc = np.zeros((h * w, channels), dtype=np.float64)
    wsum = np.zeros(h * w, dtype=np.float64)
    log_frames = []
    gains_used: list[list[float]] = []
    ref_vals: NDArray[np.float64] | None = None
    for k, (fp, i) in enumerate(zip(plan.frames, plan.order, strict=True)):
        if progress:
            progress(f"[{k + 1}/{len(plan.frames)}] {fp.name or fp.meas.image}")
        mapx = np.full(h * w, -10.0, np.float32)
        mapy = np.full(h * w, -10.0, np.float32)
        mapx[on_idx], mapy[on_idx] = fp.px, fp.py
        vals = _sample(datas[i], mapx, mapy, (h, w)).reshape(h * w, -1).astype(np.float64)
        if profile is not None:  # measured brightness curve: limb darkening + blur together
            mu_src = fp.mu.astype(np.float64)
            ratio = np.ones(h * w)
            ratio[on_idx] = np.interp(mu_out[on_idx], *profile) / np.interp(mu_src, *profile)
            vals *= np.clip(ratio, 0.2, 5.0)[:, None]
        elif k_ld > 0:
            ratio = np.ones(h * w)
            mu_src = fp.mu.astype(np.float64)
            k_eff: Any = k_ld
            if taper is not None:  # no correction where blur, not geometry, rules
                k_eff = k_ld * _smoothstep(np.minimum(mu_out[on_idx], mu_src), *taper)
            ratio[on_idx] = (np.clip(mu_out[on_idx], 0.02, 1) / np.clip(mu_src, 0.05, 1)) ** k_eff
            vals *= np.clip(ratio, 0.2, 5.0)[:, None]
        weight = np.zeros(h * w)
        weight[on_idx] = fp.weight
        # brightness match to the reference frame over well-seen pixels
        gain = np.ones(channels)
        if calib is not None:
            gain[:] = calib.gains[k]
        elif ref_vals is None:
            ref_vals = vals
        else:
            mu_full = np.zeros(h * w)
            mu_full[on_idx] = fp.mu
            good = (weight > 0.2) & (mu_full > 0.5) & (wsum > 0)
            if good.sum() > 50:
                for c in range(channels):
                    den = np.median(vals[good, c])
                    if den > 0:
                        gain[c] = float(np.median(ref_vals[good, c]) / den)
        gains_used.append([float(g) for g in gain])
        acc += weight[:, None] * vals * gain
        wsum += weight
        log_frames.append(
            {
                "image": fp.name or fp.meas.image,
                "time": str(fp.meas.time.utc.isot),
                "dt_min": round((fp.meas.time - plan.epoch).sec / 60.0, 2),
                "quality": fp.meas.quality,
                "gain": [round(g, 4) for g in gain],
                "mean_weight": round(float(fp.weight.mean()) if fp.weight.size else 0.0, 4),
            }
        )

    stack = np.where(
        wsum[:, None] > opts.min_weight,
        acc / np.maximum(wsum, 1e-12)[:, None],
        background.reshape(h * w, -1),
    )
    alpha = _smoothstep(mu_out, *opts.limb_blend) * (wsum > opts.min_weight)
    alpha = alpha * (1.0 - np.clip(plan.keep_ref * 1.5, 0, 1))
    final = alpha[:, None] * stack + (1 - alpha[:, None]) * background.reshape(h * w, -1)
    img = final.reshape(h, w, channels).astype(np.float32)
    if channels == 1:
        img = img[..., 0]
    out_m = dataclasses.replace(plan.out_m, fit={}, ephemeris=dict(plan.out_m.ephemeris))
    ref = plan.frames[0]
    span = [fp.meas.time for fp in plan.frames]
    out_m.fit = {
        "system": plan.system.name,
        "frames": len(plan.frames),
        "reference_frame": ref.name or ref.meas.image,
        "span_min": round((max(span) - min(span)).sec / 60.0, 2),
    }
    out_m.quality = None
    result = DerotateResult(
        image=img,
        measurement=out_m,
        coverage=wsum.reshape(h, w).astype(np.float32),
        log={
            "epoch": str(plan.epoch.utc.isot),
            "system": plan.system.name,
            "view": opts.view,
            "limb_darkening_k": round(k_ld, 3),
            "limb_blur_px": None if blur is None else round(blur, 2),
            "limb_model": "profile" if profile is not None else "power",
            "limb_darkening_taper_mu": None if taper is None else [round(v, 3) for v in taper],
            "reference_frame": ref.name or ref.meas.image,
            "frames": log_frames,
        },
    )
    return result, Calibration(float(k_ld), gains_used, taper)


def derotate(
    frames: list[Frame],
    epoch: Time,
    opts: DerotateOptions | None = None,
    progress: Callable[[str], None] | None = None,
) -> DerotateResult:
    if not frames:
        raise ValueError("no frames to derotate")
    plan = plan_derotation(
        [f.meas for f in frames],
        [(int(f.data.shape[0]), int(f.data.shape[1])) for f in frames],
        epoch,
        opts,
        [f.name for f in frames],
    )
    return render(plan, [f.data for f in frames], progress=progress)[0]


def to_uint16(img: NDArray[np.float32], like: NDArray[Any]) -> NDArray[Any]:
    """Convert back to the input's dtype range."""
    if like.dtype == np.uint8:
        return np.clip(img, 0, 255).round().astype(np.uint8)
    return np.clip(img, 0, 65535).round().astype(np.uint16)


__all__ = [
    "Calibration",
    "DerotateOptions",
    "DerotateResult",
    "DerotationPlan",
    "Frame",
    "FrameGeometry",
    "default_derotation_system",
    "derotate",
    "output_measurement",
    "plan_derotation",
    "render",
    "to_uint16",
]
