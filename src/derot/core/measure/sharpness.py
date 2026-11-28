"""Image sharpness of a planet frame (how much real detail, not how well the outline fitted).

Detail = RMS of a band-pass (difference of Gaussians, sigma 1 and 3 px) inside the globe, away
from the limb (and Saturn's ring band), minus the same measure taken on the sky so pure noise
does not count as detail; divided by the disc brightness so exposure does not matter.
Frames of one night are compared relative to the best one (1.0 = sharpest).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage

from derot.core.ephem.bodies import Planet
from derot.core.measure.model import Measurement


def sharpness(data: NDArray[Any], m: Measurement) -> float:
    a = data.astype(np.float64)
    if a.ndim == 3:
        a = a.mean(axis=2)
    band = ndimage.gaussian_filter(a, 1.0) - ndimage.gaussian_filter(a, 3.0)
    h, w = a.shape
    ys, xs = np.mgrid[0:h, 0:w].astype(float)
    px, py = m.image_to_planet(xs, ys)
    r2 = px**2 + (py / (1.0 - m.apparent_flattening)) ** 2
    disc = r2 < 0.75**2
    if m.target is Planet.SATURN:  # skip the band where the rings cross the globe
        disc &= np.abs(py) > 0.30
    sky = r2 > (2.6 if m.target is Planet.SATURN else 1.4) ** 2
    if disc.sum() < 50:
        return 0.0
    level = float(np.median(a[disc]))
    if level <= 0:
        return 0.0
    detail = float(np.sqrt(np.mean(band[disc] ** 2)))
    noise = float(np.sqrt(np.mean(band[sky] ** 2))) if sky.sum() > 200 else 0.0
    return max(0.0, math.sqrt(max(detail**2 - noise**2, 0.0))) / level


def relative(scores: dict[Any, float]) -> dict[Any, float]:
    best = max(scores.values(), default=0.0)
    return {k: (v / best if best > 0 else 0.0) for k, v in scores.items()}
