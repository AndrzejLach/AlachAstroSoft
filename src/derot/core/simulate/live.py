"""What the app's live 3D globe needs to stand in for a moment's picture while the user zooms or
drags the time: the map as a texture, where the body sits in the picture (a 3x3 matrix), how it
turns with time, where the Sun is and how far the map is turned (a map from another date).

The Python picture stays the reference: the app swaps it in as soon as it arrives. The globe is
a preview (no moons, no shadows on the rings, Lambert shading).

Picture frame: x right, y up, z toward the viewer, in equatorial radii, origin at the disc
centre. Body frame: the map system's body axes (x toward longitude 0, z the north pole)."""

from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from astropy.time import TimeDelta

from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.measure.model import Measurement
from derot.core.simulate.options import Arr, SimOptions


def body_to_picture(meas: Measurement, system_name: str) -> Arr:
    """3x3 matrix: body vector (equatorial radii) -> picture frame. A mirrored picture gives a
    determinant of -1."""
    from derot.core.derotate.project import frame_geometry
    from derot.core.ephem.rotation import default_systems

    match = [s for s in default_systems(meas.target) if s.name.upper() == system_name.upper()]
    if not match:
        raise ValueError(f"system {system_name} is not available for {meas.target.value}")
    fg = frame_geometry(meas, match[0])
    out = np.zeros((3, 3))
    for i in range(3):
        x = fg.body[i]  # body axis i in ICRF
        px, py = meas.sky_to_image(float(x @ fg.east), float(x @ fg.north), 1.0)
        out[0, i] = px - meas.center_x
        out[1, i] = -(py - meas.center_y)
        out[2, i] = float(x @ fg.toward_obs)
    return out


def spin_deg_per_day(meas: Measurement, system_name: str, m0: Arr) -> float:
    """How fast the body turns about its pole in the picture: M(t + dt) = M(t) Rz(spin dt)."""
    later = replace(meas, time=meas.time + TimeDelta(3600.0, format="sec"))
    r = np.linalg.solve(m0, body_to_picture(later, system_name))
    return math.degrees(math.atan2(r[1, 0], r[0, 0])) * 24.0


def _map_log(tif: Path) -> dict[str, Any]:
    js = tif.with_name(tif.name.removesuffix(".tif") + ".map.json")
    out: dict[str, Any] = json.loads(js.read_text())
    return out


def _textures(
    tif: Path, folder: Path, key: str, planet: Planet, de: float, b_sun: float | None
) -> dict[str, Any]:
    """The map texture (and Saturn's ring texture) in the cache, made once per map version."""
    from derot.core.maps.globe import levels, rings_for, texture
    from derot.core.maps.ringmap import ring_texture_png
    from derot.core.simulate.mapcolour import natural_map, ring_level

    meta = folder / f"{key}_globe.json"
    if meta.exists():
        try:
            out: dict[str, Any] = json.loads(meta.read_text())
            if Path(out["texture"]).exists() and (
                out.get("rings") is None or Path(out["rings"]["texture"]).exists()
            ):
                return out
        except (OSError, ValueError, KeyError):
            pass
    folder.mkdir(parents=True, exist_ok=True)
    # the map's own colour, like the picture (the Maps globe shows the display-balanced one)
    m = natural_map(tif)
    tex = texture(tif, out=folder / f"{key}_texture.png", balance=False, m=m)
    rings = None
    if planet is Planet.SATURN:
        try:
            rt = rings_for(tif, m, "auto", False, False)
        except ValueError:
            rt = None
        kind = "map"
        if rt is None:
            from derot.core.simulate.renderer import _map_level
            from derot.core.simulate.rings import nominal_rings

            rt, kind = nominal_rings(de, ring_level(m, _map_level(m)), b_sun or de), "nominal"
        lo, hi = levels(m)
        png = ring_texture_png(rt, folder / f"{key}_rings.png", lo, hi)
        rings = {
            "texture": str(png),
            "r_min": float(rt.r[0]),
            "r_max": float(rt.r[-1]),
            "kind": kind,
        }
    out = {
        "texture": str(tex),
        "lon_increasing": str(m.log.get("lon_increasing", "left")),
        "lat_top": float(m.lat[0] + (m.lat[0] - m.lat[1]) / 2),
        "rings": rings,
    }
    meta.write_text(json.dumps(out))
    return out


