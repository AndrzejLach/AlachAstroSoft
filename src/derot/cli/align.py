"""`derot align-rgb`: align the colour channels of stacks without derotating them."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from derot.core.io.images import IMAGE_SUFFIXES, read_image


def align_rgb_cmd(
    paths: Annotated[list[Path], typer.Argument(help="Stacks or folders", exists=True)],
    out: Annotated[
        Path | None, typer.Option(help="Output folder (default: next to images)")
    ] = None,
    smooth: Annotated[
        int, typer.Option(help="Running median over this many frames (1 = each frame alone)")
    ] = 7,
) -> None:
    """Measure the red/blue shift against green in each stack (edges, refined; smoothed over
    neighbouring frames because dispersion changes slowly) and write <name>_rgb.tif copies.
    The originals are never changed."""
    import tifffile

    from derot.core.analysis.rgb import running_median_shifts
    from derot.core.io.pairs import is_derived
    from derot.core.io.timestamps import capture_time
    from derot.core.measure.model import load_sidecar, sidecar_path
    from derot.core.postprocess import ops

    files: list[Path] = []
    for p in paths:
        files += (
            sorted(f for f in p.iterdir() if f.suffix.lower() in IMAGE_SUFFIXES)
            if p.is_dir()
            else [p]
        )
    files = [f for f in files if not is_derived(f) and not f.stem.endswith("_rgb")]
    files.sort(key=lambda f: capture_time(f).time.jd)
    datas, measured, times = [], [], []
    for f in files:
        data = read_image(f).data
        if data.ndim != 3:
            typer.echo(f"{f.name}: not a colour image, skipped", err=True)
            continue
        m = load_sidecar(sidecar_path(f)) if sidecar_path(f).exists() else None
        img, _ = ops.to_float(data)
        found = ops.rgb_shifts(img, ops.planet_mask(img, m))
        datas.append((f, data))
        measured.append([list(found["r"]), list(found["b"])])
        times.append(float(capture_time(f).time.unix))
    if not datas:
        typer.echo("No colour stacks found.")
        raise typer.Exit(1)
    used = running_median_shifts(times, measured, k=max(1, smooth))  # type: ignore[arg-type]
    for (f, data), sh, raw in zip(datas, used, measured, strict=True):
        assert sh is not None
        dst = (out or f.parent) / f"{f.stem}_rgb.tif"
        dst.parent.mkdir(parents=True, exist_ok=True)
        aligned = ops.align_stack(data, sh)
        tifffile.imwrite(dst, aligned, photometric="rgb")
        typer.echo(
            f"{f.name}: R {sh[0][0]:+.2f},{sh[0][1]:+.2f}  B {sh[1][0]:+.2f},{sh[1][1]:+.2f} px"
            f"  (this frame alone: B {raw[1][0]:+.2f},{raw[1][1]:+.2f}) -> {dst.name}"
        )
