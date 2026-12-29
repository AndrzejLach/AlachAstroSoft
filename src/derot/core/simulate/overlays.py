"""Lines drawn over the Ephemeris disc beside ``outlines``: the planet's axis, degree labels of the
grid and the moons' orbits, all in picture pixels.

An orbit is the moon's osculating ellipse (from its position and velocity about the planet), drawn
as it lies in space: ``front`` nearer than the planet, ``back`` farther, the part behind the globe
left out. The moon itself sits on it (tests/test_overlays.py)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from derot.core.derotate.project import (
    FrameGeometry,
    body_to_pixels,
    frame_geometry,
    lonlat_to_body,
)
from derot.core.ephem.bodies import MOONS, PLANETS, Planet
from derot.core.maps.ringmap import ray_hits_spheroid
from derot.core.measure.model import Measurement
from derot.core.simulate.options import Arr
from derot.core.simulate.outline import _polylines

# GM of the planet systems, km^3/s^2 (JPL satellite ephemerides, rounded)
GM = {
    Planet.JUPITER: 1.26712764e8,
    Planet.SATURN: 3.79405848e7,
    Planet.URANUS: 5.794556e6,
    Planet.NEPTUNE: 6.836527e6,
}
AXIS_OUT = 1.28  # the axis sticks out to this many polar radii
LABEL_LATS = (-60, -30, 30, 60)
LABEL_OFF_CM = 20.0  # latitude labels stand this far beside the CM, where the belt names are
LABEL_LONS = range(0, 360, 30)
Line = list[list[float]]


def axis(fg: FrameGeometry, k: float) -> dict[str, Any]:
    """The rotation axis outside the globe (``lines``) and where its N and S labels go."""
    d = fg.body @ fg.toward_obs
    lines: list[Line] = []
    ends: list[dict[str, Any]] = []
    for sign, name in ((1.0, "N"), (-1.0, "S")):
        z = sign * k * np.linspace(1.0, AXIS_OUT, 25)
        pts = np.stack([np.zeros_like(z), np.zeros_like(z), z], axis=1)
        lines += _polylines(fg, pts, ~ray_hits_spheroid(pts * 1.0001, d, k))
        px, py, _ = body_to_pixels(fg, np.array([[0.0, 0.0, sign * k * (AXIS_OUT + 0.08)]]))
        ends.append({"text": name, "x": round(float(px[0]), 2), "y": round(float(py[0]), 2)})
    return {"lines": lines, "ends": ends}


def grid_labels(fg: FrameGeometry, planet: Planet, k: float, cm: float) -> list[dict[str, Any]]:
    """Degrees on the grid: latitudes (planetographic) beside the central meridian, longitudes
    along the equator, each only where the surface faces the observer well enough to read it."""
    east = PLANETS[planet].east_positive
    out: list[dict[str, Any]] = []

    def put(lon: float, lat_g: float, text: str) -> None:
        lat_c = math.degrees(math.atan(k * k * math.tan(math.radians(lat_g))))
        b = lonlat_to_body(np.array([lon]), np.array([lat_c]), k, east)
        px, py, mu = body_to_pixels(fg, b)
        if float(mu[0]) > 0.3:
            out.append({"text": text, "x": round(float(px[0]), 2), "y": round(float(py[0]), 2)})

    for lat in LABEL_LATS:
        put(cm + LABEL_OFF_CM, float(lat), f"{lat:+d}°")
    for lon in LABEL_LONS:
        if abs((lon - cm + 180.0) % 360.0 - 180.0) > 12.0:  # not on the equatorial zone's name
            put(float(lon), 0.0, f"{lon}°")
    return out


def _ellipse(r: Arr, v: Arr, gm: float, n: int = 241) -> Arr:
    """Points (n, 3) of the Kepler ellipse through state (r km, v km/s) about the origin."""
    rn = float(np.linalg.norm(r))
    a = 1.0 / (2.0 / rn - float(v @ v) / gm)
    e_vec = ((float(v @ v) - gm / rn) * r - float(r @ v) * v) / gm
    e = float(np.linalg.norm(e_vec))
    if a <= 0 or e >= 1:
        raise ValueError("not a closed orbit")
    h = np.cross(r, v)
    p = e_vec / e if e > 1e-9 else r / rn
    q = np.cross(h, p)
    q /= np.linalg.norm(q)
    # start the curve at the moon, so it closes there
    b = a * math.sqrt(1.0 - e * e)
    e0 = math.atan2(float(r @ q) / b, float(r @ p) / a + e)
    ea = e0 + np.linspace(0.0, 2.0 * math.pi, n)
    out: Arr = np.outer(a * (np.cos(ea) - e), p) + np.outer(b * np.sin(ea), q)
    return out


def orbits(meas: Measurement, fg: FrameGeometry, k: float) -> list[dict[str, Any]]:
    """Every moon's path in the picture: ``front`` and ``back`` polylines."""
    from derot.core.ephem import kernels
    from derot.core.ephem.geometry import planet_vector, satellite_segment

    planet = meas.target
    gm = GM.get(planet)
    if gm is None:
        return []
    req = PLANETS[planet].equatorial_radius_km
    t = kernels.timescale().from_astropy(meas.time)
    eph = kernels.load_planetary()
    lt = eph["earth"].at(t).observe(planet_vector(planet)).light_time
    te = kernels.timescale().tt_jd(float(t.tt) - float(lt))
    centre = planet_vector(planet).at(te)
    d = fg.body @ fg.toward_obs
    out = []
    for moon in MOONS.get(planet, []):
        seg = satellite_segment(planet, moon.naif_id)
        if seg is None:
            continue
        s = (eph[PLANETS[planet].barycenter_id] + seg).at(te)
        r = np.asarray(s.position.km - centre.position.km, dtype=float)
        v = np.asarray(s.velocity.km_per_s - centre.velocity.km_per_s, dtype=float)
        try:
            pts = _ellipse(r, v, gm) / req
        except ValueError:
            continue
        b = pts @ fg.body.T  # ICRF -> body axes
        far = pts @ fg.toward_obs < 0
        seen = ~(far & ray_hits_spheroid(b, d, k))
        out.append(
            {
                "name": moon.name,
                "front": _polylines(fg, b, ~far, closed=True),
                "back": _polylines(fg, b, far & seen, closed=True),
            }
        )
    return out


def overlays(meas: Measurement, system_name: str | None = None) -> dict[str, Any]:
    """Axis, grid labels and orbits of a picture's measurement."""
    from derot.core.ephem.rotation import default_systems

    systems = default_systems(meas.target)
    chosen = [s for s in systems if system_name and s.name.upper() == system_name.upper()]
    fg = frame_geometry(meas, chosen[0] if chosen else systems[0])
    data = PLANETS[meas.target]
    k = data.polar_radius_km / data.equatorial_radius_km
    u = fg.body @ fg.toward_obs
    lon_e = math.degrees(math.atan2(u[1], u[0]))
    cm = (lon_e if data.east_positive else -lon_e) % 360.0
    return {
        "axis": axis(fg, k),
        "grid_labels": grid_labels(fg, meas.target, k, cm),
        "orbits": orbits(meas, fg, k),
    }


__all__ = ["axis", "grid_labels", "orbits", "overlays"]
