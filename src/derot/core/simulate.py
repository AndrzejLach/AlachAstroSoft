"""Simulated planet image at the moment, orientation and scale of a measured image
(docs/design/simulation.md).

Every output pixel (2 x 2 supersampled) is a ray through the image's measurement: the same
pixel -> sky -> body chain as derotation and maps (core/derotate/project.py), so the simulated
limb, terminator, rings and moons fall where the measurement says they are. The surface is the
planet's true spheroid; brightness from an optional map (core/maps/render3d.py samples it like the
globe), Minnaert phase or limb shading, Saturn's rings (the night's ring map or nominal rings
from published optical depths) with the ring shadow on the globe and the globe's shadow on the
rings, moons as discs and their shadows computed on the surface (the part of the Sun's disc the
moon covers, so umbra and penumbra both come out).
"""

from __future__ import annotations

import json
import math
import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.derotate.engine import default_derotation_system
from derot.core.derotate.project import (
    FrameGeometry,
    body_lonlat,
    body_to_pixels,
    frame_geometry,
    lonlat_to_body,
)
from derot.core.ephem.bodies import PLANETS, SATURN_RINGS, Planet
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
from derot.core.maps.ringmap import EDGES, RingTexture, ray_hits_spheroid
from derot.core.measure.model import Measurement, load_sidecar, sidecar_path

Arr = NDArray[np.float64]
F32 = NDArray[np.float32]

SHADINGS = ("phase", "limb", "flat")
RING_MODES = ("auto", "map", "nominal", "off")
COLOURS = ("auto", "map", "image")
SUN_RADIUS_KM = 695_700.0
# Geometric albedos (V) of the planets, Mallama, Krobusek & Pavlov (2017, Icarus 282, 19):
# only the brightness of moons relative to the disc depends on them.
PLANET_ALBEDO = {
    Planet.MERCURY: 0.142,
    Planet.VENUS: 0.689,
    Planet.MARS: 0.170,
    Planet.JUPITER: 0.538,
    Planet.SATURN: 0.499,
    Planet.URANUS: 0.488,
    Planet.NEPTUNE: 0.442,
}
# Nominal rings: typical normal optical depths (Cuzzi et al. 2009, in "Saturn from
# Cassini-Huygens") and a single-scattering Lommel-Seeliger layer for the brightness,
#   I/F = w mu0 / (mu + mu0) (1 - exp(-tau (1/mu + 1/mu0))),  mu = |sin B|, mu0 = |sin B'|,
# w relative to the globe's centre, fitted on the owner's Saturn nights of 2026-08-09 to
# 2026-11-27 (B -9.0 to -6.1 deg, B' -6.9 to -8.5 deg; docs/validation/simulation.md). They
# place the rings and their shadow and give their brightness to ~15 %, not their detail.
RING_TAU = {"C": 0.1, "B": 2.0, "Cassini Division": 0.1, "A": 0.5}
RING_REFLECTIVITY = {"C": 0.67, "B": 1.13, "Cassini Division": 0.67, "A": 0.75}
CHUNK_RAYS = 400_000  # rays rendered at once (memory)


@dataclass
class SimOptions:
    texture: str = "auto"  # auto | none | path of a map .tif
    processed_map: bool = False  # the original map keeps the stacks' colour (closer to the image)
    lon_offset_deg: float = 0.0  # added to the map's longitudes (a map from another date)
    drift_deg_per_day: float | None = None  # or a drift since the map's mid time
    system: str | None = None  # None: the map's system, else the planet's derotation default
    shading: str = "phase"
    ld_k: float | str = "fit"  # fit (from the image) | map | a number
    rings: str = "auto"
    moons: bool = True
    moon_shadows: bool = True
    match_levels: bool = True
    blur: float | str = "match"  # match (the image's limb blur) | a sigma in px (0 = none)
    grid_deg: float = 15.0  # graticule spacing of the outlines
    supersample: int = 2
    scale: int = 1  # simulation px per image px (sharper when zoomed in; matched at 1x)
    colour: str = "auto"  # map | image (the map's brightness in the image's colour) | auto


@dataclass
class TextureChoice:
    path: Path | None
    kind: str  # night | combined | file | none
    reason: str


@dataclass
class SimResult:
    image: F32  # H x W x C, in the image's counts when matched (else the map's / 1.0)
    alpha: dict[str, F32]  # disc, seen, rings, moons, shadows (fractions per pixel)
    outlines: dict[str, Any]
    facts: dict[str, Any]


