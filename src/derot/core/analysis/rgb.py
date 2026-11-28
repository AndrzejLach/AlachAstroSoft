"""Colour dispersion of a stack: how far red and blue sit apart, and whether that spread runs
along the vertical (toward the zenith) as atmospheric dispersion must."""

from __future__ import annotations

import math
from typing import Any

from derot.core.measure.model import Measurement


def zenith_direction(m: Measurement, parallactic_deg: float) -> tuple[float, float]:
    """Unit vector (x right, y down) in the image pointing toward the zenith."""
    q = math.radians(parallactic_deg)
    x0, y0 = m.sky_to_image(0.0, 0.0, 1.0)
    x1, y1 = m.sky_to_image(math.sin(q), math.cos(q), 1.0)
    dx, dy = float(x1) - float(x0), float(y1) - float(y0)
    n = math.hypot(dx, dy) or 1.0
    return dx / n, dy / n


def dispersion_check(
    shifts: list[list[float]] | list[tuple[float, float]],
    m: Measurement | None,
    parallactic_deg: float | None,
    min_px: float = 0.3,
    max_angle_deg: float = 45.0,
) -> dict[str, Any]:
    """spread_px: |B - R|. along_vertical: True/False when the spread is big enough to judge
    and the geometry is known (blue should sit toward the zenith), else None."""
    (rx, ry), (bx, by) = shifts[0], shifts[1]
    dx, dy = bx - rx, by - ry
    spread = math.hypot(dx, dy)
    out: dict[str, Any] = {
        "spread_px": round(spread, 3),
        "along_vertical": None,
        "angle_off_deg": None,
    }
    if m is None or parallactic_deg is None or spread < min_px:
        return out
    zx, zy = zenith_direction(m, parallactic_deg)
    cos = (dx * zx + dy * zy) / spread
    ang = math.degrees(math.acos(max(-1.0, min(1.0, cos))))
    out["angle_off_deg"] = round(ang, 1)
    out["along_vertical"] = ang <= max_angle_deg
    return out


def running_median_shifts(
    times_s: list[float], shifts: list[list[list[float]] | None], k: int = 7
) -> list[list[list[float]] | None]:
    """Dispersion changes slowly with altitude, while a single soft frame's measurement can
    be off by pixels: each frame gets the median of the k nearest frames (in time) that have
    a measurement. Frames without one stay None."""
    import numpy as np

    have = [i for i, s in enumerate(shifts) if s is not None]
    if not have:
        return list(shifts)
    t = np.array([times_s[i] for i in have], dtype=float)
    vals = np.array([np.asarray(shifts[i], dtype=float).ravel() for i in have])  # n x 4
    out: list[list[list[float]] | None] = []
    for i, s in enumerate(shifts):
        if s is None:
            out.append(None)
            continue
        near = np.argsort(np.abs(t - times_s[i]))[: max(1, min(k, len(have)))]
        med = np.median(vals[near], axis=0)
        out.append(
            [
                [round(float(med[0]), 3), round(float(med[1]), 3)],
                [round(float(med[2]), 3), round(float(med[3]), 3)],
            ]
        )
    return out
