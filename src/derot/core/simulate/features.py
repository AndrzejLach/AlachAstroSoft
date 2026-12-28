"""Named features on the simulated disc: where each well-known feature of a planet lies in the
picture, so the app can label it (Ephemeris disc, "Names").

Points are IAU Gazetteer of Planetary Nomenclature centres (planetocentric latitude, east
longitude 0-360), plus the classical albedo names amateurs use on Mars (centres to a few degrees:
they are broad areas). Their placement on the Solar System Scope maps is checked in
tests/test_simulate_features.py. Jupiter's and Saturn's belts and zones are bands (a latitude
only, from core/maps/features.py, planetographic) labelled on the central meridian; the Great
Red Spot follows the GRS setting (System II longitude with its drift). Venus, Uranus and Neptune
have no fixed surface features in a telescope: only their poles are marked.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from derot.core.ephem.bodies import PLANETS, Planet

MIN_MU = 0.2  # a label needs the point this far onto the visible face (not at the limb)
GRS_LAT_G = -22.0  # the Great Red Spot, planetographic


@dataclass(frozen=True)
class Feature:
    name: str
    lat: float  # planetocentric (points) or planetographic (bands), degrees
    lon_e: float | None  # east longitude 0-360; None: a band, labelled on the central meridian
    kind: str  # "point" | "region" | "band" | "pole"


def _p(name: str, lat: float, lon_e: float, kind: str = "point") -> Feature:
    return Feature(name, lat, lon_e % 360.0, kind)


MARS = [
    # topography (IAU Gazetteer centres)
    _p("Olympus Mons", 18.65, 226.2),
    _p("Ascraeus Mons", 11.92, 255.92),
    _p("Pavonis Mons", 1.48, 247.04),
    _p("Arsia Mons", -8.26, 238.91),
    _p("Elysium Mons", 24.8, 146.9),
    _p("Valles Marineris", -13.9, 300.8, "region"),
    _p("Hellas", -42.4, 70.5, "region"),
    _p("Argyre", -49.7, 316.0, "region"),
    _p("Utopia", 49.7, 118.0, "region"),
    _p("Isidis", 12.9, 87.0, "region"),
    _p("Chryse", 28.4, 319.7, "region"),
    # classical albedo features (approximate centres)
    _p("Syrtis Major", 8.4, 69.5, "region"),
    _p("Mare Acidalium", 45.0, 330.0, "region"),
    _p("Sinus Meridiani", -5.0, 0.0, "region"),
    _p("Sinus Sabaeus", -8.0, 20.0, "region"),
    _p("Mare Erythraeum", -25.0, 320.0, "region"),
    _p("Solis Lacus", -26.0, 270.0, "region"),
    _p("Mare Tyrrhenum", -20.0, 110.0, "region"),
    _p("Mare Cimmerium", -20.0, 145.0, "region"),
    _p("Mare Sirenum", -30.0, 205.0, "region"),
]
MERCURY = [
    _p("Caloris", 31.5, 162.7, "region"),
    _p("Kuiper", -11.3, -31.5),
    _p("Debussy", -33.9, 12.5),
    _p("Hokusai", 57.8, 16.8),
    _p("Rembrandt", -32.9, 87.9),
    _p("Rachmaninoff", 27.6, 57.6),
    _p("Beethoven", -20.8, -123.6),
]
# belts and zones worth a name on a small disc (the rest of core/maps/features.py stays on maps)
BANDS = {
    "jupiter": ("NTB", "NTrZ", "NEB", "EZ", "SEB", "STrZ", "STB"),
    "saturn": ("NTB", "NEB", "EZ", "SEB", "STB"),
}
EXTRA_BANDS = {
    "jupiter": [Feature("NPR", 55.0, None, "band"), Feature("SPR", -55.0, None, "band")],
    "saturn": [Feature("Hexagon", 77.0, None, "band"), Feature("NPR", 66.0, None, "band"),
               Feature("SPR", -66.0, None, "band")],
}  # fmt: skip


def catalogue(planet: Planet) -> list[Feature]:
    """Every named feature of a planet (poles included)."""
    from derot.core.maps.features import NOMINAL

    out = [Feature("N", 90.0, 0.0, "pole"), Feature("S", -90.0, 0.0, "pole")]
    if planet is Planet.MARS:
        out += MARS
    elif planet is Planet.MERCURY:
        out += MERCURY
    elif planet.value in BANDS:
        wanted = BANDS[planet.value]
        out += [Feature(n, lat, None, "band") for n, lat, _ in NOMINAL[planet.value] if n in wanted]
        out += EXTRA_BANDS[planet.value]
    return out


def _behind_rings(p: np.ndarray, toward_obs: np.ndarray) -> bool:
    """A globe point (equatorial radii, body frame) seen through the ring plane inside the rings."""
    from derot.core.maps.ringmap import EDGES

    if abs(toward_obs[2]) < 1e-9 or p[2] * toward_obs[2] >= 0:
        return False  # the ring plane is not between the point and the observer
    t = -p[2] / toward_obs[2]
    q = p + t * toward_obs
    r = math.hypot(q[0], q[1])
    return min(EDGES.values()) <= r <= max(EDGES.values())


def on_disc(meas: Any, geo: dict[str, Any], jd_utc: float | None = None) -> list[dict[str, Any]]:
    """Visible named features in picture pixels: name, x, y, kind (far side and limb left out)."""
    from derot.core.derotate.project import body_to_pixels, lonlat_to_body
    from derot.core.maps.build import graphic_to_centric

    planet: Planet = meas.target
    fg = geo["_fg"]
    k: float = geo["_k"]
    data = PLANETS[planet]
    east = data.east_positive
    system = str(geo.get("system", ""))
    cm = float(geo["cm"])
    feats = list(catalogue(planet))
    if planet is Planet.JUPITER and jd_utc is not None:
        from derot.core.ephem.events import grs_from_config
        from derot.core.ephem.geometry import planet_geometry

        # the GRS setting is a System II longitude; the picture may use the map's system (III)
        cms = planet_geometry(planet, meas.time).cm_deg
        lon_ii = float(grs_from_config().lon_at(jd_utc)) + cms.get(system, cms["II"]) - cms["II"]
        grs_lat = float(graphic_to_centric(np.array([GRS_LAT_G]), k)[0])
        feats.append(Feature("GRS", grs_lat, (360.0 - lon_ii) % 360.0, "point"))  # II is west
    out: list[dict[str, Any]] = []
    toward = fg.body @ fg.toward_obs
    sun = np.asarray(geo["_sun"], dtype=float) if geo.get("_sun") is not None else None
    for f in feats:
        if f.kind == "band":
            lon = cm
            lat_c = float(graphic_to_centric(np.array([f.lat]), k)[0])
        else:
            lon_e = f.lon_e or 0.0
            lon = lon_e if east else (360.0 - lon_e) % 360.0
            lat_c = f.lat
        b = lonlat_to_body(np.array([lon]), np.array([lat_c]), k, east)
        x, y, mu = body_to_pixels(fg, b)
        if not (np.isfinite(x[0]) and np.isfinite(y[0])) or mu[0] < (
            0.05 if f.kind == "pole" else MIN_MU
        ):
            continue
        if planet is Planet.SATURN and geo.get("rings") != "off" and _behind_rings(b[0], toward):
            continue
        if f.kind in ("point", "region") and sun is not None:
            normal = b[0] / np.array([1.0, 1.0, k * k])  # spheroid surface normal
            if float(normal @ sun) <= 0:  # night side of a crescent or gibbous planet
                continue
        out.append({"name": f.name, "x": round(float(x[0]), 2), "y": round(float(y[0]), 2),
                    "kind": f.kind})  # fmt: skip
    return out


__all__ = ["Feature", "catalogue", "on_disc"]
