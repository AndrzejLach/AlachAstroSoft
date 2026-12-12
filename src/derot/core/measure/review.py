"""Overlay drawings for visual review (contact sheets, UI previews).

Colours follow the Alach design system: fitted geometry in `astro` teal, predictions
(rings, moons) in `run` orange, labels in `sky-ink`, on the photo's own black.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.moons import moon_positions
from derot.core.ephem.rings import saturn_rings
from derot.core.measure.model import Measurement

# BGR
ASTRO = (89, 122, 255)  # astro accent "Mars rust" (BGR)
RUN = (43, 166, 255)
SKY_INK = (230, 209, 201)
REVIEW = (60, 60, 230)


# images above this many values take their display levels from a regular subsample
_LEVEL_SAMPLES = 1 << 22


def display_levels(a: NDArray[Any]) -> tuple[float, float]:
    """1st and 99.95th percentile of every value; a large image is sampled on a regular grid
    (every k-th row and column, about 4 M values) instead of sorting all of it."""
    sample = a
    if a.size > _LEVEL_SAMPLES:
        k = math.ceil(math.sqrt(a.size / _LEVEL_SAMPLES))
        sample = a[::k, ::k]
    lo, hi = np.percentile(sample, [1, 99.95])
    return float(lo), float(hi)


def to_display(data: NDArray[Any]) -> NDArray[np.uint8]:
    a = data.astype(np.float32)
    if a.ndim == 3:
        a = a[..., ::-1]  # RGB -> BGR
    lo, hi = display_levels(a)
    scaled = np.clip((a - lo) * np.float32(1 / max(hi - lo, 1e-9)), 0, 1) ** np.float32(0.8) * 255
    out: NDArray[np.uint8] = scaled.astype(np.uint8)
    if out.ndim == 2:
        out = np.asarray(cv2.cvtColor(out, cv2.COLOR_GRAY2BGR), dtype=np.uint8)
    return out


def to_display_moons(data: NDArray[Any], m: Any) -> NDArray[np.uint8]:
    """to_display with the moons lifted (asinh, off the planet only) - for viewing."""
    from derot.core.postprocess import ops

    img, _ = ops.to_float(data)
    guard = max(4.0, 0.10 * float(m.eq_radius_px)) if m is not None else 8.0
    strength = max(ops.auto_moon_strength(img, m, guard), 0.65)
    lifted = ops.highlight_moons(img, m, strength, guard)
    return to_display(lifted)


def to_display_edges(data: NDArray[Any]) -> NDArray[np.uint8]:
    """Each channel's edges in its own colour (BGR out): aligned channels give white edges,
    a red/blue shift shows as coloured fringes."""
    from derot.core.postprocess.ops import _edges, to_float

    img, _ = to_float(data)
    if img.ndim != 3:
        return to_display(data)
    e = np.stack([_edges(img[..., c]) for c in (2, 1, 0)], axis=-1)  # BGR
    e = np.clip(e / max(float(np.percentile(e, 99.7)), 1e-6), 0, 1) ** 0.7
    out: NDArray[np.uint8] = (e * 255).astype(np.uint8)
    return out


def _poly(
    img: NDArray[np.uint8],
    pts: NDArray[np.float64],
    color: tuple[int, int, int],
    scale: float = 1.0,
    closed: bool = True,
) -> None:
    p = np.round((pts + 0.5) * scale * 4 - 0.5 * 4).astype(np.int32)
    cv2.polylines(img, [p], closed, color, 1, cv2.LINE_AA, shift=2)


def draw_overlay(
    img: NDArray[np.uint8],
    m: Measurement,
    px_per_arcsec: float | None = None,
    scale: float = 1.0,
    moons: bool = True,
) -> NDArray[np.uint8]:
    out = img.copy()
    _poly(out, m.limb_polygon(720), ASTRO, scale)
    # equator and central meridian
    t = np.linspace(-1, 1, 60)
    x, y = m.planet_to_image(t, np.zeros_like(t))
    _poly(out, np.stack([x, y], 1), ASTRO, scale, closed=False)
    lat = np.linspace(-math.pi / 2, math.pi / 2, 60)
    x, y = m.planet_to_image(np.zeros_like(lat), np.sin(lat) * (1 - m.apparent_flattening))
    _poly(out, np.stack([x, y], 1), ASTRO, scale, closed=False)
    if m.target is Planet.SATURN:
        rg = saturn_rings(planet_geometry(Planet.SATURN, m.time))
        sb = abs(math.sin(math.radians(rg.b_earth_deg)))
        tt = np.linspace(0, 2 * math.pi, 360)
        for e in rg.edges:
            if e.name in ("A outer", "B inner", "B outer"):
                x, y = m.planet_to_image(
                    e.semi_major_radii * np.cos(tt), e.semi_major_radii * sb * np.sin(tt)
                )
                _poly(out, np.stack([x, y], 1), RUN, scale)
    if moons and px_per_arcsec:
        _, ms = moon_positions(m.target, m.time)
        for mo in ms:
            x, y = m.sky_to_image(mo.offset.east_arcsec, mo.offset.north_arcsec, px_per_arcsec)
            cx, cy = round((x + 0.5) * scale), round((y + 0.5) * scale)
            if 0 <= cx < out.shape[1] and 0 <= cy < out.shape[0]:
                cv2.circle(out, (cx, cy), 6, RUN, 1, cv2.LINE_AA)
                cv2.putText(
                    out,
                    mo.name,
                    (cx + 8, cy + 4),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.38,
                    RUN,
                    1,
                    cv2.LINE_AA,
                )
    return out


def contact_sheet(
    items: list[tuple[NDArray[Any], Measurement]],
    out_path: Path,
    px_per_arcsec: float | None = None,
    cols: int = 4,
    tile: int = 300,
) -> Path:
    tiles = []
    for data, m in items:
        disp = draw_overlay(to_display(data), m, px_per_arcsec)
        r = m.eq_radius_px * (2.6 if m.target is Planet.SATURN else 1.5)
        x0, y0 = int(m.center_x - r), int(m.center_y - r)
        x1, y1 = int(m.center_x + r), int(m.center_y + r)
        pad = max(0, -x0, -y0, x1 - disp.shape[1], y1 - disp.shape[0])
        if pad:
            disp = np.asarray(
                cv2.copyMakeBorder(disp, pad, pad, pad, pad, cv2.BORDER_CONSTANT), dtype=np.uint8
            )
            x0, y0, x1, y1 = x0 + pad, y0 + pad, x1 + pad, y1 + pad
        crop = cv2.resize(disp[y0:y1, x0:x1], (tile, tile), interpolation=cv2.INTER_AREA)
        col = REVIEW if m.needs_review else SKY_INK
        q = "-" if m.quality is None else f"{m.quality:.2f}"
        cv2.putText(
            crop,
            f"{m.time.utc.isot[11:19]} UT  q {q}",
            (6, 16),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            col,
            1,
            cv2.LINE_AA,
        )
        if m.needs_review:
            cv2.rectangle(crop, (0, 0), (tile - 1, tile - 1), REVIEW, 2)
        tiles.append(crop)
    rows = []
    for i in range(0, len(tiles), cols):
        row = tiles[i : i + cols]
        row += [np.zeros_like(tiles[0])] * (cols - len(row))
        rows.append(np.hstack(row))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), np.vstack(rows))
    return out_path