# -- which measurement, which map -------------------------------------------------------


def measurement_for_image(path: Path) -> Measurement:
    """The measurement that describes ``path``: its own sidecar, the source of a processed
    image (``.process.json``), or its raw / sharpened twin's. ValueError with the reason."""
    path = Path(path)
    cands: list[Path] = [path]
    meta = path.with_name(path.name + ".process.json")
    if meta.exists():
        try:
            src = json.loads(meta.read_text()).get("source")
        except (OSError, ValueError):
            src = None
        if src:
            cands.append(path.with_name(str(src)))
    for c in list(cands):
        cands.extend(_twins(c))
    for c in cands:
        sc = sidecar_path(c)
        if sc.exists():
            m = load_sidecar(sc)
            _check_size(m, path)
            return m
    raise ValueError(f"{path.name} is not measured (measure it in the Measure tab)")


def _twins(path: Path) -> list[Path]:
    from derot.core.io.pairs import conv_suffix, pair_stacks

    folder = path.parent
    if not folder.is_dir():
        return []
    suffixes = {".tif", ".tiff", ".png", ".fit", ".fits"}
    found = sorted(f for f in folder.iterdir() if f.suffix.lower() in suffixes)
    if path not in found:
        return []
    for pr in pair_stacks(found, conv_suffix(folder)).pairs:
        if path in (pr.raw, pr.conv):
            return [p for p in (pr.measure_path, pr.raw, pr.conv) if p is not None and p != path]
    return []


def _check_size(m: Measurement, path: Path) -> None:
    from derot.core.io.pairs import image_dims

    want = tuple(m.image_size)
    if want == (0, 0) or not path.exists():
        return
    have = image_dims(path)
    if have is not None and tuple(have) != want:
        raise ValueError(
            f"{path.name} is {have[0]} x {have[1]} px but its measurement was made on "
            f"{want[0]} x {want[1]} px (cropped or resized?): measure it again"
        )


@dataclass
class MapCandidate:
    path: Path  # the original map .tif
    kind: str  # night | combined | reference | user
    gap_days: float | None  # map mid time - image time
    system: str
    processed: Path | None  # its newest processed version


def map_candidates(image: Path, meas: Measurement) -> list[MapCandidate]:
    """Every map of the image's planet near it (its folder's maps/, maps/<night>/ and
    combined/*/maps/, and those of up to 3 parent folders), nearest in time first; then the
    downloaded reference maps (and the user's added maps) of the planet, nearest in time first."""
    from derot.core.postprocess.mapmode import newest_processed

    out: list[MapCandidate] = []
    seen: set[Path] = set()
    folder = Path(image).parent
    for d in [folder, *list(folder.parents)[:3]]:
        for kind, maps_dir in [("night", d / "maps")] + [
            ("combined", c / "maps") for c in sorted(d.glob("combined/*")) if c.is_dir()
        ]:
            if not maps_dir.is_dir():
                continue
            for tif in sorted([*maps_dir.glob("*_map_*.tif"), *maps_dir.glob("*/*_map_*.tif")]):
                log = _map_log(tif)
                if tif in seen or log is None:
                    continue
                if Planet.parse(str(log.get("planet"))) is not meas.target:
                    continue
                seen.add(tif)
                mid = log.get("mid_time")
                gap = (Time(mid, scale="utc") - meas.time).to_value("day") if mid else None
                gap = None if gap is None else float(-gap)
                out.append(
                    MapCandidate(tif, kind, gap, str(log.get("system", "")), newest_processed(tif))
                )
    out.sort(key=lambda c: 1e9 if c.gap_days is None else abs(c.gap_days))
    return out + reference_candidates(meas)


def reference_candidates(meas: Measurement) -> list[MapCandidate]:
    """Downloaded reference maps of the planet whose converted file still matches its checksum."""
    from derot.core import refmaps

    out = []
    for it in refmaps.installed(meas.target):
        if not it.ok:
            continue
        days = refmaps.epoch_days(it.log, meas.time)
        kind = "user" if it.log.get("kind") == "user" else "reference"
        out.append(MapCandidate(it.tif, kind, days, str(it.log.get("system", "")), None))
    out.sort(key=lambda c: 1e9 if c.gap_days is None else abs(c.gap_days))
    return out


