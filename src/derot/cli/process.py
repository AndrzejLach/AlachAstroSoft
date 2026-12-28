"""`derot process`: post-process images (derotated or not) with a recipe."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from derot.core.postprocess.recipe import BUILTINS
from derot.core.postprocess.run import load_recipe, parse_formats, process_files, with_finish


def process_cmd(
    paths: Annotated[list[Path], typer.Argument(help="Images or folders", exists=True)],
    recipe: Annotated[
        str, typer.Option(help=f"{', '.join(BUILTINS)} or a recipe .json file")
    ] = "auto",
    png: Annotated[bool, typer.Option(help="Also write a PNG next to the 16-bit TIFF")] = False,
    formats: Annotated[
        str | None,
        typer.Option("--format", help="tif, png, jpg or several: tif,jpg (default: tif)"),
    ] = None,
    out: Annotated[
        Path | None, typer.Option(help="Output folder (default: next to images)")
    ] = None,
    overwrite: Annotated[bool, typer.Option(help="Redo images processed before")] = False,
    finish: Annotated[
        str | None,
        typer.Option(help="Finish preset saved in the app (Process, Finish), or a .json file"),
    ] = None,
) -> None:
    """Colour, levels, deconvolution, wavelets, deringing and local contrast - manual or auto.
    Writes <name>_proc.tif and <name>_proc.tif.process.json (the exact settings used).
    Planet maps (`derot map` TIFFs, or a night's maps/ folder) are processed as maps: the seen
    part is the planet, longitude wraps, and the polar views + PNGs are remade from the result
    (`derot globe` then uses it)."""
    try:
        r = load_recipe(recipe)
        if finish:
            r = with_finish(r, finish)
        fmts = parse_formats(formats + (",png" if png else "")) if formats else None
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    done = process_files(
        paths,
        r,
        out,
        png,
        progress=lambda s: typer.echo(s, err=True),
        overwrite=overwrite,
        formats=fmts,
    )
    for p in done:
        typer.echo(str(p))
    typer.echo(f"{len(done)} processed with recipe {r.name}")


def animate_cmd(
    folder: Annotated[
        Path, typer.Argument(help="Folder of processed images (*_proc.tif)", exists=True)
    ],
    fps: Annotated[float, typer.Option(help="Frame rate (frames per second)")] = 8.0,
    reverse: Annotated[
        bool,
        typer.Option(
            "--reverse/--no-reverse", help="Add the reversed sequence at the end (forth and back)"
        ),
    ] = False,
    formats: Annotated[str, typer.Option(help="apng, gif, webp (comma-separated)")] = "gif",
) -> None:
    """Animation of the processed images of a folder (e.g. a rolling series' raw/ folder after
    derot process). Written to <folder>/animation/."""
    from derot.core.postprocess.animate import animate_folder

    fmts = tuple(x.strip().lower() for x in formats.split(",") if x.strip())
    try:
        frames, anims = animate_folder(
            folder, fmts, fps, reverse, progress=lambda s: typer.echo(s, err=True)
        )
    except (ValueError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(
        f"{len(frames)} processed images at {fps:g} fps" + (" + reversed" if reverse else "")
    )
    for a in anims:
        typer.echo(str(a))
