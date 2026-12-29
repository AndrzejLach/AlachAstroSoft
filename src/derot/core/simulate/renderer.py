"""Ray tracing of the planet through the image's measurement: surface, shading, rings, moons."""

from __future__ import annotations

import weakref
from typing import Any

import numpy as np
from astropy.time import Time

from derot.core.derotate.engine import default_derotation_system
from derot.core.derotate.project import (
    body_lonlat,
    frame_geometry,
)
from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.ephem.rotation import LongitudeSystem, default_systems
from derot.core.maps.build import PlanetMap
from derot.core.maps.render3d import (
    Hits,
    downsample,
    ring_layer,
    ring_shadow_factor,
    sample_map,
    spheroid_hits,
)
from derot.core.maps.render3d import shade as surface_shade
from derot.core.maps.ringmap import RingTexture
from derot.core.measure.model import Measurement
from derot.core.simulate.mapcolour import ring_level
from derot.core.simulate.moons import _Moon, _moons, _shadow_reaches, moon_shadow_factor
from derot.core.simulate.options import F32, RING_MODES, SHADINGS, Arr, SimOptions
from derot.core.simulate.rings import nominal_rings

SUN_RADIUS_KM = 695_700.0
CHUNK_RAYS = 400_000  # rays rendered at once (memory)


def _system(meas: Measurement, opts: SimOptions, m: PlanetMap | None) -> LongitudeSystem:
    name = m.system if m is not None else opts.system
    if name:
        match = [s for s in default_systems(meas.target) if s.name.upper() == name.upper()]
        if not match:
            raise ValueError(f"system {name} is not available for {meas.target.value}")
        if m is not None and opts.system and opts.system.upper() != m.system.upper():
            raise ValueError(f"the map is in System {m.system}, not {opts.system}")
        return match[0]
    return default_derotation_system(meas.target)


def _seen_map(m: PlanetMap) -> PlanetMap:
    """The map's seen mask as a map (to interpolate the seen fraction like the values)."""
    seen = (m.seen > 0).astype(np.float32)
    return PlanetMap(seen, np.ones_like(seen), m.lon, m.lat, m.system, m.planet, {})


_LEVELS: dict[int, tuple[Any, Arr]] = {}


def _map_level(m: PlanetMap | None) -> Arr:
    """The map's median seen colour (kept per map picture: a median of a whole map is slow)."""
    if m is None:
        return np.ones(1)
    hit = _LEVELS.get(id(m.image))
    if hit is not None and hit[0]() is m.image:
        return hit[1]
    out = _map_level_now(m)
    if len(_LEVELS) > 16:
        _LEVELS.clear()
    _LEVELS[id(m.image)] = (weakref.ref(m.image), out)
    return out


def _map_level_now(m: PlanetMap) -> Arr:
    img = m.image if m.image.ndim == 3 else m.image[..., None]
    seen = m.seen > 0 if m.seen.dtype != bool else m.seen
    if not seen.any():
        return np.ones(img.shape[2])
    out: Arr = np.median(img[seen], axis=0).astype(np.float64)
    return np.maximum(out, 1e-6)


JUPITER_III_RATE = 870.536  # deg/day, IAU 2015


def auto_drift(meas: Measurement, m: PlanetMap) -> float:
    """Jupiter: degrees per day a map from another date is turned so the Great Red Spot stays
    where the GRS setting puts it: the map system's rate against System II (clouds follow
    System II; III gains 0.266 deg/day on it) plus the GRS's own drift in System II. The Hubble
    map of 2025-12-11 drew the GRS ~30 deg off on 2026-03-09 without it. Other planets: 0."""
    if meas.target is not Planet.JUPITER:
        return 0.0
    from derot.core.ephem.events import grs_from_config
    from derot.core.ephem.rotation import JUPITER_II

    rate = {s.name.upper(): s.rate_deg_per_day for s in default_systems(Planet.JUPITER)}
    own = rate.get(m.system.upper()) if m.system else None
    if own is None:  # System III = IAU (Archinal et al. 2018: W = 284.95 + 870.536 d)
        own = JUPITER_III_RATE
    if JUPITER_II.rate_deg_per_day is None:
        return 0.0
    grs = grs_from_config().drift_deg_per_month / (365.25 / 12)
    return float(own - JUPITER_II.rate_deg_per_day + grs)