def find_texture(image: Path, meas: Measurement, opts: SimOptions) -> TextureChoice:
    """The map "auto" takes: the image's night map, else a combined map, nearest in time."""
    if opts.texture == "none":
        return TextureChoice(None, "none", "no map chosen")
    if opts.texture != "auto":
        p = Path(opts.texture)
        if not p.exists():
            raise ValueError(f"map {p} not found")
        return TextureChoice(_maybe_processed(p, opts.processed_map), "file", "chosen by hand")
    cands = map_candidates(image, meas)
    if not cands:
        return TextureChoice(None, "none", "no map of this planet found near the image")
    c = cands[0]
    why = f"{c.kind} map" + (
        f", {abs(c.gap_days):.1f} days from the image" if c.gap_days is not None else ""
    )
    return TextureChoice(_maybe_processed(c.path, opts.processed_map), c.kind, why)


def _map_log(tif: Path) -> dict[str, Any] | None:
    if tif.stem.endswith(("_north", "_south")) or "_proc" in tif.stem:
        return None
    js = tif.with_name(tif.name.removesuffix(".tif") + ".map.json")
    try:
        out: dict[str, Any] = json.loads(js.read_text())
        return out
    except (OSError, ValueError):
        return None


def _maybe_processed(tif: Path, processed: bool) -> Path:
    from derot.core.postprocess.mapmode import newest_processed, original_map

    orig = original_map(tif)
    return (newest_processed(orig) or orig) if processed else orig


def sim_options(d: dict[str, Any]) -> SimOptions:
    """SimOptions from JSON (the service): known fields only, each checked; ValueError."""
    from dataclasses import fields

    out = SimOptions()
    names = {f.name for f in fields(SimOptions)}
    for key, v in d.items():
        if key not in names or (v is None and key not in ("drift_deg_per_day", "system")):
            continue
        cur = getattr(out, key)
        if key in ("ld_k", "blur"):
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = str(v)
        elif key in ("drift_deg_per_day",):
            v = None if v in (None, "") else float(v)
        elif key == "system":
            v = None if v in (None, "") else str(v)
        elif isinstance(cur, bool):
            if not isinstance(v, bool):
                raise ValueError(f"{key}: true or false")
        elif isinstance(cur, int):
            v = int(v)
        elif isinstance(cur, float):
            v = float(v)
            if not math.isfinite(v):
                raise ValueError(f"{key}: a finite number")
        else:
            v = str(v)
        setattr(out, key, v)
    if out.shading not in SHADINGS:
        raise ValueError(f"shading is one of {', '.join(SHADINGS)}")
    if out.rings not in RING_MODES:
        raise ValueError(f"rings is one of {', '.join(RING_MODES)}")
    if isinstance(out.ld_k, str) and out.ld_k not in ("fit", "map"):
        raise ValueError("ld_k: fit, map or a number")
    if isinstance(out.blur, str) and out.blur != "match":
        raise ValueError("blur: match or a sigma in px")
    if not 1 <= out.supersample <= 4:
        raise ValueError("supersample: 1 to 4")
    if not 1 <= out.scale <= 4:
        raise ValueError("scale: 1 to 4")
    if out.colour not in COLOURS:
        raise ValueError(f"colour is one of {', '.join(COLOURS)}")
    return out


# -- rings --------------------------------------------------------------------------------


def ring_brightness(tau: float, w: float, b_deg: float, b_sun_deg: float) -> float:
    """Lommel-Seeliger I/F of a ring layer of normal optical depth ``tau`` seen at opening B
    and lit at B' (lit face; ring_layer dims the unlit face)."""
    mu = max(abs(math.sin(math.radians(b_deg))), 0.02)
    mu0 = max(abs(math.sin(math.radians(b_sun_deg))), 0.02)
    return w * mu0 / (mu + mu0) * (1.0 - math.exp(-tau * (1.0 / mu + 1.0 / mu0)))


