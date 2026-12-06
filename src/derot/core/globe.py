"""3D globe from a planet map (Phase 10c): the cylindrical map wrapped on the planet's true
spheroid, seen from any central meridian and sub-observer latitude, and turn-around animations.

Every output pixel is a ray along the line of sight (orthographic view, like a telescope's); the
ray meets the spheroid x^2 + y^2 + (z/k)^2 = 1 (equatorial radii, k = polar / equatorial), the
surface point gives a planetocentric latitude, converted to the map's planetographic latitude, and
a system longitude. Body axes and longitude conventions are those of derotation
(core/derotate/project.py), so a globe turned to a stack's central meridian shows what that stack
saw.

Shading:
- ``flat``: the map's brightness (limb darkening already removed by the map).
- ``limb``: limb darkening put back as a full-phase disc, mu^(2k-1), k = the stacks' median
  Minnaert k.
- ``phase``: Minnaert with the night's Sun, mu0^k mu^(k-1); the night side is black.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from astropy.time import Time, TimeDelta
from numpy.typing import NDArray

from derot.core.derotate.project import body_lonlat
from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.maps import PlanetMap

Arr = NDArray[np.float64]
SHADINGS = ("limb", "flat", "phase")
TURNS = ("full", "seen")
GRAY = 48  # unseen surface (same grey as the map PNGs)


@dataclass
class GlobeView:
    cm: float = 0.0  # system longitude facing the viewer (degrees)
    lat: float = 0.0  # sub-observer planetocentric latitude (degrees)
    axis_deg: float = 0.0  # north pole direction, counter-clockwise from image-up
    size: int = 600  # output width = height (px)
    shading: str = "limb"
    supersample: int = 2  # anti-aliased limb


@dataclass
class GlobeContext:
    """What the map knows about its night: needed for the defaults and the phase shading."""

    planet: Planet
    system: str
    time: Time | None = None
    de: float = 0.0  # sub-observer latitude at ``time`` (planetocentric)
    cm: float = 0.0  # central meridian at ``time``
    pole_pa: float = 0.0
    sun_dlon: float = 0.0  # sub-solar minus sub-observer longitude (system longitude)
    sun_lat: float = 0.0  # sub-solar latitude (planetocentric)
    ld_k: float = 0.75  # Minnaert k (median of the stacks)
    cm_rate: float = 1.0  # sign of the central meridian's change with time
    extra: dict[str, Any] = field(default_factory=dict)


def context_for(m: PlanetMap) -> GlobeContext:
    """Night geometry at the map's mid time (from its log), or neutral values without one."""
    from derot.core.ephem.geometry import planet_geometry

    ks = [
        float(f["limb_darkening_k"]) for f in m.log.get("frames", []) if f.get("limb_darkening_k")
    ]
    ctx = GlobeContext(m.planet, m.system, ld_k=float(np.median(ks)) if ks else 0.75)
    mid = m.log.get("mid_time")
    if not mid:
        return ctx
    t = Time(mid, scale="utc")
    g = planet_geometry(m.planet, t)
    g2 = planet_geometry(m.planet, t + TimeDelta(600.0, format="sec"))
    cm = g.cm_deg[m.system]
    ctx.time = t
    ctx.de = g.de_centric_deg
    ctx.cm = cm
    ctx.pole_pa = g.pole_pa_deg
    ctx.sun_dlon = math.remainder(g.sub_solar_lon_deg[m.system] - cm, 360.0)
    ctx.sun_lat = g.ds_centric_deg
    ctx.cm_rate = 1.0 if math.remainder(g2.cm_deg[m.system] - cm, 360.0) >= 0 else -1.0
    return ctx


def _direction(lon: float, lat_c: float, east_positive: bool) -> Arr:
    lo = math.radians(lon if east_positive else -lon)
    la = math.radians(lat_c)
    return np.array([math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)])


