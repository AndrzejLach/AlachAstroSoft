"""Process image files with a recipe: writes <name>_proc.tif (+ optional PNG) and a
<name>_proc.tif.process.json holding the exact numbers used (so a result can be reproduced)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from derot.core.ephem.bodies import Planet
from derot.core.ephem.table import guess_planet
from derot.core.io.images import IMAGE_SUFFIXES, read_image
from derot.core.measure.model import Measurement, load_sidecar, save_sidecar, sidecar_path
from derot.core.postprocess import ops
from derot.core.postprocess.finish import apply_frame, load_preset
from derot.core.postprocess.recipe import BUILTINS, Recipe, apply, builtin, resolve

PROC_SUFFIX = "_proc"
EXPORT_SUFFIX = "_export"  # the name the app suggests for Export…


def load_recipe(choice: str) -> Recipe:
    if choice in BUILTINS:
        return builtin(choice)
    p = Path(choice).expanduser()
    if p.exists():
        return Recipe.load(p)
    raise ValueError(f"recipe {choice!r}: not built in ({', '.join(BUILTINS)}) and no such file")


def with_finish(recipe: Recipe, preset: str) -> Recipe:
    """``recipe`` with the Finish steps of a saved preset (or of a .json file)."""
    return Recipe.from_dict(recipe.to_dict() | load_preset(preset))


def measurement_for(path: Path) -> Measurement | None:
    sc = sidecar_path(path)
    return load_sidecar(sc) if sc.exists() else None


def _map_planet(path: Path) -> Planet | None:
    from derot.core.postprocess.mapmode import map_json

    try:
        return Planet.parse(json.loads(map_json(path).read_text())["planet"])
    except (OSError, ValueError, KeyError):
        return guess_planet(path)


def list_images(folder: Path) -> list[Path]:
    """Images of a folder to process: no processed results, no PNG twin of a TIFF, and of a
    maps folder only the cylindrical maps (polar views and PNGs are remade from them)."""
    from derot.core.postprocess.mapmode import map_products
    from derot.core.postprocess.ringmode import is_ring_map

    products = map_products(folder)
    imgs = [
        f
        for f in sorted(folder.iterdir())
        if f.suffix.lower() in IMAGE_SUFFIXES
        and PROC_SUFFIX not in f.stem
        and not f.stem.endswith(EXPORT_SUFFIX)
        and (f not in products or is_ring_map(f))  # Saturn's ring map is processed too
    ]
    # a PNG twin of a TIFF (derotation previews) would give the same <name>_proc.tif
    tiffs = {f.stem for f in imgs if f.suffix.lower() in (".tif", ".tiff")}
    return [f for f in imgs if f.suffix.lower() != ".png" or f.stem not in tiffs]


def output_path(path: Path, out_dir: Path | None = None, new_version: bool = False) -> Path:
    """<name>_proc.tif; with ``new_version`` the first free of <name>_proc.tif,
    <name>_proc_v2.tif, <name>_proc_v3.tif, ... so an earlier result is never overwritten."""
    folder = out_dir or path.parent
    target = folder / f"{path.stem}{PROC_SUFFIX}.tif"
    k = 2
    while new_version and target.exists():
        target = folder / f"{path.stem}{PROC_SUFFIX}_v{k}.tif"
        k += 1
    return target


def _render_file(
    path: Path, recipe: Recipe, planet: Planet | None = None
) -> tuple[ops.F32, Recipe, dict[str, Any], Measurement | None]:
    """The image (or planet map, or ring map) with the recipe: picture, resolved recipe, facts,
    and the picture's own measurement when the finish's frame moved the planet."""
    from derot.core.postprocess import mapmode, ringmode

    data = read_image(path).data
    img, _scale = ops.to_float(data)
    is_rings = ringmode.is_ring_map(path)
    is_map = mapmode.is_map(path)
    framed: Measurement | None = None
    m = None if is_map or is_rings else measurement_for(path)
    pl = planet or (m.target if m else _map_planet(path) if is_map else guess_planet(path))
    if is_rings:  # Saturn's ring map: processed like a map (core/postprocess/ringmode.py)
        pl = planet or Planet.SATURN
        seen = ringmode.ring_seen(data)
        rad = ringmode.ring_radius_px(path, img.shape[0])
        resolved, facts = mapmode.resolve_map(recipe, img, pl, seen, rad)
        facts["rings"] = True
        out = mapmode.apply_map(resolved.manual(), img, pl, seen, rad)
    elif is_map:  # the seen part of the map is the planet (core/postprocess/mapmode.py)
        seen = mapmode.seen_mask(data)
        resolved, facts = mapmode.resolve_map(recipe, img, pl, seen)
        out = mapmode.apply_map(resolved.manual(), img, pl, seen)
    else:
        resolved, facts = resolve(recipe, img, m, pl, path)
        out = apply(resolved.manual(), img, m, pl, path)  # resolved once (auto is not redone)
        if resolved.frame.enabled:
            size = out.shape[:2]
            out, om, g = apply_frame(resolved.frame, out, m, img)
            if om is not m:
                framed = om
            facts["frame"] = {"size": [g.width, g.height], "from": [size[1], size[0]]}
    return out, resolved, facts, framed


EXPORT_FORMATS = (".tif", ".tiff", ".png", ".jpg", ".jpeg")
JPEG_QUALITY = 95


def export_file(path: Path, recipe: Recipe, target: Path, planet: Planet | None = None) -> Path:
    """The processed picture alone at ``target``, in the format its suffix names: 16-bit TIFF or
    PNG, or 8-bit JPEG (quality 95, full colour resolution). Never writes over the source."""
    import cv2
    import tifffile

    if target.suffix.lower() not in EXPORT_FORMATS:
        raise ValueError(f"cannot export {target.suffix or 'without a suffix'}: use tif, png, jpg")
    if target.exists() and target.samefile(path):
        raise ValueError("that is the original image: choose another name")
    out = _render_file(path, recipe, planet)[0]
    if target.suffix.lower() in (".jpg", ".jpeg"):
        arr = np.asarray(ops.from_float(out, 255.0)).astype(np.uint8)
        params = [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY]
        params += [cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444]
    else:
        arr, params = ops.from_float(out, 65535.0), []
    if target.suffix.lower() in (".tif", ".tiff"):
        tifffile.imwrite(target, arr, photometric="rgb" if arr.ndim == 3 else "minisblack")
        return target
    bgr = np.ascontiguousarray(arr[..., ::-1]) if arr.ndim == 3 else arr
    ok, buf = cv2.imencode(target.suffix.lower(), bgr, params)
    if not ok:
        raise OSError(f"could not encode {target.name}")
    target.write_bytes(bytes(buf))
    return target


def process_file(
    path: Path,
    recipe: Recipe,
    out_dir: Path | None = None,
    png: bool = False,
    planet: Planet | None = None,
    new_version: bool = False,
) -> tuple[Path, Recipe, dict[str, Any]]:
    import cv2
    import tifffile

    from derot.core.postprocess import mapmode, ringmode

    is_rings = ringmode.is_ring_map(path)
    is_map = mapmode.is_map(path)
    out, resolved, facts, framed = _render_file(path, recipe, planet)
    target = output_path(path, out_dir, new_version)
    target.parent.mkdir(parents=True, exist_ok=True)
    arr = ops.from_float(out, 65535.0)
    tifffile.imwrite(target, arr, photometric="rgb" if arr.ndim == 3 else "minisblack")
    if is_rings:  # flat ring map + rings from above at the processed colour
        ringmode.write_products(path, target, out)
    elif is_map:  # .map.json, PNG with unseen grey, polar views from the processed map
        mapmode.write_products(path, target, out, resolved.to_dict())
    elif png:
        cv2.imwrite(str(target.with_suffix(".png")), arr[..., ::-1] if arr.ndim == 3 else arr)
    _write_framed_measurement(target, path, framed)
    meta = {"source": path.name, "recipe": resolved.to_dict(), "facts": facts}
    target.with_name(target.name + ".process.json").write_text(
        json.dumps(meta, indent=1, default=str)
    )
    return target, resolved, facts


def _write_framed_measurement(target: Path, source: Path, m: Measurement | None) -> None:
    """A framed picture's planet is elsewhere than its source's: it gets its own measurement
    (Simulation reads it). One left by an earlier framed version of ``target`` is removed."""
    if m is not None:
        m.image = target.name
        m.fit["framed_from"] = source.name
        save_sidecar(m, target)
        return
    sc = sidecar_path(target)
    if sc.exists() and "framed_from" in load_sidecar(sc).fit:
        sc.unlink()


def _process_task(args: tuple[Path, dict[str, Any], Path | None, bool]) -> Path:
    path, recipe, out_dir, png = args
    import cv2

    cv2.setNumThreads(1)  # one image per process: the processes share the cores
    return process_file(path, Recipe.from_dict(recipe), out_dir, png)[0]


def process_files(
    paths: list[Path],
    recipe: Recipe,
    out_dir: Path | None = None,
    png: bool = False,
    progress: Callable[[str], None] | None = None,
    overwrite: bool = False,
    workers: int | None = None,
    cancel: Any = None,
) -> list[Path]:
    """Process images (folders expanded), several at a time in separate processes; each output
    is the same as processing that image alone. Returns the outputs in input order."""
    import os
    from concurrent.futures import ProcessPoolExecutor, as_completed

    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            files += list_images(p)
        else:
            files.append(p)
    out: dict[Path, Path] = {}
    todo = []
    for f in files:
        target = output_path(f, out_dir)
        if target.exists() and not overwrite:
            out[f] = target
        else:
            todo.append(f)
    n = len(files)
    w = workers if workers is not None else max(1, (os.cpu_count() or 2) - 1)
    if w <= 1 or len(todo) < 3:
        for f in todo:
            if cancel is not None and cancel.is_set():
                break
            if progress:
                progress(f"[{len(out) + 1}/{n}] {f.name}")
            out[f] = process_file(f, recipe, out_dir, png)[0]
    else:
        rd = recipe.to_dict()
        with ProcessPoolExecutor(max_workers=min(w, len(todo))) as ex:
            futures = {ex.submit(_process_task, (f, rd, out_dir, png)): f for f in todo}
            for fut in as_completed(futures):
                f = futures[fut]
                out[f] = fut.result()
                if progress:
                    progress(f"[{len(out)}/{n}] {f.name}")
                if cancel is not None and cancel.is_set():
                    for other in futures:
                        other.cancel()
                    break
    return [out[f] for f in files if f in out]
