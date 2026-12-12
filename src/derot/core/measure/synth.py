"""Synthetic planet images with exactly known geometry, for tests and demos.

Renders an oblate disc with limb darkening, optional phase (terminator), latitude bands,
Saturn-style rings with globe/ring occlusion, point-like moons, seeing blur and noise.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from derot.core.measure.model import Measurement


@dataclass
class SynthOptions:
    width: int = 640
    height: int = 480
    limb_darkening: float = 0.45  # I = mu ** k
    bands: int = 0  # number of latitude band pairs (Jupiter ~ 6)
    band_contrast: float = 0.25
    phase_angle_deg: float = 0.0
    bright_limb_pa_deg: float = 90.0  # sky PA of the sunlit limb
    minnaert_k: float = 0.7  # solar-incidence exponent of the shading (1 = Lambert)
    sun_shading: bool = False  # render_textured: Minnaert mu0^k mu^(k-1), Sun from the ephemeris
    ring_b_deg: float | None = None  # Saturn ring opening (None = no rings)
    ring_inner: float = 1.24  # in equatorial radii
    ring_outer: float = 2.27
    moons: list[tuple[float, float]] = field(default_factory=list)  # (east, north) in radii
    blur_sigma_px: float = 1.5
    noise: float = 0.01  # gaussian sigma relative to peak
    background: float = 0.02
    seed: int = 0


def render(m: Measurement, opt: SynthOptions) -> NDArray[np.uint16]:
    h, w = opt.height, opt.width
    ys, xs = np.mgrid[0:h, 0:w].astype(float)
    # supersample 2x2 for clean edges
    img = np.zeros((h, w))
    for dy in (-0.25, 0.25):
        for dx in (-0.25, 0.25):
            img += _shade(m, opt, xs + dx, ys + dy)
    img /= 4.0
    for e, n in opt.moons:
        mx, my = m.sky_to_image(e, n, m.eq_radius_px)
        img += 0.5 * np.exp(-((xs - mx) ** 2 + (ys - my) ** 2) / (2 * 1.2**2))
    img = ndimage.gaussian_filter(img, opt.blur_sigma_px) if opt.blur_sigma_px > 0 else img
    rng = np.random.default_rng(opt.seed)
    img = img + opt.background + rng.normal(0, opt.noise, img.shape)
    img = np.clip(img / 1.2, 0, 1)
    gray = (img * 65535).astype(np.uint16)
    rgb: NDArray[np.uint16] = np.stack([gray, gray, gray], axis=-1)
    return rgb


def _shade(
    m: Measurement, opt: SynthOptions, xs: NDArray[np.float64], ys: NDArray[np.float64]
) -> NDArray[np.float64]:
    px, py = m.image_to_planet(xs, ys)  # planet frame, equatorial radii
    k = 1.0 - m.apparent_flattening
    r2 = px**2 + (py / k) ** 2
    disc = r2 < 1.0
    mu = np.sqrt(np.clip(1.0 - r2, 0, 1))
    globe = np.where(disc, mu**opt.limb_darkening, 0.0)
    if opt.bands:
        lat = np.arcsin(np.clip(py / k, -1, 1))
        globe *= 1.0 - opt.band_contrast * 0.5 * (1 + np.cos(2 * opt.bands * lat))
    if opt.phase_angle_deg > 0:
        # sky-aligned unit-sphere normal (east, north, toward observer)
        p = math.radians(m.pole_pa_deg)
        e = px * math.cos(p) + py * math.sin(p)
        n = -px * math.sin(p) + py * math.cos(p)
        z = np.sqrt(np.clip(1 - e**2 - n**2, 0, 1))
        a, chi = math.radians(opt.phase_angle_deg), math.radians(opt.bright_limb_pa_deg)
        s = (math.sin(a) * math.sin(chi), math.sin(a) * math.cos(chi), math.cos(a))
        lit = e * s[0] + n * s[1] + z * s[2]
        # Minnaert-like shading relative to full phase: (mu0 / mu) ** k, so limb darkening
        # (mu ** limb_darkening) is unchanged at zero phase and the disc dims toward the
        # terminator where the solar incidence cosine mu0 -> 0
        globe *= np.clip(lit / np.maximum(z, 1e-6), 0, 1) ** opt.minnaert_k
    if opt.ring_b_deg is None:
        return globe
    sb = abs(math.sin(math.radians(opt.ring_b_deg)))
    rho = np.sqrt(px**2 + (py / max(sb, 1e-6)) ** 2)
    ring = (rho > opt.ring_inner) & (rho < opt.ring_outer)
    ring_i = np.where(ring, 0.75, 0.0)
    near = py * np.sign(opt.ring_b_deg) < 0  # the half of the ring between globe and observer
    out = np.where(disc & ~(ring & near), globe, 0.0)
    out = np.where(ring & (near | ~disc), ring_i, out)
    return out


def spotty_texture(
    seed: int = 3, n_spots: int = 40, bands: int = 6
) -> Callable[[NDArray[np.float64], NDArray[np.float64]], NDArray[np.float64]]:
    """A deterministic planet surface: latitude bands plus dark/bright oval spots fixed in
    system longitude. Returns f(lon_deg, lat_deg) -> relative brightness."""
    rng = np.random.default_rng(seed)
    lons = rng.uniform(0, 360, n_spots)
    lats = rng.uniform(-60, 60, n_spots)
    sizes = rng.uniform(3, 9, n_spots)
    amps = rng.choice([-0.35, 0.3], n_spots)

    def f(lon: NDArray[np.float64], lat: NDArray[np.float64]) -> NDArray[np.float64]:
        out = 1.0 - 0.2 * 0.5 * (1 + np.cos(2 * bands * np.radians(lat)))
        for lo, la, sz, am in zip(lons, lats, sizes, amps, strict=True):
            dlon = (lon - lo + 180.0) % 360.0 - 180.0
            d2 = (dlon * np.cos(np.radians(la))) ** 2 + (lat - la) ** 2
            out = out + am * np.exp(-d2 / (2 * sz**2))
        result: NDArray[np.float64] = np.clip(out, 0.05, None)
        return result

    return f


def render_textured(
    m: Measurement,
    texture: Callable[[NDArray[np.float64], NDArray[np.float64]], NDArray[np.float64]],
    system: Any,
    opt: SynthOptions,
) -> NDArray[np.uint16]:
    """Render a planet whose surface (texture in system longitude/latitude) rotates with the
    planet: the geometry comes from the ephemeris at m.time via the exact projection."""
    from derot.core.derotate.project import body_lonlat, frame_geometry, pixels_to_body
    from derot.core.ephem.bodies import PLANETS

    fg = frame_geometry(m, system)
    sun = None
    if opt.sun_shading:
        from derot.core.maps.build import _mu0, _sun_body

        sun = _sun_body(m, fg.body)
        kf = fg.k
        km = (opt.limb_darkening + 1.0) / 2.0  # equals mu ** limb_darkening at zero phase
    h, w = opt.height, opt.width
    acc = np.zeros(h * w)
    ys0, xs0 = np.mgrid[0:h, 0:w].astype(float)
    for dy in (-0.25, 0.25):
        for dx in (-0.25, 0.25):
            b, on, mu = pixels_to_body(fg, (xs0 + dx).ravel(), (ys0 + dy).ravel())
            lon, lat = body_lonlat(b, PLANETS[m.target].east_positive)
            mu1 = np.clip(mu, 1e-6, 1)
            if sun is None:
                shade = mu1**opt.limb_darkening
            else:
                # Minnaert diverges at the sunlit limb for k < 1: hold mu above 0.05 there
                shade = np.clip(_mu0(b, sun, kf), 0, 1) ** km * np.maximum(mu1, 0.05) ** (km - 1.0)
            val = np.where(on, texture(lon, lat) * shade, 0.0)
            acc += val
    img = (acc / 4.0).reshape(h, w)
    for e, n in opt.moons:
        mx, my = m.sky_to_image(e, n, m.eq_radius_px)
        img += 0.5 * np.exp(-((xs0 - mx) ** 2 + (ys0 - my) ** 2) / (2 * 1.2**2))
    if opt.ring_b_deg is not None:  # rings over/behind the globe like render()
        px, py = m.image_to_planet(xs0, ys0)
        sb = abs(math.sin(math.radians(opt.ring_b_deg)))
        rho = np.sqrt(px**2 + (py / max(sb, 1e-6)) ** 2)
        ring = (rho > opt.ring_inner) & (rho < opt.ring_outer)
        disc = px**2 + (py / (1 - m.apparent_flattening)) ** 2 < 1
        near = py * np.sign(opt.ring_b_deg) < 0
        img = np.where(ring & (near | ~disc), 0.75, img)
    img = ndimage.gaussian_filter(img, opt.blur_sigma_px) if opt.blur_sigma_px > 0 else img
    rng = np.random.default_rng(opt.seed)
    img = np.clip((img + opt.background + rng.normal(0, opt.noise, img.shape)) / 1.4, 0, 1)
    gray = (img * 65535).astype(np.uint16)
    out: NDArray[np.uint16] = np.stack([gray, gray, gray], axis=-1)
    return out


def render_ringed(
    m: Measurement,
    texture: Callable[[NDArray[np.float64], NDArray[np.float64]], NDArray[np.float64]],
    ring_profile: Callable[[NDArray[np.float64]], NDArray[np.float64]],
    system: Any,
    opt: SynthOptions,
) -> NDArray[np.uint16]:
    """Saturn with rings in true 3D (tests of the ring map): the textured globe of
    render_textured, and rings in the equatorial plane whose brightness at radius r (equatorial
    radii) is ring_profile(r), opaque, hiding / hidden by the globe, dark in the globe's
    shadow. Ring points are found by intersecting each pixel's line of sight with z = 0."""
    from dataclasses import replace

    from derot.core.derotate.project import frame_geometry, pixels_to_body
    from derot.core.maps.build import _sun_body
    from derot.core.maps.ringmap import R_INNER, R_OUTER, ray_hits_spheroid

    base = replace(opt, ring_b_deg=None, blur_sigma_px=0.0, noise=0.0, background=0.0)
    globe = render_textured(m, texture, system, base)[..., 0].astype(np.float64) / 65535.0 * 1.4
    fg = frame_geometry(m, system)
    d = fg.body @ fg.toward_obs
    sun = _sun_body(m, fg.body)
    h, w = opt.height, opt.width
    ys0, xs0 = np.mgrid[0:h, 0:w].astype(float)
    ring_acc = np.zeros(h * w)
    cover = np.zeros(h * w)
    for dy in (-0.25, 0.25):
        for dx in (-0.25, 0.25):
            xs, ys = (xs0 + dx).ravel(), (ys0 + dy).ravel()
            e, n = m.image_to_sky(xs, ys, m.eq_radius_px)
            a_vec = np.outer(np.ravel(e), fg.body @ fg.east) + np.outer(
                np.ravel(n), fg.body @ fg.north
            )
            b, on, _mu = pixels_to_body(fg, xs, ys)
            t_globe = ((b - a_vec) @ d) / float(d @ d)
            t_ring = -a_vec[:, 2] / d[2]
            pr = a_vec + np.outer(t_ring, d)
            rho = np.hypot(pr[:, 0], pr[:, 1])
            ring = (rho > R_INNER) & (rho < R_OUTER) & (~on | (t_ring > t_globe))
            lit = np.where(ray_hits_spheroid(pr, sun, fg.k), 0.03, 1.0)
            ring_acc += np.where(ring, ring_profile(rho) * lit, 0.0)
            cover += ring
    cover2d = (cover / 4.0).reshape(h, w)
    img = globe * (1 - cover2d) + (ring_acc / 4.0).reshape(h, w)
    img = ndimage.gaussian_filter(img, opt.blur_sigma_px) if opt.blur_sigma_px > 0 else img
    rng = np.random.default_rng(opt.seed)
    img = np.clip((img + opt.background + rng.normal(0, opt.noise, img.shape)) / 1.4, 0, 1)
    gray = (img * 65535).astype(np.uint16)
    out: NDArray[np.uint16] = np.stack([gray, gray, gray], axis=-1)
    return out
