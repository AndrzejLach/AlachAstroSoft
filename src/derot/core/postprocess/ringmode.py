"""Post-processing of Saturn's ring map (``<map>_rings_filled.tif``, Phase 10d).

The ring map is processed like a planet map (core/postprocess/mapmode.py): ring longitude
wraps around (sharpening crosses theta +-180 without a seam), radius is mirrored at the top and
bottom, and the disc-only steps (Background & glow, moons) are off. Every cell counts as seen:
the filled map has a value everywhere. The planet radius for Auto and the radius-scaled
controls is one Saturn radius in ring-map rows (detail in the rings is radial).

A processed ring map ``<map>_rings_filled_proc[_vN].tif`` gets its flat ring map
(``<...>_proc.png``) and the rings from above (``<...>_proc_plan.png``) at its own colour and
levels. Opacity stays the original's (from the radial profile). The globe uses the newest
processed version when processed maps are wanted (core/maps/globe.py rings_for).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

F32 = NDArray[np.float32]
_RING = re.compile(r"(.+)_rings_filled(_proc(_v\d+)?)?")


def ring_base(path: Path) -> Path | None:
    """The original map a ring-map TIFF belongs to (``<map>.tif``), or None if ``path`` is not
    a ring map (original or processed) with its ``<map>.rings.json`` beside it."""
    if path.suffix.lower() not in (".tif", ".tiff"):
        return None
    m = _RING.fullmatch(path.stem)
    if not m:
        return None
    base = path.with_name(m.group(1) + ".tif")
    return base if path.with_name(m.group(1) + ".rings.json").exists() else None


def is_ring_map(path: Path) -> bool:
    return ring_base(path) is not None


def ring_log(path: Path) -> dict[str, Any]:
    base = ring_base(path)
    if base is None:
        raise ValueError(f"{path.name}: not a ring map")
    out: dict[str, Any] = json.loads(base.with_name(base.stem + ".rings.json").read_text())
    return out


def ring_seen(img: NDArray[Any]) -> NDArray[np.bool_]:
    """Every cell of the filled ring map has a value."""
    return np.ones(img.shape[:2], bool)


def ring_radius_px(path: Path, n_rows: int) -> float:
    """One Saturn radius in ring-map rows."""
    log = ring_log(path)
    return n_rows / max(float(log["r_max"]) - float(log["r_min"]), 1e-6)


def processed_ring_versions(map_tif: Path) -> list[Path]:
    """Processed ring maps of a map (any version of it), oldest first."""
    from derot.core.postprocess.mapmode import original_map

    orig = original_map(map_tif)
    stem = orig.name.removesuffix(".tif") + "_rings_filled"
    out = [
        p
        for p in orig.parent.glob(f"{stem}_proc*.tif")
        if re.fullmatch(re.escape(stem) + r"_proc(_v\d+)?", p.stem)
    ]
    return sorted(out, key=lambda p: (p.stat().st_mtime, p.name))


def newest_processed_rings(map_tif: Path) -> Path | None:
    v = processed_ring_versions(map_tif)
    return v[-1] if v else None


def processed_ring_pictures(target: Path) -> dict[str, Path]:
    stem = target.name.removesuffix(".tif")
    return {"strip": target.with_suffix(".png"), "plan": target.with_name(f"{stem}_plan.png")}


def write_products(source: Path, target: Path, out: F32) -> list[Path]:
    """Beside a processed ring map: its flat ring map and the rings from above (with the globe
    from the pole, from the newest processed planet map when there is one), at the processed
    colour and levels (white = the TIFF's full range)."""
    import tifffile

    from derot.core.ephem.bodies import Planet
    from derot.core.maps.globe import GlobeView, levels, load_map, render_globe, to_bgr8
    from derot.core.maps.ringmap import (
        RingMap,
        RingOptions,
        plan_picture,
        ring_files,
        ring_grid,
        strip_picture,
    )
    from derot.core.postprocess.mapmode import newest_processed

    base = ring_base(source)
    assert base is not None
    log = ring_log(source)
    f = ring_files(base)
    seen_img = tifffile.imread(f["seen"]).astype(np.float32)
    seen = (seen_img if seen_img.ndim == 2 else seen_img.max(axis=2)) > 0
    a = out if out.ndim == 3 else out[..., None]
    n_r, n_t = a.shape[:2]
    opts = RingOptions(
        res_r=(log["r_max"] - log["r_min"]) / n_r, res_theta=360.0 / n_t,
        r_min=log["r_min"], r_max=log["r_max"],
    )  # fmt: skip
    r, th = ring_grid(opts)
    rm = RingMap(
        image=np.where(seen[..., None], a, 0).astype(np.float32),
        coverage=seen.astype(np.float32),
        filled=a.astype(np.float32),
        profile=np.median(a, axis=1).astype(np.float32),
        alpha=np.asarray(log["alpha"], np.float32),
        r=r,
        theta=th,
        log=log,
    )
    from_south = bool(log.get("from_south", True))
    pole = None
    try:
        mp = newest_processed(base) or base
        m = load_map(mp, balance=True)
        if m.planet is Planet.SATURN:
            view = GlobeView(lat=-90.0 if from_south else 90.0, size=420, shading="flat")
            lo, hi = levels(m)
            pole = to_bgr8(*render_globe(m, view), lo, hi)
    except (OSError, ValueError, KeyError):
        pole = None
    pics = processed_ring_pictures(target)
    cv2.imwrite(str(pics["strip"]), strip_picture(rm, None, 1.0))
    cv2.imwrite(str(pics["plan"]), plan_picture(rm, None, 1.0, from_south, globe=pole))
    return [pics["strip"], pics["plan"]]


__all__ = [
    "is_ring_map",
    "newest_processed_rings",
    "processed_ring_pictures",
    "processed_ring_versions",
    "ring_base",
    "ring_log",
    "ring_radius_px",
    "ring_seen",
    "write_products",
]
