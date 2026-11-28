"""`derot derotate`: combine measured images into derotated images (single or a series)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from derot.core.derotate.engine import DerotateOptions
from derot.core.derotate.session import (
    choose_frames,
    find_measured,
    parse_reference,
    run_derotation,
    series_epochs,
)
from derot.core.ephem.rotation import default_systems
from derot.core.ephem.table import parse_step


def derotate_cmd(
    paths: Annotated[list[Path], typer.Argument(help="Measured images or folders", exists=True)],
    ref: Annotated[str, typer.Option(help="mid, HH:MM[:SS], ISO time or an image name")] = "mid",
    window: Annotated[
        str | None, typer.Option(help="Use frames within this span, e.g. 20m")
    ] = None,
    count: Annotated[
        int | None, typer.Option(help="Use the N frames nearest the reference")
    ] = None,
    every: Annotated[
        str | None, typer.Option(help="Make a series: one image every e.g. 2m (needs --window)")
    ] = None,
    system: Annotated[
        str | None,
        typer.Option(help="Longitude system: I, II, III (default: II Jupiter, III Saturn)"),
    ] = None,
    view: Annotated[
        str, typer.Option(help="corrected (unmirrored, axis up) or captured")
    ] = "corrected",
    out: Annotated[
        Path | None, typer.Option(help="Output folder (default: <folder>/derotated)")
    ] = None,
    sidecars: Annotated[
        Path | None, typer.Option(help="Folder holding the .derot.json files")
    ] = None,
) -> None:
    """Derotate and stack measured images to a reference time (WinJUPOS-style derotation)."""
    images, missing = find_measured(paths, sidecars)
    if missing:
        typer.echo(
            f"{len(missing)} images have no measurement (run `derot measure` first)", err=True
        )
    if not images:
        typer.echo("No measured images found.")
        raise typer.Exit(1)
    if len({mi.meas.target for mi in images}) > 1:
        typer.echo("Images of more than one planet: pass one planet's images.", err=True)
        raise typer.Exit(1)
    if len({mi.meas.image_size for mi in images}) > 1:
        typer.echo("Note: images of different sizes; each keeps its own measurement.", err=True)
    opts = DerotateOptions(view=view)
    if system:
        planet = images[0].meas.target
        match = [s for s in default_systems(planet) if s.name.upper() == system.upper()]
        if not match:
            typer.echo(f"System {system} not available for {planet.value}", err=True)
            raise typer.Exit(1)
        opts.system = match[0]
    win = parse_step(window).sec / 60.0 if window else None
    out_dir = out or (images[0].path.parent / "derotated")

    if every:
        if win is None:
            typer.echo("--every needs --window", err=True)
            raise typer.Exit(1)
        epochs = series_epochs(images, win, parse_step(every).sec / 60.0)
    else:
        epochs = [parse_reference(ref, images)]
    for epoch in epochs:
        chosen = choose_frames(images, epoch, win, count)
        if not chosen:
            typer.echo(f"{epoch.utc.isot[:19]}: no frames in range", err=True)
            continue
        path, res = run_derotation(chosen, epoch, opts, out_dir)
        span = res.measurement.fit["span_min"]
        typer.echo(
            f"{path.name}: {len(chosen)} frames over {span:.1f} min, "
            f"system {res.log['system']}, limb darkening k={res.log['limb_darkening_k']}"
        )
    typer.echo(f"output in {out_dir}")
