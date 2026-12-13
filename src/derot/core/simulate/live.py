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
    from derot.core.maps.globe import levels, load_map, rings_for, texture
    from derot.core.maps.ringmap import ring_texture_png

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
    m = load_map(tif, False)
    tex = texture(tif, out=folder / f"{key}_texture.png", balance=False)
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

            rt, kind = nominal_rings(de, _map_level(m), b_sun or de), "nominal"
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


__all__ = ["body_to_picture", "live_globe", "spin_deg_per_day"]