def _lon_shift(meas: Measurement, opts: SimOptions, m: PlanetMap | None) -> float:
    """Map longitude shift: the offset given, plus a drift since the map's mid time. With no
    drift given and no offset set (by hand or fitted), Jupiter's automatic drift applies."""
    shift = float(opts.lon_offset_deg)
    if m is None or not m.log.get("mid_time"):
        return shift
    drift = opts.drift_deg_per_day
    if drift is None:
        drift = auto_drift(meas, m) if opts.lon_offset_deg == 0 else 0.0
    if drift:
        dt = (meas.time - Time(m.log["mid_time"], scale="utc")).to_value("day")
        shift += float(drift) * float(dt)
    return shift


def render(
    meas: Measurement,
    opts: SimOptions,
    texture: PlanetMap | None = None,
    rings: RingTexture | None = None,
    ld_k: float = 0.75,
    width: int | None = None,
    height: int | None = None,
    scale: int = 1,
) -> tuple[F32, dict[str, F32], dict[str, Any]]:
    """The simulated image (H x W x C) at the image's size x ``scale``, in the map's counts
    (1.0 = the globe's centre without a map), its layers, and the geometry used."""
    from derot.core.ephem.geometry import planet_geometry
    from derot.core.maps.build import _sun_body

    if opts.shading not in SHADINGS:
        raise ValueError(f"shading is {', '.join(SHADINGS)}, not {opts.shading!r}")
    if opts.rings not in RING_MODES:
        raise ValueError(f"rings is {', '.join(RING_MODES)}, not {opts.rings!r}")
    w, h = width or meas.image_size[0], height or meas.image_size[1]
    if w <= 0 or h <= 0:
        raise ValueError("the measurement has no image size: give width and height")
    system = _system(meas, opts, texture)
    fg = frame_geometry(meas, system)
    data = PLANETS[meas.target]
    k, east = fg.k, data.east_positive
    g = planet_geometry(meas.target, meas.time, systems=[system])
    cm = g.cm_deg[system.name]
    sun = _sun_body(meas, fg.body)
    sun_angle = SUN_RADIUS_KM / (g.sun_distance_au * 1.495978707e8)
    level = _map_level(texture)
    channels = len(level)

    ring_kind = "off"
    rt: RingTexture | None = None
    if meas.target is Planet.SATURN and opts.rings != "off":
        if rings is not None and opts.rings in ("auto", "map"):
            rt, ring_kind = rings, "ring map"
        elif opts.rings == "map":
            raise ValueError("no ring map for this image's night (make the map of the night)")
        else:
            from derot.core.ephem.rings import saturn_rings

            b_sun = saturn_rings(g).b_sun_deg
            rt, ring_kind = (
                nominal_rings(g.de_centric_deg, ring_level(texture, level), b_sun),
                "nominal",
            )

    moons = _moons(meas, fg) if opts.moons or opts.moon_shadows else []
    shadow_moons = (
        [mo for mo in moons if _shadow_reaches(mo, sun)]
        if opts.moon_shadows and opts.shading == "phase"
        else []
    )
    shift = _lon_shift(meas, opts, texture)
    sc = max(1, int(scale))
    # every scale is supersampled (a zoomed render without it had stepped ring and limb edges);
    # at 1x the whole picture is made at ss and reduced at the end (moons drawn supersampled),
    # finer renders reduce each chunk as it is made so memory stays at the output's size
    f = max(1, int(opts.supersample))
    ss = sc * f
    by_chunk = sc > 1 and f > 1
    big_w, big_h = w * ss, h * ss
    out_w, out_h = (w * sc, h * sc) if by_chunk else (big_w, big_h)
    xs_1d = (np.arange(big_w) + 0.5) / ss - 0.5
    e_vec, n_vec = fg.body @ fg.east, fg.body @ fg.north
    d = fg.body @ fg.toward_obs
    ring0 = cm if east else -cm  # ring longitude 0 = toward the observer at the image's time

    img = np.zeros((out_h, out_w, channels), np.float32)
    layers = {n: np.zeros((out_h, out_w), np.float32) for n in ("disc", "seen", "rings", "shadows")}
    rows = max(1, CHUNK_RAYS // big_w)
    if by_chunk:
        rows = max(f, rows - rows % f)  # whole output rows per chunk
    seen_map = _seen_map(texture) if texture is not None else None
    for y0 in range(0, big_h, rows):
        y1 = min(big_h, y0 + rows)
        ys_1d = (np.arange(y0, y1) + 0.5) / ss - 0.5
        xs, ys = np.meshgrid(xs_1d, ys_1d)
        e, n = meas.image_to_sky(xs.ravel(), ys.ravel(), meas.eq_radius_px)
        hit = spheroid_hits(np.outer(e, e_vec) + np.outer(n, n_vec), d, k)
        col, lay = _shade_rays(
            hit, opts, texture, level, shift, east, k, sun, sun_angle, ld_k, rt, ring0,
            shadow_moons, seen_map,
        )  # fmt: skip
        chunk = col.reshape(y1 - y0, big_w, channels)
        if by_chunk:  # box average of f x f rays (big_h is a multiple of f, so are the chunks)
            o0, o1 = y0 // f, y1 // f
            img[o0:o1] = downsample(chunk, (out_w, o1 - o0)).reshape(o1 - o0, out_w, channels)
            for name, val in lay.items():
                layers[name][o0:o1] = downsample(val.reshape(y1 - y0, big_w), (out_w, o1 - o0))
        else:
            img[y0:y1] = chunk
            for name, val in lay.items():
                layers[name][y0:y1] = val.reshape(y1 - y0, big_w)
    if by_chunk:
        ss = sc  # moons are drawn on the output

    moon_alpha = np.zeros((out_h, out_w), np.float32)
    if opts.moons and moons:
        img, moon_alpha = _draw_moons(img, layers, moons, level, ss)
    layers["moons"] = moon_alpha
    if ss > sc:
        img = downsample(img, (w * sc, h * sc)).reshape(h * sc, w * sc, channels)
        layers = {n: downsample(v, (w * sc, h * sc)) for n, v in layers.items()}
    geo = {
        "system": system.name,
        "cm": cm,
        "de": g.de_centric_deg,
        "ds": g.ds_centric_deg,
        "pole_pa": g.pole_pa_deg,
        "phase_angle": g.phase_angle_deg,
        "illuminated_fraction": g.illuminated_fraction,
        "bright_limb_pa": g.bright_limb_pa_deg,
        "rings": ring_kind,
        "ld_k": ld_k,
        "lon_shift": shift,
        "moons": [
            {
                "name": mo.name,
                "x": mo.x,
                "y": mo.y,
                "r_px": mo.r_px,
                "front": mo.front,
                "eclipsed": mo.eclipsed,
                "shadow": mo.shadow_xy,
            }
            for mo in moons
        ],
        "_fg": fg,
        "_sun": sun,
        "_k": k,
    }
    return img.astype(np.float32), layers, geo


def _shade_rays(
    hit: Hits,
    opts: SimOptions,
    texture: PlanetMap | None,
    level: Arr,
    shift: float,
    east: bool,
    k: float,
    sun: Arr,
    sun_angle: float,
    ld_k: float,
    rt: RingTexture | None,
    ring0: float,
    shadow_moons: list[_Moon],
    seen_map: PlanetMap | None = None,
) -> tuple[F32, dict[str, F32]]:
    on = hit.on
    channels = len(level)
    if texture is not None:
        lon, lat_c = body_lonlat(hit.p, east)
        lat_g = np.degrees(np.arctan(np.tan(np.radians(lat_c)) / (k * k)))
        lon_s = (lon - shift) % 360.0
        vals, _ = sample_map(texture, lon_s, lat_g)
        # unseen map pixels are 0: divide by the interpolated seen fraction so they never
        # darken their neighbours (dark fringes and stripes along Saturn's ring band)
        frac, _ = sample_map(seen_map or _seen_map(texture), lon_s, lat_g)
        f = frac[:, 0]
        seen = f > 0.5
        vals = np.where(
            seen[:, None], vals / np.maximum(f, 1e-6)[:, None], level[None, :].astype(np.float32)
        ).astype(np.float32)
        seen &= on
    else:
        vals = np.ones((len(on), channels), np.float32)
        seen = on.copy()
    phase = opts.shading == "phase"
    sh = surface_shade(hit, opts.shading, ld_k, sun if phase else None)
    if rt is not None and phase:
        sh = sh * ring_shadow_factor(hit, sun, rt.r, rt.alpha)
    shadow = np.zeros(len(on))
    if shadow_moons and on.any():
        light = np.ones(len(on))
        light[on] = moon_shadow_factor(hit.p[on], sun, sun_angle, shadow_moons)
        shadow = 1.0 - light
        sh = sh * light
    col = np.where(on[:, None], vals * sh[:, None], 0.0).astype(np.float32)
    a_disc = on.astype(np.float32)
    a_seen = seen.astype(np.float32)
    a_ring = np.zeros(len(on), np.float32)
    if rt is not None:
        rl = ring_layer(hit, rt, ring0, k, sun if phase else None)
        if rl is not None:
            ar = rl.alpha
            vals_r = rl.values if rl.values.shape[1] == channels else rl.values[:, :1]
            col = col * (1.0 - ar)[:, None] + ar[:, None] * vals_r
            a_ring = ar
    lay = {
        "disc": a_disc,
        "seen": a_seen,
        "rings": a_ring,
        "shadows": (shadow * on).astype(np.float32),
    }
    return col, lay


def _draw_moons(
    img: F32, layers: dict[str, F32], moons: list[_Moon], level: Arr, ss: int
) -> tuple[F32, F32]:
    big_h, big_w = img.shape[:2]
    alpha_all = np.zeros((big_h, big_w), np.float32)
    behind = np.clip(1.0 - layers["disc"] - layers["rings"], 0.0, 1.0)
    for mo in moons:
        cx, cy, r = (mo.x + 0.5) * ss - 0.5, (mo.y + 0.5) * ss - 0.5, mo.r_px * ss
        x0, x1 = max(0, int(cx - r - 2)), min(big_w, int(cx + r + 3))
        y0, y1 = max(0, int(cy - r - 2)), min(big_h, int(cy + r + 3))
        if x0 >= x1 or y0 >= y1:
            continue
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float64)
        rr = np.hypot(xx - cx, yy - cy) / max(r, 1e-6)
        a = np.clip(r * (1.0 - rr) + 0.5, 0.0, 1.0)  # one big pixel of soft edge
        mu = np.sqrt(np.clip(1.0 - rr * rr, 0.0, 1.0))
        val = 0.0 if mo.eclipsed else mo.value
        colour = (val * mu**0.4)[..., None] * level[None, None, :]
        if not mo.front:
            a = a * behind[y0:y1, x0:x1]
        a32 = a.astype(np.float32)
        img[y0:y1, x0:x1] = img[y0:y1, x0:x1] * (1 - a32[..., None]) + a32[..., None] * colour
        alpha_all[y0:y1, x0:x1] = np.maximum(alpha_all[y0:y1, x0:x1], a32)
    return img, alpha_all