def live_globe(
    meas: Measurement, tif: Path | None, opts: SimOptions, folder: Path, key: str
) -> dict[str, Any] | None:
    """The live globe of a moment's picture, or None without a map (a plain disc)."""
    from derot.core.ephem.geometry import planet_geometry
    from derot.core.maps.build import _sun_body
    from derot.core.simulate.renderer import _lon_shift

    if tif is None:
        return None
    log = _map_log(tif)
    system = str(log["system"])
    m0 = body_to_picture(meas, system)
    g = planet_geometry(meas.target, meas.time)
    b_sun = None
    if meas.target is Planet.SATURN:
        from derot.core.ephem.rings import saturn_rings

        b_sun = saturn_rings(g).b_sun_deg
    tex = _textures(tif, folder, key, meas.target, g.de_centric_deg, b_sun)
    from derot.core.derotate.project import frame_geometry
    from derot.core.ephem.rotation import default_systems

    sysobj = next(s for s in default_systems(meas.target) if s.name.upper() == system.upper())
    sun = m0 @ _sun_body(meas, frame_geometry(meas, sysobj).body)
    data = PLANETS[meas.target]
    stub = SimpleNamespace(system=system, log=log)
    return {
        **tex,
        "planet": meas.target.value,
        "system": system,
        "time": str(meas.time.utc.isot),
        "east_positive": data.east_positive,
        "flattening": 1.0 - data.polar_radius_km / data.equatorial_radius_km,
        "matrix": [[float(v) for v in row] for row in m0],
        "spin_deg_per_day": spin_deg_per_day(meas, system, m0),
        "sun": [float(v) for v in sun / max(float(np.linalg.norm(sun)), 1e-12)],
        "lon_shift": float(_lon_shift(meas, opts, stub)),  # type: ignore[arg-type]
        "center_x": float(meas.center_x),
        "center_y": float(meas.center_y),
        "radius_px": float(meas.eq_radius_px),
    }


TRACK_HOURS = 12.0
TRACK_STEP_S = 900  # 15 min: Io moves ~0.2 R; linear steps are within ~0.001 R of its orbit
# (planet, unix second) -> per moon: east, north, hidden, shadow east, shadow north (arcsec)
_TRACK: dict[tuple[str, int], list[tuple[float, float, bool, float | None, float | None]]] = {}


def _track_at(
    planet: Planet, ts: int
) -> list[tuple[float, float, bool, float | None, float | None]]:
    from astropy.time import Time

    from derot.core.ephem.moons import moon_positions

    hit = _TRACK.get((planet.value, ts))
    if hit is not None:
        return hit
    _g, pos = moon_positions(planet, Time(ts, format="unix", scale="utc"))
    out = [
        (
            mp.offset.east_arcsec,
            mp.offset.north_arcsec,
            bool(mp.occulted or mp.eclipsed),
            mp.shadow.east_arcsec if mp.shadow is not None else None,
            mp.shadow.north_arcsec if mp.shadow is not None else None,
        )
        for mp in pos
    ]
    if len(_TRACK) > 20000:
        _TRACK.clear()
    _TRACK[(planet.value, ts)] = out
    return out


def moon_track(meas: Measurement) -> dict[str, Any] | None:
    """The moons and their shadows in the picture's pixels every 15 min, 12 h either side of
    the picture's moment, so the app can move them while the time is dragged. Kept per time slot
    (a night's drags reuse them). The picture's frame (centre, scale, turn) stays fixed."""
    from derot.core.ephem.bodies import MOONS
    from derot.core.ephem.moons import moon_positions

    moons = MOONS.get(meas.target, [])
    if not moons:
        return None
    g, _pos = moon_positions(meas.target, meas.time)
    px = meas.eq_radius_px / g.eq_radius_arcsec
    km_per_arcsec = g.distance_au * 1.495978707e8 * math.radians(1 / 3600)
    t = float(meas.time.utc.unix)
    start = int(math.floor((t - TRACK_HOURS * 3600) / TRACK_STEP_S) * TRACK_STEP_S)
    n = int(2 * TRACK_HOURS * 3600 / TRACK_STEP_S) + 2
    steps = [_track_at(meas.target, start + i * TRACK_STEP_S) for i in range(n)]
    out = []
    for j, m in enumerate(moons):
        xs: list[float] = []
        ys: list[float] = []
        hid: list[bool] = []
        sxs: list[float | None] = []
        sys_: list[float | None] = []
        for st in steps:
            e, nn, h, se, sn = st[j]
            x, y = meas.sky_to_image(e, nn, px)
            xs.append(round(float(x), 2))
            ys.append(round(float(y), 2))
            hid.append(h)
            if se is not None and sn is not None:
                sx, sy = meas.sky_to_image(se, sn, px)
                sxs.append(round(float(sx), 2))
                sys_.append(round(float(sy), 2))
            else:
                sxs.append(None)
                sys_.append(None)
        r_px = m.radius_km / km_per_arcsec * px
        out.append({"name": m.name, "r_px": float(r_px), "x": xs, "y": ys, "hidden": hid,
                    "shadow_x": sxs, "shadow_y": sys_})  # fmt: skip
    return {"start_unix": start, "step_s": TRACK_STEP_S, "moons": out}


__all__ = ["body_to_picture", "live_globe", "moon_track", "spin_deg_per_day"]
