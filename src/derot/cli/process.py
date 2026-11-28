"""`derot process`: post-process images (derotated or not) with a recipe."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from derot.core.postprocess.recipe import BUILTINS
from derot.core.postprocess.run import load_recipe, process_files


def process_cmd(
    paths: Annotated[list[Path], typer.Argument(help="Images or folders", exists=True)],
    recipe: Annotated[
        str, typer.Option(help=f"{', '.join(BUILTINS)} or a recipe .json file")
    ] = "auto",
    png: Annotated[bool, typer.Option(help="Also write a PNG next to the 16-bit TIFF")] = False,
    out: Annotated[
        Path | None, typer.Option(help="Output folder (default: next to images)")
    ] = None,
    overwrite: Annotated[bool, typer.Option(help="Redo images processed before")] = False,
) -> None:
    """Colour, levels, deconvolution, wavelets, deringing and local contrast - manual or auto.
    Writes <name>_proc.tif and <name>_proc.tif.process.json (the exact settings used)."""
    try:
        r = load_recipe(recipe)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    done = process_files(
        paths, r, out, png, progress=lambda s: typer.echo(s, err=True), overwrite=overwrite
    )
    for p in done:
        typer.echo(str(p))
    typer.echo(f"{len(done)} processed with recipe {r.name}")
