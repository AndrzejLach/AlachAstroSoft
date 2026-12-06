"""Session chart as an image (no UI toolkit): stack score over time (used = filled, left out =
hollow), the planet's altitude (right axis), and the derotation window around the reference.
Used by scripts/recommend_report.py; the native app draws its own interactive chart."""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

# the Alach design tokens (dark): background, panel line, ink, muted, accent "astro"
_BG, _LINE, _INK, _MUTED, _ASTRO = (
    (24, 21, 18),
    (54, 48, 42),
    (236, 234, 231),
    (168, 160, 147),
    (89, 122, 255),
)
_ALT = (255, 214, 142)  # altitude in Arctic blue: apart from the rust score dots


def session_chart(
    analysis: Any,
    included: set[str],
    reference: Time | None = None,
    half_window_min: float | None = None,
    size: tuple[int, int] = (900, 240),
) -> NDArray[np.uint8]:
    """BGR image of a SessionAnalysis (its ``stacks``: tag, time, score, sky.altitude_deg)."""
    w, h = size
    img = np.full((h, w, 3), _BG, np.uint8)
    stacks = list(analysis.stacks)
    if not stacks:
        return img
    t0 = min(s.time for s in stacks)
    mins = [float((s.time - t0).sec) / 60 for s in stacks]
    if reference is not None:
        mins_ref = float((reference - t0).sec) / 60
    lo, hi = min(mins), max(mins)
    if reference is not None and half_window_min:
        lo, hi = min(lo, mins_ref - half_window_min), max(hi, mins_ref + half_window_min)
    pad = max(1.0, 0.04 * (hi - lo))
    lo, hi = lo - pad, hi + pad
    left, right, top, bottom = 44, w - 44, 14, h - 26

    def x(m: float) -> int:
        return int(left + (m - lo) / max(hi - lo, 1e-9) * (right - left))

    def y(v: float, vmax: float = 100.0) -> int:
        return int(bottom - max(0.0, min(v, vmax)) / vmax * (bottom - top))

    font = cv2.FONT_HERSHEY_SIMPLEX
    if reference is not None and half_window_min:
        x0, x1 = x(mins_ref - half_window_min), x(mins_ref + half_window_min)
        over = img.copy()
        cv2.rectangle(over, (x0, top), (x1, bottom), _ASTRO, -1)
        img = np.asarray(cv2.addWeighted(over, 0.12, img, 0.88, 0), dtype=np.uint8)
        cv2.line(img, (x(mins_ref), top), (x(mins_ref), bottom), _ASTRO, 1, cv2.LINE_AA)
    for v in (0, 25, 50, 75, 100):
        cv2.line(img, (left, y(v)), (right, y(v)), _LINE, 1)
        cv2.putText(img, f"{v}", (8, y(v) + 4), font, 0.35, _MUTED, 1, cv2.LINE_AA)
    alts = [
        (m, s.sky.altitude_deg)
        for m, s in zip(mins, stacks, strict=True)
        if s.sky.altitude_deg is not None
    ]
    if len(alts) > 1:
        pts = np.array([[x(m), y(a, 90.0)] for m, a in sorted(alts)], np.int32)
        cv2.polylines(img, [pts], False, _ALT, 1, cv2.LINE_AA)
        cv2.putText(img, "altitude", (right - 60, top + 10), font, 0.35, _ALT, 1, cv2.LINE_AA)
        for a in (0, 45, 90):
            cv2.putText(img, f"{a}", (right + 8, y(a, 90.0) + 4), font, 0.35, _ALT, 1, cv2.LINE_AA)
    for m, s in zip(mins, stacks, strict=True):
        c = (x(m), y(s.score))
        if s.tag in included:
            cv2.circle(img, c, 4, _ASTRO, -1, cv2.LINE_AA)
        else:
            cv2.circle(img, c, 4, _MUTED, 1, cv2.LINE_AA)
    t_lo = t0 + lo / 1440
    for k in range(5):
        m = lo + k * (hi - lo) / 4
        label = (t_lo + (m - lo) / 1440).utc.isot[11:16]
        cv2.putText(img, label, (x(m) - 16, h - 8), font, 0.35, _MUTED, 1, cv2.LINE_AA)
    return img
