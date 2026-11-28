"""Saturn orientation from the globe's shadow on the rings (no moons needed).

The globe casts its shadow on the ring plane in the anti-solar direction. Seen from Earth at a
small phase angle the shadow shows as a dark notch where the far half of the rings meets the
globe's limb, on the side away from the Sun. For each orientation hypothesis (mirrored or not,
axis up or down) we predict where the notch is and compare the ring brightness there with the
mirror-symmetric spot on the other side of the globe. Only the true orientation puts the
prediction on the dark notch.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from derot.core.derotate.project import body_to_pixels, frame_geometry
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import _context
from derot.core.ephem.rotation import IAU
from derot.core.measure.fit import rotation_from_axis
from derot.core.measure.model import Measurement


def _ring_grid() -> NDArray[np.float64]:
    rho, az = np.meshgrid(np.linspace(1.25, 2.2, 40), np.radians(np.arange(0, 360, 0.5)))
    out: NDArray[np.float64] = np.stack(
        [(rho * np.cos(az)).ravel(), (rho * np.sin(az)).ravel(), np.zeros(rho.size)], axis=1
    )
    return out


def _in_globe_shadow(
    pts: NDArray[np.float64], sun: NDArray[np.float64], k: float
) -> NDArray[np.bool_]:
    """Ring-plane points whose ray toward the Sun hits the globe (spheroid, equatorial radii)."""
    d = sun / np.linalg.norm(sun)
    sc = np.array([1.0, 1.0, 1.0 / k])
    o, dd = pts * sc, d * sc
    a = float(dd @ dd)
    b = 2.0 * (o @ dd)
    c = np.einsum("ij,ij->i", o, o) - 1.0
    disc = b * b - 4 * a * c
    t_far = (-b + np.sqrt(np.clip(disc, 0, None))) / (2 * a)
    out: NDArray[np.bool_] = (disc > 0) & (t_far > 0)
    return out


def _mean_at(
    m: Measurement, sm: NDArray[np.float64], pts: NDArray[np.float64]
) -> tuple[float, int]:
    fg = frame_geometry(m, IAU)
    x, y, _ = body_to_pixels(fg, pts)
    px, py = m.image_to_planet(x, y)
    outside_globe = px**2 + (py / (1 - m.apparent_flattening)) ** 2 > 1.06
    h, w = sm.shape
    ok = outside_globe & (x > 1) & (y > 1) & (x < w - 2) & (y < h - 2)
    if ok.sum() < 5:
        return float("nan"), 0
    return float(np.mean(ndimage.map_coordinates(sm, [y[ok], x[ok]], order=1))), int(ok.sum())


def orientation_from_ring_shadow(m: Measurement, lum: NDArray[np.float64]) -> dict[str, Any] | None:
    if m.target is not Planet.SATURN:
        return None
    ctx = _context(m.target, m.time, None)
    sun_body = ctx.body_matrix @ ctx.sun_from_planet_km
    obs_body = ctx.body_matrix @ (-ctx.u_geo)
    k = ctx.data.polar_radius_km / ctx.data.equatorial_radius_km
    grid = _ring_grid()
    shadow = _in_globe_shadow(grid, sun_body, k)
    # behind the globe as seen from Earth (the far half of the rings): only there is the notch
    far = (grid @ obs_body) < 0
    notch = grid[shadow & far]
    if len(notch) < 10:
        return None
    # control: the same spots reflected about the observer's meridian plane
    phi = math.atan2(obs_body[1], obs_body[0])
    c2, s2 = math.cos(2 * phi), math.sin(2 * phi)
    refl = np.stack(
        [c2 * notch[:, 0] + s2 * notch[:, 1], s2 * notch[:, 0] - c2 * notch[:, 1], notch[:, 2]],
        axis=1,
    )
    refl = refl[~_in_globe_shadow(refl, sun_body, k)]
    sm = ndimage.gaussian_filter(lum, 1.0)
    scores = []
    for mirrored in (False, True):
        for flip in (0.0, 180.0):
            rot = rotation_from_axis(m.axis_angle_deg + flip, mirrored, m.pole_pa_deg)
            cand = Measurement(**{**m.__dict__, "mirrored": mirrored, "rotation_deg": rot})
            nv, nn = _mean_at(cand, sm, notch)
            cv, cn = _mean_at(cand, sm, refl)
            if nn < 5 or cn < 5 or not cv > 0:
                continue
            scores.append(((cv - nv) / cv, mirrored, flip, rot))
    if len(scores) < 2:
        return None
    scores.sort(reverse=True)
    best, second = scores[0], scores[1]
    if best[0] < 0.10 or best[0] - second[0] < 0.08:
        return None
    return {
        "mirrored": best[1],
        "rotation_deg": best[3],
        "contrast": round(best[0], 3),
        "source": "ring shadow",
    }