def _sample(m: PlanetMap, lon: Arr, lat_g: Arr) -> tuple[NDArray[np.float32], NDArray[np.bool_]]:
    """Map values (N x C) and seen mask at system longitudes / planetographic latitudes."""
    n_lon, n_lat = len(m.lon), len(m.lat)
    step = 360.0 / n_lon
    col = ((360.0 - lon) if (m.lon[0] > m.lon[-1]) else lon) % 360.0 / step - 0.5
    lat_top = float(m.lat[0] + (m.lat[0] - m.lat[1]) / 2)
    row = (lat_top - lat_g) / ((2 * lat_top) / n_lat) - 0.5
    src = m.image if m.image.ndim == 3 else m.image[..., None]
    pad = np.concatenate([src[:, -1:], src, src[:, :1]], axis=1).astype(np.float32)
    covp = np.concatenate([m.coverage[:, -1:], m.coverage, m.coverage[:, :1]], axis=1).astype(
        np.float32
    )
    # remap takes at most 32767 rows: lay the samples out as a near-square grid
    npts = len(lon)
    side = math.ceil(math.sqrt(npts))
    padn = side * side - npts
    mx = np.concatenate([col % n_lon + 1, np.zeros(padn)]).astype(np.float32).reshape(side, side)
    my = (
        np.concatenate([np.clip(row, 0, n_lat - 1), np.zeros(padn)])
        .astype(np.float32)
        .reshape(side, side)
    )
    vals = cv2.remap(pad, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    cov = cv2.remap(covp, mx, my, cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE)
    vals = vals.reshape(side * side, -1)[:npts]
    return vals.astype(np.float32), cov.ravel()[:npts] > 0


def render_globe(
    m: PlanetMap, view: GlobeView, ctx: GlobeContext | None = None
) -> tuple[NDArray[np.float32], NDArray[np.float32], NDArray[np.float32], NDArray[np.float32]]:
    """(colour H x W (x C) in the map's scale, on-disc fraction, seen fraction, shaded unseen
    fraction per pixel)."""
    if view.shading not in SHADINGS:
        raise ValueError(f"shading is {', '.join(SHADINGS)}, not {view.shading!r}")
    ctx = ctx or GlobeContext(m.planet, m.system)
    data = PLANETS[m.planet]
    k = data.polar_radius_km / data.equatorial_radius_km
    east = data.east_positive
    ss = max(1, int(view.supersample))
    n = int(view.size) * ss
    c = (n - 1) / 2.0
    radius = 0.46 * n
    ys, xs = np.mgrid[0:n, 0:n].astype(float)
    u, v = (xs - c) / radius, (c - ys) / radius
    a = math.radians(view.axis_deg)  # north drawn at axis_deg CCW from up: un-rotate the screen
    u, v = u * math.cos(a) + v * math.sin(a), -u * math.sin(a) + v * math.cos(a)
    d = _direction(view.cm, view.lat, east)
    z = np.array([0.0, 0.0, 1.0])
    up = z - (z @ d) * d
    if np.linalg.norm(up) < 1e-9:  # looking straight down a pole
        up = np.array([1.0, 0.0, 0.0]) - d[0] * d
    up /= np.linalg.norm(up)
    right = np.cross(up, d)
    p0 = np.outer(u.ravel(), right) + np.outer(v.ravel(), up)
    q = np.array([1.0, 1.0, 1.0 / (k * k)])
    qa = float(d @ (q * d))
    qb = 2.0 * (p0 * q) @ d
    qc = (p0 * p0) @ q - 1.0
    disc = qb * qb - 4 * qa * qc
    on = disc > 0
    t = (-qb + np.sqrt(np.where(on, disc, 0.0))) / (2 * qa)
    p = p0 + np.outer(t, d)
    nrm = p * q
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-300
    mu = np.clip(nrm @ d, 0.0, 1.0)
    lon, lat_c = body_lonlat(p, east)
    lat_g = np.degrees(np.arctan(np.tan(np.radians(lat_c)) / (k * k)))
    vals, seen = _sample(m, lon, lat_g)
    if view.shading == "limb":
        shade = np.maximum(mu, 1e-3) ** (2 * ctx.ld_k - 1.0)
    elif view.shading == "phase":
        s = _direction(view.cm + ctx.sun_dlon, ctx.sun_lat, east)
        mu0 = np.clip(nrm @ s, 0.0, 1.0)
        shade = mu0**ctx.ld_k * np.maximum(mu, 0.05) ** (ctx.ld_k - 1.0)
    else:
        shade = np.ones_like(mu)
    seen &= on
    img = np.where(seen[:, None], vals * shade[:, None], 0.0).astype(np.float32).reshape(n, n, -1)
    a_on = on.reshape(n, n).astype(np.float32)
    a_seen = seen.reshape(n, n).astype(np.float32)
    # the unseen surface is shaded like the rest of the sphere (else it looks like a flat ring)
    a_grey = np.where(on & ~seen, shade, 0.0).reshape(n, n).astype(np.float32)
    if ss > 1:  # coverage fractions give a soft limb and a soft seen/unseen edge
        size = (int(view.size), int(view.size))
        img = np.asarray(cv2.resize(img, size, interpolation=cv2.INTER_AREA), np.float32)
        img = img.reshape(size[1], size[0], -1)
        a_on = np.asarray(cv2.resize(a_on, size, interpolation=cv2.INTER_AREA), np.float32)
        a_seen = np.asarray(cv2.resize(a_seen, size, interpolation=cv2.INTER_AREA), np.float32)
        a_grey = np.asarray(cv2.resize(a_grey, size, interpolation=cv2.INTER_AREA), np.float32)
        # colour of the seen part alone
        img = (img / np.maximum(a_seen, 1e-6)[..., None]).astype(np.float32)
    out = img if m.image.ndim == 3 else img[..., 0]
    return out.astype(np.float32), a_on, a_seen, a_grey


def levels(m: PlanetMap) -> tuple[float, float]:
    """One black / white point for every frame, the same as the map's pictures: black = no
    light, white from the seen interior (maps.display_white). A processed map already has its
    levels: shown as it is (the full 16-bit range of its TIFF)."""
    from derot.core.maps import display_white

    if m.log.get("processed"):
        return 0.0, 65535.0
    return 0.0, display_white(m)


def to_bgr8(
    img: NDArray[np.float32],
    a_on: NDArray[np.float32],
    a_seen: NDArray[np.float32],
    a_grey: NDArray[np.float32],
    lo: float,
    hi: float,
) -> NDArray[np.uint8]:
    """8-bit BGR frame: black sky, unseen surface grey, seen surface by the map's levels."""
    a = img if img.ndim == 3 else img[..., None]
    col = np.clip((a - lo) / max(hi - lo, 1e-9) * 255.0, 0, 255)
    col = np.repeat(col, 3, axis=2) if col.shape[2] == 1 else col[..., ::-1]
    out = a_seen[..., None] * col + a_grey[..., None] * float(GRAY)
    res: NDArray[np.uint8] = np.ascontiguousarray(np.clip(np.rint(out), 0, 255).astype(np.uint8))
    return res


def turn_cms(m: PlanetMap, ctx: GlobeContext, frames: int, turn: str) -> list[float]:
    """Central meridians of a turn: a full rotation in the planet's own sense, or a swing over
    the longitudes the night saw (out and back, the turning frames not repeated)."""
    if turn not in TURNS:
        raise ValueError(f"turn is {' or '.join(TURNS)}, not {turn!r}")
    if frames < 2:
        raise ValueError("a turn needs at least 2 frames")
    if turn == "full":
        return [(ctx.cm + ctx.cm_rate * 360.0 * i / frames) % 360.0 for i in range(frames)]
    span = _seen_span(m)
    if span is None:
        return [ctx.cm] * frames
    a, b = span
    margin = 70.0  # keep the seen part in front: about a disc radius of unseen limb at the ends
    mid = (a + b) / 2.0
    half = max(0.0, (b - a) / 2.0 - margin)
    if half < 5.0:
        half = min(10.0, (b - a) / 2.0)
    out_n = frames // 2 + 1
    there = [mid - half + 2 * half * i / (out_n - 1) for i in range(out_n)]
    back = there[-2:0:-1]
    seq = (there + back)[:frames]
    if ctx.cm_rate < 0:
        seq = seq[::-1]
    return [x % 360.0 for x in seq]


def _seen_span(m: PlanetMap) -> tuple[float, float] | None:
    from derot.core.maps import _lon_span

    cols = m.seen.any(axis=0)
    span = _lon_span(m.lon[cols])
    return (span[0], span[1]) if span else None


def load_map(tif: Path, balance: bool = False) -> PlanetMap:
    """A map written by ``derot map`` (16-bit TIFF + .map.json beside it). ``balance``: apply the
    display colour balance of the map's PNGs (``display_balance`` in .map.json; maps made before
    it get it computed now), so the globe shows the same colours as the map images."""
    import tifffile

    js = tif.with_name(tif.name.removesuffix(".tif") + ".map.json")
    if not js.exists():
        raise ValueError(f"{tif.name}: no {js.name} beside it (make the map with derot map)")
    log = json.loads(js.read_text())
    img = tifffile.imread(tif).astype(np.float32)
    h, w = img.shape[:2]
    from derot.core.maps import MapOptions, map_grid

    res = 360.0 / w
    opts = MapOptions(
        res_deg=res, lat_limit=h * res / 2.0, lon_increasing=str(log.get("lon_increasing", "left"))
    )
    lon, lat = map_grid(opts)
    seen = (img if img.ndim == 2 else img.max(axis=2)) > 0
    m = PlanetMap(
        img, seen.astype(np.float32), lon, lat, str(log["system"]), Planet.parse(log["planet"]), log
    )
    if balance and img.ndim == 3:
        from derot.core.maps import colour_balance

        gains = log.get("display_balance") if "display_balance" in log else colour_balance(m)
        if gains:
            m.image = (img * np.asarray(gains, np.float32)).astype(np.float32)
    return m


def find_map(path: Path, processed: bool | None = None) -> Path:
    """The newest cylindrical map TIFF in a night folder (or its maps/), or the given TIFF.
    ``processed``: True = its newest processed version (``<map>_proc*.tif``) when there is one,
    False = the original map, None = as found / given."""
    from derot.core.postprocess.mapmode import newest_processed, original_map

    tif: Path | None = path if path.is_file() else None
    if tif is None:
        for d in (path / "maps", path):
            tifs = [
                p
                for p in d.glob("*_map_*.tif")
                if not p.stem.endswith(("_north", "_south")) and "_proc" not in p.stem
            ]
            if tifs:
                tif = max(tifs, key=lambda p: p.stat().st_mtime)
                break
    if tif is None:
        raise ValueError(f"no map in {path} (make one with derot map)")
    if processed is None:
        return tif
    orig = original_map(tif)
    return (newest_processed(orig) or orig) if processed else orig


@dataclass
class GlobeRun:
    still: Path
    animations: list[Path] = field(default_factory=list)
    cms: list[float] = field(default_factory=list)


def make_globe(
    tif: Path,
    view: GlobeView | None = None,
    lat: str | float = "de",
    cm: float | None = None,
    turn: str | None = "seen",
    frames: int = 72,
    fps: float = 24.0,
    formats: tuple[str, ...] = ("webp",),
    out_dir: Path | None = None,
    progress: Callable[[str], None] | None = None,
    balance: bool = True,
) -> GlobeRun:
    """Still globe (+ turn animation) beside the map: ``<map>_globe.png``,
    ``<map>_globe_<turn>-<fps>fps.<fmt>``. ``lat``: "de" (the night's tilt), or degrees.
    ``balance``: the map PNGs' neutral colour (else the stacks' own colour)."""
    from derot.core.postprocess.animate import write_animation

    m = load_map(tif, balance)
    ctx = context_for(m)
    view = view or GlobeView()
    view.lat = ctx.de if lat == "de" else float(lat)
    view.cm = ctx.cm if cm is None else float(cm)
    if view.shading == "phase" and ctx.time is None:
        raise ValueError("phase shading needs the map's mid time (remake the map)")
    lo, hi = levels(m)
    out = out_dir or tif.parent
    out.mkdir(parents=True, exist_ok=True)
    stem = tif.name.removesuffix(".tif")
    still = out / f"{stem}_globe.png"
    cv2.imwrite(str(still), to_bgr8(*render_globe(m, view, ctx), lo, hi))
    run = GlobeRun(still)
    if turn:
        cms = turn_cms(m, ctx, frames, turn)
        imgs = []
        for i, c in enumerate(cms):
            view.cm = c
            imgs.append(to_bgr8(*render_globe(m, view, ctx), lo, hi))
            if progress:
                progress(f"[{i + 1}/{len(cms)}] frame at CM {c:.1f}")
        run.cms = cms
        run.animations = write_animation(imgs, out, f"{stem}_globe_{turn}", formats, fps, progress)
    return run


def texture(tif: Path, out: Path | None = None, width: int = 2048, balance: bool = True) -> Path:
    """The map as an 8-bit texture for the app's 3D view (no grid, unseen grey), with the same
    levels as the rendered globe (black = no light), so both look alike."""
    m = load_map(tif, balance)
    lo, hi = levels(m)
    seen = m.seen.astype(np.float32)
    img = to_bgr8(m.image, seen, seen, 1.0 - seen, lo, hi)
    if img.shape[1] > width:
        img = np.asarray(
            cv2.resize(
                img, (width, width * img.shape[0] // img.shape[1]), interpolation=cv2.INTER_AREA
            ),
            np.uint8,
        )
    suffix = "_texture.png" if balance else "_texture_unbalanced.png"
    path = out or tif.with_name(tif.name.removesuffix(".tif") + suffix)
    cv2.imwrite(str(path), img)
    return path


__all__ = [
    "SHADINGS",
    "TURNS",
    "GlobeContext",
    "GlobeRun",
    "GlobeView",
    "context_for",
    "find_map",
    "levels",
    "load_map",
    "make_globe",
    "render_globe",
    "texture",
    "to_bgr8",
    "turn_cms",
]
