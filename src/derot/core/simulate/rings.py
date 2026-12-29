"""Nominal Saturn rings, for nights without a ring map."""

from __future__ import annotations

import math

import numpy as np

from derot.core.ephem.bodies import PLANETS, SATURN_RINGS, Planet
from derot.core.maps.ringmap import RingTexture
from derot.core.simulate.options import Arr

# Nominal rings: typical normal optical depths (Cuzzi et al. 2009, in "Saturn from
# Cassini-Huygens") and a single-scattering Lommel-Seeliger layer for the brightness,
#   I/F = w mu0 / (mu + mu0) (1 - exp(-tau (1/mu + 1/mu0))),  mu = |sin B|, mu0 = |sin B'|,
# w relative to the globe's centre, fitted on the owner's Saturn nights of 2026-08-09 to
# 2026-11-27 (B -9.0 to -6.1 deg, B' -6.9 to -8.5 deg; docs/validation/simulation.md). They
# place the rings and their shadow and give their brightness to ~15 %, not their detail.
RING_TAU = {"C": 0.1, "B": 2.0, "Cassini Division": 0.1, "A": 0.5}
ENCKE_GAP_KM = (133_423.0, 133_745.0)  # nearly empty (tau 0.01), in the A ring
RING_REFLECTIVITY = {"C": 0.67, "B": 1.13, "Cassini Division": 0.67, "A": 0.75}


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
    gap = (r >= ENCKE_GAP_KM[0] / a_eq) & (r < ENCKE_GAP_KM[1] / a_eq)
    alpha[gap] = 1.0 - math.exp(-0.01 / slant)
    filled = (bright[:, None] * np.asarray(level, np.float64)[None, :]).astype(np.float32)
    filled = np.repeat(filled[:, None, :], 2, axis=1)  # azimuth-independent
    return RingTexture(filled, alpha.astype(np.float32), r, np.array([-90.0, 90.0]), {})