def nominal_rings(b_deg: float, level: Arr, b_sun_deg: float | None = None) -> RingTexture:
    """Rings from SATURN_RINGS with published optical depths: opacity along the line of sight
    1 - exp(-tau / |sin B|), brightness (Lommel-Seeliger, RING_REFLECTIVITY) relative to
    ``level`` (the globe's centre, per channel)."""
    r = np.arange(1.20, 2.32, 0.002)
    a_eq = PLANETS[Planet.SATURN].equatorial_radius_km
    alpha = np.zeros_like(r)
    bright = np.zeros_like(r)
    slant = max(abs(math.sin(math.radians(b_deg))), 0.02)
    b_sun = b_deg if b_sun_deg is None else b_sun_deg
    for ring in SATURN_RINGS:
        sel = (r >= ring.inner_km / a_eq) & (r < ring.outer_km / a_eq)
        tau = RING_TAU[ring.name]
        alpha[sel] = 1.0 - math.exp(-tau / slant)
        # texture value = I/F per unit of opacity (the renderer multiplies by alpha)
        i_f = ring_brightness(tau, RING_REFLECTIVITY[ring.name], b_deg, b_sun)
        bright[sel] = i_f / max(alpha[sel][0], 1e-6)
    filled = (bright[:, None] * np.asarray(level, np.float64)[None, :]).astype(np.float32)
    filled = np.repeat(filled[:, None, :], 2, axis=1)  # azimuth-independent
    return RingTexture(filled, alpha.astype(np.float32), r, np.array([-90.0, 90.0]), {})


# -- moons --------------------------------------------------------------------------------


@dataclass
class _Moon:
    name: str
    x: float  # image px
    y: float
    r_px: float
    value: float  # brightness relative to the globe's centre level
    front: bool
    eclipsed: bool
    pos_body: Arr  # moon centre in body axes, equatorial radii
    radius: float  # equatorial radii
    shadow_xy: tuple[float, float] | None


def _moons(meas: Measurement, fg: FrameGeometry) -> list[_Moon]:
    from derot.core.ephem.moons import moon_positions, moon_vectors

    g, pos = moon_positions(meas.target, meas.time)
    if not pos:
        return []
    vecs = {v.moon.name: v for v in moon_vectors(meas.target, meas.time)}
    a_eq = PLANETS[meas.target].equatorial_radius_km
    px_per_arcsec = meas.eq_radius_px / g.eq_radius_arcsec
    alb = PLANET_ALBEDO.get(meas.target, 0.5)
    out = []
    for mp in pos:
        v = vecs.get(mp.name)
        if v is None:
            continue
        x, y = meas.sky_to_image(mp.offset.east_arcsec, mp.offset.north_arcsec, px_per_arcsec)
        r_arcsec = math.degrees(v.moon.radius_km / (g.distance_au * 1.495978707e8)) * 3600.0
        sh = None
        if mp.shadow is not None:
            sx, sy = meas.sky_to_image(mp.shadow.east_arcsec, mp.shadow.north_arcsec, px_per_arcsec)
            sh = (float(sx), float(sy))
        out.append(
            _Moon(
                mp.name,
                float(x),
                float(y),
                r_arcsec * px_per_arcsec,
                v.moon.albedo / alb,
                mp.distance_diff_km < 0,
                mp.eclipsed,
                fg.body @ (v.position_km / a_eq),
                v.moon.radius_km / a_eq,
                sh,
            )
        )
    return out


def _shadow_reaches(mo: _Moon, sun: Arr) -> bool:
    """Can any of the moon's shadow (umbra or penumbra) fall on the planet? The moon is on the
    Sun's side and the shadow axis passes within a radius (+ the moon's) of the centre. Wider
    than ``shadow_xy`` (centre on the visible disc), which misses half-on shadows at the limb."""
    along = float(mo.pos_body @ sun)
    if along <= 0:
        return False
    miss = float(np.linalg.norm(mo.pos_body - along * sun))
    return miss < 1.0 + 3.0 * mo.radius


def _overlap(r1: Arr, r2: Arr, dd: Arr) -> Arr:
    """Area common to two circles of radii r1, r2 whose centres are dd apart."""
    out = np.zeros_like(dd)
    inner = dd <= np.abs(r1 - r2)
    out[inner] = math.pi * np.minimum(r1, r2)[inner] ** 2
    part = ~inner & (dd < r1 + r2)
    if part.any():
        a, b, c = r1[part], r2[part], dd[part]
        c1 = np.clip((c * c + a * a - b * b) / (2 * c * a), -1, 1)
        c2 = np.clip((c * c + b * b - a * a) / (2 * c * b), -1, 1)
        k = (-c + a + b) * (c + a - b) * (c - a + b) * (c + a + b)
        out[part] = a * a * np.arccos(c1) + b * b * np.arccos(c2) - 0.5 * np.sqrt(np.maximum(k, 0))
    return out


