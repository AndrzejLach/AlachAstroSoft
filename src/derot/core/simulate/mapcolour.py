"""Natural colours for the downloaded reference maps shown with no photo to match (Ephemeris disc,
Simulation "Moment"). From the AlachPlanets page (docs/design/ephemeris-from-web.md).

Hubble's OPAL maps are not true colour: Saturn 2026a is green with a hue per band and its
equatorial zone burnt out, Neptune is green, Uranus is one filter. Their mean colour is set to the
planet's usual look and the brightness detail is kept. Only reference maps of these planets are
touched: the owner's own maps and photos never change colour."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from derot.core.ephem.bodies import Planet
from derot.core.maps.build import PlanetMap

LOOK_VERSION = 1  # part of the picture and texture cache keys
LUMA = np.asarray([0.2126, 0.7152, 0.0722], np.float32)
EDGE_TRIM_DEG = 3.0  # the last imaged rows next to an unimaged cap are limb streaks
EDGE_FEATHER_DEG = 10.0  # imaged rows fade into the fill over this
RING_RGB = (214.0, 196.0, 160.0)  # the rings' pale cream


@dataclass(frozen=True)
class Look:
    tint: tuple[float, float, float]  # the planet's mean colour
    chroma: float = 1.0  # share of the map's own hues kept round it
    knee: float | None = None  # brightness above this is eased into the room left
    stretch: tuple[float, float] | None = None  # nearly flat maps: seen range spread over this
    smooth_deg: float = 0.0  # grain of a small disc averaged over this


LOOKS: dict[Planet, Look] = {
    Planet.SATURN: Look((1.0, 0.86, 0.62), 0.25, 0.62),
    Planet.URANUS: Look((0.72, 0.90, 0.95), stretch=(0.68, 0.85), smooth_deg=3.0),
    Planet.NEPTUNE: Look((0.45, 0.62, 1.0), stretch=(0.5, 0.85), smooth_deg=1.0),
}


def has_look(m: PlanetMap) -> bool:
    return "refmap_id" in m.log and m.planet in LOOKS


def fill_unseen(img: NDArray[np.float32], seen: NDArray[np.bool_]) -> NDArray[np.float32]:
    """Fill what the map never saw, without a visible edge. Rows partly seen: unseen cells take the
    row's mean. Rows never seen: the band beside them loses its outer EDGE_TRIM_DEG, the gap takes
    that band's mean colour, and the imaged rows fade into it over EDGE_FEATHER_DEG. A gap between
    imaged rows (behind Saturn's rings) goes smoothly from one side's colour to the other's."""
    out = img.copy()
    n = img.shape[0]
    res = 180.0 / n
    count = seen.sum(axis=1)
    any_seen = count > 0
    if not any_seen.any():
        return out
    total = np.where(seen[..., None], img, 0.0).sum(axis=1)
    row_mean = total / np.maximum(count, 1)[:, None]
    out = np.where(seen[..., None], out, row_mean[:, None, :]).astype(np.float32)
    if any_seen.all():
        return out
    idx = np.arange(n)
    bad = np.nonzero(~any_seen)[0]
    dist = np.min(np.abs(idx[:, None] - bad[None, :]), axis=1)  # rows to the nearest unseen row
    trim, feather = round(EDGE_TRIM_DEG / res), max(1, round(EDGE_FEATHER_DEG / res))
    good = dist > trim
    if not good.any():
        return out
    g = np.nonzero(good)[0]

    def side(edge: int, step: int) -> NDArray[np.float64]:
        rows = np.arange(edge, edge + step * feather, step)
        rows = rows[(rows >= 0) & (rows < n)]
        mean: NDArray[np.float64] = row_mean[rows[good[rows]]].mean(axis=0)
        return mean

    fill = np.empty_like(row_mean)
    for row in range(n):
        if good[row]:
            near = int(bad[np.argmin(np.abs(bad - row))])
            fill[row] = side(row, 1 if near < row else -1)
            continue
        k = int(np.searchsorted(g, row))
        up = side(int(g[k - 1]), -1) if k > 0 else None
        down = side(int(g[k]), 1) if k < len(g) else None
        if up is None or down is None:
            only = up if up is not None else down
            assert only is not None
            fill[row] = only
        else:
            f = (row - g[k - 1]) / (g[k] - g[k - 1])
            fill[row] = (1 - f) * up + f * down
    w = np.where(good, np.clip((dist - trim) / feather, 0.0, 1.0), 0.0)[:, None, None]
    res_img: NDArray[np.float32] = (w * out + (1.0 - w) * fill[:, None, :]).astype(np.float32)
    return res_img


def natural_look(m: PlanetMap) -> PlanetMap:
    """The map in the planet's natural colour, 0..1, with no unseen parts. Maps without a look
    (the owner's own, and planets whose reference map is true colour) are returned as they are."""
    if not has_look(m) or "natural_look" in m.log or not m.seen.any():
        return m
    import cv2

    look = LOOKS[m.planet]
    img: NDArray[np.float32] = np.asarray(m.image, np.float32)
    if img.ndim == 2 or img.shape[2] == 1:
        img = np.repeat(img.reshape(*img.shape[:2], 1), 3, axis=2)
    seen = m.seen
    if look.chroma < 1.0:  # each pixel towards its own grey, its brightness kept
        grey = (img @ LUMA)[..., None]
        img = np.asarray(grey + look.chroma * (img - grey), np.float32)
    # in float64: float32 sums over a whole map drift
    mean: NDArray[np.float64] = img[seen].mean(axis=0, dtype=np.float64)
    tint = np.asarray(look.tint, np.float32)
    gains = tint / tint.max() * mean.max() / np.maximum(mean, 1e-6)
    img = np.asarray(img * gains.astype(np.float32), np.float32)
    img = fill_unseen(img, seen)
    if look.smooth_deg > 0:
        sigma = look.smooth_deg / 2.355 / (360.0 / img.shape[1])
        pad = int(4 * sigma) + 1
        wide = np.concatenate([img[:, -pad:], img, img[:, :pad]], axis=1)  # longitude wraps
        img = np.asarray(cv2.GaussianBlur(wide, (0, 0), sigma), np.float32)[:, pad:-pad]
    lum = img @ LUMA
    lo, hi = (float(v) for v in np.percentile(lum[seen], [0.5, 99.5]))
    if look.stretch is not None:
        a, b = look.stretch
        want = a + (b - a) * np.clip((lum - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
        out = img * (want / np.maximum(lum, 1e-6))[..., None]
    else:
        out = img / max(hi, 1e-6)
    if look.knee is not None:
        v = out @ LUMA
        room = 1.0 - look.knee
        eased = look.knee + room * 0.85 * (1.0 - np.exp(-(v - look.knee) / room))
        out = out * (np.where(v > look.knee, eased, v) / np.maximum(v, 1e-6))[..., None]
    return replace(
        m,
        image=np.clip(out, 0.0, 1.0).astype(np.float32),
        coverage=np.ones_like(m.coverage),
        log={**m.log, "natural_look": LOOK_VERSION},
    )


_KEPT: dict[tuple[str, int, int], PlanetMap] = {}


def natural_map(tif: Path) -> PlanetMap:
    """``load_map`` + ``natural_look``; the last two coloured maps are kept (0.5 s to make, and the
    Ephemeris disc asks for the same one at every moment)."""
    from derot.core.maps.globe import load_map

    st = tif.stat()
    key = (str(tif), st.st_mtime_ns, st.st_size)
    hit = _KEPT.get(key)
    if hit is None:
        hit = natural_look(load_map(tif))
        if "natural_look" not in hit.log:
            return hit
        while len(_KEPT) >= 2:
            _KEPT.pop(next(iter(_KEPT)), None)
        _KEPT[key] = hit
    return hit


def ring_level(m: PlanetMap | None, level: NDArray[np.float64]) -> NDArray[np.float64]:
    """The colour nominal rings are drawn relative to: the globe's level, in cream of the same
    brightness when the map has the natural look."""
    if m is None or "natural_look" not in m.log or len(level) != 3:
        return level
    cream = np.asarray(RING_RGB)
    out: NDArray[np.float64] = cream * float(level @ LUMA) / float(cream @ LUMA)
    return out


__all__ = [
    "LOOKS",
    "LOOK_VERSION",
    "Look",
    "fill_unseen",
    "has_look",
    "natural_look",
    "natural_map",
    "ring_level",
]
