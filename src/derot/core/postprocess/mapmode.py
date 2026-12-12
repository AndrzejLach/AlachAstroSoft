"""Post-processing of planet maps (``derot map`` output): the seen part of the map takes the
place of the planet's disc.

A cylindrical map has no limb, no sky and no moons, and it wraps around in longitude. So the
recipe runs on a padded copy: wrapped left and right (sharpening crosses longitude 0/360
without a seam on the globe), mirrored at the top and bottom, and the unseen parts filled with
a smooth continuation of the seen ones (nothing rings against the grey "not seen" areas).
Inside, every planet mask is the seen area (ops.fixed_mask); steps that need sky or moons are
off (recipe.disc_only). The result is cropped back and the unseen parts are 0 again, so the
globe, the polar views and the next processing still know what was seen.

A processed map ``<map>_proc.tif`` gets its own ``.map.json`` (the map's, with
``processed_from``), north and south polar views remade from it and PNGs with the map's
look (unseen grey) but its own colour and levels (no display balance or stretch).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from derot.core.ephem.bodies import Planet
from derot.core.postprocess import ops

F32 = NDArray[np.float32]
MAX_PAD = 128  # px: more than the widest wavelet layer and local-contrast radius
_POLES = ("north", "south")


# --- recognising maps ----------------------------------------------------------------------------


def map_json(path: Path) -> Path:
    return path.with_name(path.name.removesuffix(path.suffix) + ".map.json")


def is_map(path: Path) -> bool:
    """A cylindrical map TIFF written by ``derot map`` (or processed here): its .map.json is
    beside it. Polar views, coverage strips and PNGs are not maps to process."""
    return path.suffix.lower() in (".tif", ".tiff") and map_json(path).exists()


def map_products(folder: Path) -> set[Path]:
    """Files in ``folder`` made from a map that are not themselves maps to process: polar
    views, PNGs, coverage strips, textures, globes, processed versions."""
    out: set[Path] = set()
    bases = [j.name.removesuffix(".map.json") for j in folder.glob("*.map.json")]
    for f in folder.iterdir():
        for b in bases:
            if f.name.startswith(b) and not (f.suffix.lower() == ".tif" and f.stem == b):
                rest = f.stem[len(b) :]
                if rest == "" or rest.startswith("_"):
                    out.add(f)
    return out


def seen_mask(img: NDArray[Any]) -> NDArray[np.bool_]:
    """Seen map pixels: anything above 0 (``derot map`` writes unseen pixels as 0)."""
    a = img if img.ndim == 2 else img.max(axis=2)
    out: NDArray[np.bool_] = np.asarray(a > 0)
    return out


def map_radius_px(width: int) -> float:
    """The planet's equatorial radius in map pixels (360 degrees = the map's width)."""
    return width / (2.0 * math.pi)


# --- padding, filling, masks ---------------------------------------------------------------------


def _blur(x: F32, s: float) -> F32:
    """Gaussian blur of any width (wide ones on a shrunken copy: same result, far faster)."""
    if s <= 4:
        return np.asarray(cv2.GaussianBlur(x, (0, 0), s), np.float32)
    f = s / 4.0
    h, w = x.shape[:2]
    small = cv2.resize(
        x, (max(1, round(w / f)), max(1, round(h / f))), interpolation=cv2.INTER_AREA
    )
    small = cv2.GaussianBlur(small, (0, 0), 4.0)
    return np.asarray(cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR), np.float32)


def fill_unseen(img: F32, seen: NDArray[np.bool_]) -> F32:
    """Unseen pixels replaced by a smooth continuation of the seen ones (normalised blur with
    ever wider kernels), so filters reaching across the seen edge find no step."""
    a = img if img.ndim == 3 else img[..., None]
    out = a.copy()
    w = seen.astype(np.float32)
    todo = ~seen
    s = 2.0
    while todo.any() and s <= 4 * max(a.shape[:2]):
        den = _blur(w, s)
        num = np.stack([_blur(a[..., c] * w, s) for c in range(a.shape[2])], axis=2)
        ok = todo & (den > 1e-3)
        out[ok] = num[ok] / den[ok][:, None]
        todo &= ~ok
        s *= 2.0
    if todo.any():
        out[todo] = a[seen].mean(axis=0) if seen.any() else 0.0
    res = out.astype(np.float32)
    return res if img.ndim == 3 else res[..., 0]


def pad_size(width: int) -> int:
    return int(min(MAX_PAD, width // 2))


def pad(img: NDArray[Any], p: int) -> NDArray[Any]:
    """Wrapped left/right (longitude), mirrored top/bottom."""
    a = cv2.copyMakeBorder(img, 0, 0, p, p, cv2.BORDER_WRAP)
    return np.asarray(cv2.copyMakeBorder(a, p, p, 0, 0, cv2.BORDER_REFLECT))


def crop(img: NDArray[Any], p: int) -> NDArray[Any]:
    return img[p : img.shape[0] - p, p : img.shape[1] - p] if p else img


def masks(seen: NDArray[np.bool_]) -> tuple[F32, F32]:
    """Planet mask = the seen area (slightly soft); the sharpening mask fades out over a few
    pixels inside its edges (edge pixels rest on few, slanted samples)."""
    s8 = seen.astype(np.uint8)
    mask = np.clip(cv2.GaussianBlur(s8.astype(np.float32), (0, 0), 1.0) * 1.5, 0, 1) * seen
    core = cv2.erode(s8, np.ones((7, 7), np.uint8)).astype(np.float32)
    inner = cv2.GaussianBlur(core, (0, 0), 2.0) * seen
    return np.asarray(mask, np.float32), np.asarray(inner, np.float32)


class MapWork:
    """The padded, filled map and its masks; ``run`` processes inside the fixed-mask block."""

    def __init__(
        self, img: F32, seen: NDArray[np.bool_] | None = None, radius: float | None = None
    ) -> None:
        self.seen = seen_mask(img) if seen is None else seen
        self.p = pad_size(img.shape[1])
        self.img = pad(fill_unseen(img, self.seen), self.p).astype(np.float32)
        pseen = pad(self.seen.astype(np.uint8), self.p) > 0
        mask, inner = masks(pseen)
        r = map_radius_px(img.shape[1]) if radius is None else radius
        self.fixed = ops.FixedMask(mask, inner, r)

    def finish(self, out: F32) -> F32:
        """Cropped back; unseen = 0, seen kept above 0 (so it stays 'seen' in 16 bits)."""
        res = crop(out, self.p).astype(np.float32)
        a = res if res.ndim == 3 else res[..., None]
        seen = self.seen
        lo = 1.0 / 65535.0
        top = a.max(axis=2)
        lift = np.where(seen & (top < lo), lo, 0.0).astype(np.float32)
        a = a + lift[..., None]
        a[~seen] = 0.0
        return a if res.ndim == 3 else a[..., 0]


def resolve_map(
    recipe: Any,
    img: F32,
    planet: Planet | None,
    seen: NDArray[np.bool_] | None = None,
    radius: float | None = None,
) -> tuple[Any, dict[str, Any]]:
    """recipe.resolve on a map (Auto measured on the seen part). ``radius``: the planet's
    radius in pixels (default: a cylindrical map's, width / 2 pi)."""
    from derot.core.postprocess.recipe import resolve

    w = MapWork(img, seen, radius)
    with ops.fixed_mask(w.fixed):
        r, facts = resolve(recipe, w.img, None, planet)
    facts["map"] = True
    return r, facts


def apply_map(
    recipe: Any,
    img: F32,
    planet: Planet | None,
    seen: NDArray[np.bool_] | None = None,
    radius: float | None = None,
) -> F32:
    """recipe.apply on a map: padded, filled, processed with the seen area as the planet."""
    from derot.core.postprocess.recipe import apply

    w = MapWork(img, seen, radius)
    with ops.fixed_mask(w.fixed):
        out = apply(recipe, w.img, None, planet)
    return w.finish(out)


def scale_seen(seen: NDArray[np.bool_], shape: tuple[int, int]) -> NDArray[np.bool_]:
    """The seen mask of a downscaled preview."""
    small = cv2.resize(seen.astype(np.uint8), (shape[1], shape[0]), interpolation=cv2.INTER_NEAREST)
    out: NDArray[np.bool_] = np.asarray(small > 0)
    return out


# --- writing a processed map ---------------------------------------------------------------------


def write_products(source: Path, target: Path, out: F32, recipe_dict: dict[str, Any]) -> list[Path]:
    """Beside a processed map ``target``: its .map.json, PNG (unseen grey), and the polar views
    the source map had (TIFF + PNG), all from the processed data with its own colour/levels."""
    import tifffile

    from derot.core.maps.build import grid_overlay, polar_view, to_display
    from derot.core.maps.globe import load_map
    from derot.core.maps.sheet import (
        annotate_cylindrical,
        annotate_polar,
        annotated_name,
        facts_from_log,
    )

    log = json.loads(map_json(source).read_text())
    log.update(
        {
            "processed_from": source.name,
            "processed": True,
            "display_balance": None,  # the processed colour is the colour
            "recipe": recipe_dict.get("name", "custom"),
        }
    )
    js = map_json(target)
    js.write_text(json.dumps(log, indent=1, default=float))
    m = load_map(target)
    seen = m.seen
    paths = [js]
    png = target.with_suffix(".png")
    disp = to_display(out, seen, white=1.0)
    facts = facts_from_log(log, processed=True)
    annotated = annotated_name(png)
    cv2.imwrite(str(annotated), annotate_cylindrical(disp, m.lon, m.lat, facts, seen))
    if log.get("grid", True):
        disp = grid_overlay(disp, m)
    cv2.imwrite(str(png), disp)
    paths += [png, annotated]
    stem = target.name.removesuffix(".tif")
    for pole in _POLES:
        if not source.with_name(f"{source.stem}_{pole}.tif").exists():
            continue
        pv = polar_view(m, pole) / 65535.0  # load_map reads 16-bit counts
        pseen = (pv if pv.ndim == 2 else pv.max(axis=2)) > 0
        tif = target.with_name(f"{stem}_{pole}.tif")
        arr = ops.from_float(np.clip(pv, 0, 1), 65535.0)
        tifffile.imwrite(tif, arr, photometric="rgb" if arr.ndim == 3 else "minisblack")
        pp = tif.with_suffix(".png")
        pdisp = to_display(pv, pseen, white=1.0)
        cv2.imwrite(str(pp), pdisp)
        pa = annotated_name(pp)
        cv2.imwrite(str(pa), annotate_polar(pdisp, m.planet, pole, facts, seen=pseen))
        paths += [tif, pp, pa]
    return paths


def processed_versions(tif: Path) -> list[Path]:
    """Processed versions of a map, oldest first: <map>_proc.tif, <map>_proc_v2.tif, ..."""
    stem = tif.name.removesuffix(".tif")
    out = [
        p
        for p in tif.parent.glob(f"{stem}_proc*.tif")
        if re.fullmatch(re.escape(stem) + r"_proc(_v\d+)?", p.stem) and map_json(p).exists()
    ]
    return sorted(out, key=lambda p: (p.stat().st_mtime, p.name))


def newest_processed(tif: Path) -> Path | None:
    v = processed_versions(tif)
    return v[-1] if v else None


def original_map(tif: Path) -> Path:
    """The map a processed version was made from (itself for an original)."""
    m = re.fullmatch(r"(.+)_proc(_v\d+)?", tif.stem)
    if m and is_map(tif):
        src = tif.with_name(m.group(1) + ".tif")
        if src.exists():
            return src
    return tif


__all__ = [
    "MapWork",
    "apply_map",
    "fill_unseen",
    "is_map",
    "map_json",
    "map_products",
    "map_radius_px",
    "newest_processed",
    "original_map",
    "processed_versions",
    "resolve_map",
    "scale_seen",
    "seen_mask",
    "write_products",
]