def moon_shadow_factor(p: Arr, sun: Arr, sun_angle: float, moons: list[_Moon]) -> Arr:
    """Fraction of sunlight left at surface points ``p`` (body axes, equatorial radii): the
    uncovered part of the Sun's disc seen from each point. ``sun_angle``: the Sun's angular
    radius at the planet (radians)."""
    out = np.ones(len(p))
    for mo in moons:
        v = mo.pos_body[None, :] - p
        dist = np.linalg.norm(v, axis=1)
        toward = (v @ sun) > 0
        if not toward.any():
            continue
        cos_t = np.clip((v @ sun) / dist, -1, 1)
        theta = np.arccos(cos_t)
        r_moon = np.arcsin(np.clip(mo.radius / dist, 0, 1))
        r_sun = np.full_like(dist, sun_angle)
        near = toward & (theta < r_moon + r_sun)
        if not near.any():
            continue
        cov = _overlap(r_sun[near], r_moon[near], theta[near]) / (math.pi * r_sun[near] ** 2)
        out[near] *= 1.0 - np.clip(cov, 0, 1)
    return out


# -- rendering ----------------------------------------------------------------------------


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


def _lon_shift(meas: Measurement, opts: SimOptions, m: PlanetMap | None) -> float:
    shift = float(opts.lon_offset_deg)
    if m is not None and opts.drift_deg_per_day and m.log.get("mid_time"):
        dt = (meas.time - Time(m.log["mid_time"], scale="utc")).to_value("day")
        shift += float(opts.drift_deg_per_day) * float(dt)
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
            rt, ring_kind = nominal_rings(g.de_centric_deg, level, b_sun), "nominal"

    moons = _moons(meas, fg) if opts.moons or opts.moon_shadows else []
    shadow_moons = (
        [mo for mo in moons if _shadow_reaches(mo, sun)]
        if opts.moon_shadows and opts.shading == "phase"
        else []
    )
    shift = _lon_shift(meas, opts, texture)
    sc = max(1, int(scale))
    # supersampled only at 1x: at 2x and more the output pixels are already finer than the image's
    ss = sc * (max(1, int(opts.supersample)) if sc == 1 else 1)
    big_w, big_h = w * ss, h * ss
    xs_1d = (np.arange(big_w) + 0.5) / ss - 0.5
    e_vec, n_vec = fg.body @ fg.east, fg.body @ fg.north
    d = fg.body @ fg.toward_obs
    ring0 = cm if east else -cm  # ring longitude 0 = toward the observer at the image's time

    img = np.zeros((big_h, big_w, channels), np.float32)
    layers = {n: np.zeros((big_h, big_w), np.float32) for n in ("disc", "seen", "rings", "shadows")}
    rows = max(1, CHUNK_RAYS // big_w)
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
        img[y0:y1] = col.reshape(y1 - y0, big_w, channels)
        for name, val in lay.items():
            layers[name][y0:y1] = val.reshape(y1 - y0, big_w)

    moon_alpha = np.zeros((big_h, big_w), np.float32)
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


# -- outlines -----------------------------------------------------------------------------


def _polylines(
    fg: FrameGeometry, pts: Arr, visible: NDArray[np.bool_], closed: bool = False
) -> list[list[list[float]]]:
    """Image-pixel polylines of body points, split where they are hidden."""
    px, py, _ = body_to_pixels(fg, pts)
    out: list[list[list[float]]] = []
    cur: list[list[float]] = []
    for x, y, v in zip(px, py, visible, strict=True):
        if v and np.isfinite(x) and np.isfinite(y):
            cur.append([round(float(x), 2), round(float(y), 2)])
        elif cur:
            out.append(cur)
            cur = []
    if cur:
        if closed and out and visible[0]:
            out[0] = cur + out[0]
        else:
            out.append(cur)
    return [line for line in out if len(line) > 1]


def _facing(fg: FrameGeometry, b: Arr, k: float) -> NDArray[np.bool_]:
    _, _, mu = body_to_pixels(fg, b)
    out: NDArray[np.bool_] = mu > 0
    return out


def outlines(meas: Measurement, geo: dict[str, Any], opts: SimOptions) -> dict[str, Any]:
    """Vector outlines in image pixels: limb, terminator, graticule, central meridian,
    longitude 0 (``lon0``), ring edges, the edges of the rings' shadow on the globe, moons
    and their shadows."""
    fg: FrameGeometry = geo["_fg"]
    sun: Arr = geo["_sun"]
    k: float = geo["_k"]
    east = PLANETS[meas.target].east_positive
    d = fg.body @ fg.toward_obs
    out: dict[str, Any] = {
        "limb": [[[round(float(x), 2), round(float(y), 2)] for x, y in meas.limb_polygon(360)]]
    }
    # terminator: spheroid points x = (u1, u2, k u3), |u| = 1, whose normal is at right angles
    # to the Sun: u . (s1, s2, s3 / k) = 0
    s2 = np.array([sun[0], sun[1], sun[2] / k])
    s2 /= np.linalg.norm(s2)
    a = np.cross(s2, [0.0, 0.0, 1.0] if abs(s2[2]) < 0.9 else [1.0, 0.0, 0.0])
    a /= np.linalg.norm(a)
    b = np.cross(s2, a)
    phi = np.linspace(0, 2 * math.pi, 361)
    u = np.outer(np.cos(phi), a) + np.outer(np.sin(phi), b)
    term = u * np.array([1.0, 1.0, k])
    out["terminator"] = _polylines(fg, term, _facing(fg, term, k))
    grid: list[list[list[float]]] = []
    step = max(1.0, float(opts.grid_deg))
    lons = np.arange(0.0, 360.0, 1.0)
    for lat_g in np.arange(-90.0 + step, 90.0, step):
        lat_c = np.degrees(np.arctan(k * k * math.tan(math.radians(lat_g))))
        pts = lonlat_to_body(lons, np.full_like(lons, lat_c), k, east)
        grid += _polylines(fg, pts, _facing(fg, pts, k), closed=True)
    lats_g = np.arange(-89.0, 89.5, 1.0)
    lats_c = np.degrees(np.arctan(k * k * np.tan(np.radians(lats_g))))
    for lon in np.arange(0.0, 360.0, step):
        pts = lonlat_to_body(np.full_like(lats_c, lon), lats_c, k, east)
        grid += _polylines(fg, pts, _facing(fg, pts, k))
    out["graticule"] = grid
    cm_pts = lonlat_to_body(np.full_like(lats_c, geo["cm"]), lats_c, k, east)
    out["cm"] = _polylines(fg, cm_pts, _facing(fg, cm_pts, k))
    # longitude 0 of the system, wherever it is on the disc (empty when on the far side)
    lon0 = lonlat_to_body(np.zeros_like(lats_c), lats_c, k, east)
    out["lon0"] = _polylines(fg, lon0, _facing(fg, lon0, k))
    out["ring_edges"] = []
    out["ring_shadow"] = []
    if meas.target is Planet.SATURN and geo["rings"] != "off":
        phi = np.linspace(0, 2 * math.pi, 721)
        for r in sorted(set(EDGES.values())):
            pts = np.stack([r * np.cos(phi), r * np.sin(phi), np.zeros_like(phi)], axis=1)
            seen = ~ray_hits_spheroid(pts, d, k)
            out["ring_edges"] += _polylines(fg, pts, seen, closed=True)
            # shadow of this edge on the globe: from the ring point back along the Sun ray
            hit = _first_hit(pts, -sun, k)
            ok = np.isfinite(hit[:, 0])
            hp = np.where(ok[:, None], hit, 0.0)
            vis = ok & _facing(fg, hp, k) & ~ray_hits_spheroid(hp + 1e-6 * d, d, k)
            out["ring_shadow"] += _polylines(fg, hp, vis, closed=True)
    out["moons"] = [
        {"name": mo["name"], "x": mo["x"], "y": mo["y"], "r": mo["r_px"], "front": mo["front"]}
        for mo in geo["moons"]
    ]
    out["shadows"] = [
        {"name": mo["name"], "x": mo["shadow"][0], "y": mo["shadow"][1], "r": mo["r_px"]}
        for mo in geo["moons"]
        if mo["shadow"] is not None
    ]
    return out


def _first_hit(p: Arr, dirn: Arr, k: float) -> Arr:
    """First point where rays p + l dirn (l > 0) meet the spheroid (NaN where they miss)."""
    q = np.array([1.0, 1.0, 1.0 / (k * k)])
    a = float(dirn @ (q * dirn))
    b = 2.0 * (p * q) @ dirn
    c = (p * p) @ q - 1.0
    disc = b * b - 4 * a * c
    lam = (-b - np.sqrt(np.where(disc >= 0, disc, 0.0))) / (2 * a)
    ok = (disc >= 0) & (lam > 0)
    out: Arr = np.where(ok[:, None], p + np.outer(lam, dirn), np.nan)
    return out


# -- matching the image -------------------------------------------------------------------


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


# -- the whole thing ----------------------------------------------------------------------


def simulate(
    meas: Measurement,
    opts: SimOptions | None = None,
    image: NDArray[Any] | None = None,
    texture: PlanetMap | None = None,
    rings: RingTexture | None = None,
    texture_choice: TextureChoice | None = None,
) -> SimResult:
    """The simulated image of ``meas`` (and, given ``image``, matched to it)."""
    opts = opts or SimOptions()
    w, h = meas.image_size
    if image is not None:
        h, w = image.shape[:2]
    warnings: list[str] = []
    ld_src = "given"
    if isinstance(opts.ld_k, (int, float)):
        ld_k = float(opts.ld_k)
    elif opts.ld_k == "map" and texture is not None:
        from derot.core.maps.globe import context_for

        ld_k, ld_src = context_for(texture).ld_k, "map"
    else:
        ld_k, ld_src = 0.75, "default"
    if opts.ld_k == "fit" and image is not None:
        system = _system(meas, opts, texture)
        fg = frame_geometry(meas, system)
        img64 = np.asarray(image, np.float64)
        k_fit = fit_ld_k(img64, meas, fg, _sky_far(img64, meas))
        if k_fit is not None:
            ld_k, ld_src = float(k_fit), "image"
        else:
            warnings.append("limb darkening could not be fitted on the image (disc too small)")
    colour = resolve_colour(opts, texture, texture_choice)
    if colour == "image" and texture is not None:
        texture = grey_map(texture)
    sc = max(1, int(opts.scale))
    sim, layers, geo = render(meas, opts, texture, rings, ld_k, w, h, sc)
    sim_hi, layers_hi = sim, layers
    if sc > 1:  # matched (levels, blur, score) at the image's size, then applied to the big one
        sim = downsample(sim_hi, (w, h)).reshape(h, w, sim_hi.shape[2])
        layers = {n: downsample(v, (w, h)) for n, v in layers_hi.items()}
    facts: dict[str, Any] = {k: v for k, v in geo.items() if not k.startswith("_")}
    facts["colour"] = colour
    facts["scale"] = sc
    facts.update(
        {
            "planet": meas.target.value,
            "time": str(meas.time.utc.isot),
            "ld_k_source": ld_src,
            "texture": str(texture_choice.path) if texture_choice and texture_choice.path else None,
            "texture_kind": (
                texture_choice.kind if texture_choice else ("map" if texture else "none")
            ),
            "texture_reason": texture_choice.reason if texture_choice else "",
        }
    )
    if texture is not None and texture.log.get("credit"):
        facts["map_credit"] = str(texture.log["credit"])
        facts["map_title"] = str(texture.log.get("title", ""))
    if texture is not None and texture.log.get("mid_time"):
        gap = (meas.time - Time(texture.log["mid_time"], scale="utc")).to_value("day")
        facts["map_time"] = str(texture.log["mid_time"])
        facts["map_gap_days"] = float(gap)
        if abs(gap) > 60 and meas.target in (Planet.JUPITER, Planet.SATURN):
            warnings.append(
                f"the map is {abs(gap):.0f} days from the image: features may have changed"
            )
    if image is not None:
        if opts.match_levels or opts.blur not in (0, 0.0, "0"):
            blur = 0.0
            if opts.blur == "match":
                blur = matched_blur(sim, np.asarray(image, np.float64), meas)
            else:
                blur = float(opts.blur)
            inside = texture is None  # a map from stacks is already blurred by their seeing
            info: dict[str, Any] | None = None
            if opts.match_levels:
                sim, info = match_look(sim, layers, image, meas, blur, inside)
                facts["levels"] = info
            elif blur > 0:
                sim = blur_edges(sim, layers, blur, inside)
            if sc > 1:
                sim_hi = apply_look(sim_hi, layers_hi, info, blur * sc, inside, image)
            facts["blur_inside"] = inside
            facts["blur_px"] = blur
        facts["match"] = match_score(sim, layers, image)
    facts["warnings"] = warnings
    if sc > 1:
        sim, layers = sim_hi, layers_hi
    return SimResult(sim, layers, outlines(meas, geo, opts), facts)


def resolve_colour(
    opts: SimOptions, texture: PlanetMap | None, choice: TextureChoice | None
) -> str:
    """auto: the map's own colour for the night's maps (same camera), the image's colour for
    reference and added maps (other filters: Hubble's narrow bands make belts yellow or blue)."""
    if opts.colour != "auto":
        return opts.colour
    if texture is None:
        return "map"
    kind = choice.kind if choice is not None else ""
    if kind in ("reference", "user") or texture.log.get("kind") == "reference":
        return "image"
    return "map"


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


def fit_lon_offset(
    path: Path, opts: SimOptions | None = None, radius_px: float = 90.0
) -> dict[str, Any]:
    """The map's longitude offset that matches the image best (match score), searched at a
    small size: 15 deg steps round the planet, then 3 deg and 0.5 deg around the best.
    ``flat`` when the score hardly changes (no longitude features, e.g. Saturn's belts)."""
    from dataclasses import replace

    import cv2

    from derot.core.io.images import read_image
    from derot.core.maps.globe import load_map, rings_for

    opts = opts or SimOptions()
    path = Path(path)
    meas = measurement_for_image(path)
    choice = find_texture(path, meas, opts)
    if choice.path is None:
        raise ValueError("no map to turn: the simulation is a plain disc")
    tex = load_map(choice.path)
    rt = None
    if opts.rings in ("auto", "map"):
        try:
            rt = rings_for(
                choice.path, tex, opts.rings.replace("map", "on"), False, opts.processed_map
            )
        except ValueError:
            rt = None
    data = np.asarray(read_image(path).data, np.float32)
    f = min(1.0, radius_px / max(meas.eq_radius_px, 1.0))
    h, w = data.shape[:2]
    sw, sh = max(8, round(w * f)), max(8, round(h * f))
    fx, fy = sw / w, sh / h
    small = cv2.resize(data, (sw, sh), interpolation=cv2.INTER_AREA)
    m2 = replace(
        meas,
        center_x=(meas.center_x + 0.5) * fx - 0.5,
        center_y=(meas.center_y + 0.5) * fy - 0.5,
        eq_radius_px=meas.eq_radius_px * fx,
        image_size=(sw, sh),
    )
    if resolve_colour(opts, tex, choice) == "image":
        tex = grey_map(tex)
    base = replace(opts, scale=1, supersample=1, moons=False, drift_deg_per_day=None, colour="map")
    first = simulate(m2, replace(base, lon_offset_deg=0.0), small, tex, rt, choice)
    blur = float(first.facts.get("blur_px", 0.0))
    base = replace(base, blur=blur, ld_k=float(first.facts["ld_k"]))
    scores: dict[float, float] = {}

    def score(o: float) -> float:
        o = round(((o + 180.0) % 360.0) - 180.0, 3)
        if o not in scores:
            r = simulate(m2, replace(base, lon_offset_deg=o), small, tex, rt, choice)
            v = r.facts.get("match")
            scores[o] = float(v) if v is not None else -1.0
        return scores[o]

    best = max(np.arange(-180.0, 180.0, 15.0), key=score)
    for step, span in ((3.0, 15.0), (0.5, 3.0)):
        best = max(best + np.arange(-span, span + 1e-6, step), key=score)
    best = round(((float(best) + 180.0) % 360.0) - 180.0, 3)
    vals = np.array(list(scores.values()))
    flat = bool(vals.max() - np.median(vals) < 0.002)
    return {
        "offset": best,
        "score": scores[best],
        "score_at_zero": score(0.0),
        "flat": flat,
        "tries": len(scores),
        "texture": str(choice.path),
    }


def simulate_image(
    path: Path, opts: SimOptions | None = None, data: NDArray[Any] | None = None
) -> SimResult:
    """Find an image's measurement and map, and simulate it (``data``: the image, if read)."""
    from derot.core.io.images import read_image
    from derot.core.maps.globe import load_map, rings_for

    opts = opts or SimOptions()
    path = Path(path)
    meas = measurement_for_image(path)
    data = np.asarray(read_image(path).data if data is None else data)
    choice = find_texture(path, meas, opts)
    tex = load_map(choice.path) if choice.path is not None else None
    rt = None
    if tex is not None and choice.path is not None and opts.rings in ("auto", "map"):
        try:
            rt = rings_for(
                choice.path, tex, opts.rings.replace("map", "on"), False, opts.processed_map
            )
        except ValueError:
            rt = None  # "map" without a ring map: render() says so
    return simulate(meas, opts, data, tex, rt, choice)


__all__ = [
    "PLANET_ALBEDO",
    "MapCandidate",
    "SimOptions",
    "SimResult",
    "TextureChoice",
    "find_texture",
    "fit_lon_offset",
    "map_candidates",
    "match_look",
    "match_score",
    "measurement_for_image",
    "moon_shadow_factor",
    "nominal_rings",
    "outlines",
    "render",
    "ring_brightness",
    "sim_options",
    "simulate",
    "simulate_image",
]
