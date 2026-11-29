"""Process image files with a recipe: writes <name>_proc.tif (+ optional PNG) and a
<name>_proc.tif.process.json holding the exact numbers used (so a result can be reproduced)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from derot.core.ephem.bodies import Planet
from derot.core.ephem.table import guess_planet
from derot.core.io.images import IMAGE_SUFFIXES, read_image
from derot.core.measure.model import Measurement, load_sidecar, sidecar_path
from derot.core.postprocess import ops
from derot.core.postprocess.recipe import BUILTINS, Recipe, apply, builtin, resolve

PROC_SUFFIX = "_proc"


def load_recipe(choice: str) -> Recipe:
    if choice in BUILTINS:
        return builtin(choice)
    p = Path(choice).expanduser()
    if p.exists():
        return Recipe.load(p)
    raise ValueError(f"recipe {choice!r}: not built in ({', '.join(BUILTINS)}) and no such file")


def measurement_for(path: Path) -> Measurement | None:
    sc = sidecar_path(path)
    return load_sidecar(sc) if sc.exists() else None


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

    data = read_image(path).data
    img, _scale = ops.to_float(data)
    m = measurement_for(path)
    pl = planet or (m.target if m else guess_planet(path))
    resolved, facts = resolve(recipe, img, m, pl, path)
    out = apply(resolved.manual(), img, m, pl, path)  # resolved once (auto is not redone)
    target = output_path(path, out_dir, new_version)
    target.parent.mkdir(parents=True, exist_ok=True)
    arr = ops.from_float(out, 65535.0)
    tifffile.imwrite(target, arr, photometric="rgb" if arr.ndim == 3 else "minisblack")
    if png:
        cv2.imwrite(str(target.with_suffix(".png")), arr[..., ::-1] if arr.ndim == 3 else arr)
    meta = {"source": path.name, "recipe": resolved.to_dict(), "facts": facts}
    target.with_name(target.name + ".process.json").write_text(
        json.dumps(meta, indent=1, default=str)
    )
    return target, resolved, facts


def process_files(
    paths: list[Path],
    recipe: Recipe,
    out_dir: Path | None = None,
    png: bool = False,
    progress: Callable[[str], None] | None = None,
    overwrite: bool = False,
) -> list[Path]:
    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            imgs = [
                f
                for f in p.iterdir()
                if f.suffix.lower() in IMAGE_SUFFIXES and PROC_SUFFIX not in f.stem
            ]
            # a PNG twin of a TIFF (derotation previews) would give the same <name>_proc.tif
            tiffs = {f.stem for f in imgs if f.suffix.lower() in (".tif", ".tiff")}
            files += sorted(f for f in imgs if f.suffix.lower() != ".png" or f.stem not in tiffs)
        else:
            files.append(p)
    out = []
    for i, f in enumerate(files):
        target = output_path(f, out_dir)
        if target.exists() and not overwrite:
            out.append(target)
            continue
        if progress:
            progress(f"[{i + 1}/{len(files)}] {f.name}")
        out.append(process_file(f, recipe, out_dir, png)[0])
    return out
