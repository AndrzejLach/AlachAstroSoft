"""The rig's response to screw turns, learned from recorded steps (no optical constants).

Turning screw i by t_i (turns, + = clockwise seen from behind) tilts the primary along the screw's
unit vector u_i, so a step moves the shadow offset by Δo = M·(U·t). M is a similarity: a scale times
a rotation, possibly mirrored (camera rotation, cell clocking, extra mirrors - all unknown). In
complex numbers: Δo = z·v (direct) or Δo = z·conj(v) (mirrored), v = U·t.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

SCREW_AZ_DEG = np.array([90.0, 210.0, 330.0])  # A, B, C seen from behind (A on top)
SCREWS = ("A", "B", "C")


def screw_vectors() -> NDArray[np.float64]:
    """U: 2 x 3, the unit tilt direction of each screw (cell frame, x right, y up)."""
    az = np.radians(SCREW_AZ_DEG)
    return np.stack([np.cos(az), np.sin(az)])


@dataclass
class Step:
    turns: NDArray[np.float64]  # (3,)
    delta: NDArray[np.float64]  # (2,) offset change it caused
    weight: float = 1.0


@dataclass
class Response:
    z: complex  # offset per unit tilt (rotation + scale)
    mirrored: bool
    residual: float  # relative rms misfit of the steps (0 = perfect)
    parity_ratio: float  # misfit of the other parity / this one (large = parity certain)
    steps: int

    @property
    def gain(self) -> float:
        """|Δo| per turn of tilt (fraction of R per turn)."""
        return abs(self.z)

    @property
    def rotation_deg(self) -> float:
        return math.degrees(math.atan2(self.z.imag, self.z.real)) % 360

    def predict(self, turns: NDArray[np.float64]) -> NDArray[np.float64]:
        v = screw_vectors() @ np.asarray(turns, dtype=float)
        w = complex(v[0], v[1])
        d = self.z * (w.conjugate() if self.mirrored else w)
        return np.array([d.real, d.imag])

    def to_json(self) -> dict[str, object]:
        return {
            "gain": round(self.gain, 5),
            "rotation_deg": round(self.rotation_deg, 2),
            "mirrored": self.mirrored,
            "residual": round(self.residual, 4),
            "parity_ratio": round(min(self.parity_ratio, 999.0), 2),
            "steps": self.steps,
        }


def spread(steps: list[Step]) -> float:
    """sin of the widest angle between the steps' tilt directions (0 = all parallel)."""
    u = screw_vectors()
    vs = [u @ s.turns for s in steps if np.any(s.turns)]
    best = 0.0
    for i in range(len(vs)):
        for j in range(i + 1, len(vs)):
            a, b = vs[i], vs[j]
            n = float(np.hypot(*a) * np.hypot(*b))
            if n > 0:
                best = max(best, abs(float(a[0] * b[1] - a[1] * b[0])) / n)
    return best


def fit_response(steps: list[Step], min_spread: float = 0.3) -> Response | None:
    """Best similarity for the steps; None until two steps in different directions exist
    (one step cannot tell a mirrored rig from a direct one)."""
    steps = [s for s in steps if np.any(s.turns)]
    if len(steps) < 2 or spread(steps) < min_spread:
        return None
    u = screw_vectors()
    v = np.array([complex(*(u @ s.turns)) for s in steps])
    d = np.array([complex(*s.delta) for s in steps])
    wt = np.array([s.weight for s in steps])
    fits = []
    for mirrored in (False, True):
        w = np.conj(v) if mirrored else v
        z = complex(np.sum(wt * d * np.conj(w)) / np.sum(wt * np.abs(w) ** 2))
        res = float(np.sum(wt * np.abs(d - z * w) ** 2))
        fits.append((res, mirrored, z))
    fits.sort(key=lambda f: f[0])
    (r0, mirrored, z), (r1, _, _) = fits
    total = float(np.sum(wt * np.abs(d) ** 2)) or 1e-12
    ratio = r1 / r0 if r0 > 1e-15 else float("inf")
    return Response(z, mirrored, math.sqrt(r0 / total), ratio, len(steps))
