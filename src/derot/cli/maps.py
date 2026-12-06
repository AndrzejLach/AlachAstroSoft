"""`derot map`: unroll a night's measured stacks into a cylindrical map and polar views."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer


def map_cmd(
    paths: Annotated[
        list[Path], typer.Argument(help="Measured stacks or night folders", exists=True)
    ],
    system: Annotated[
        str | None,
        typer.Option(help="Longitude system: I, II, III (default: II Jupiter, III Saturn)"),
    ] = None,
    proj: Annotated[
        str, typer.Option(help="Projections: cyl, north, south (comma-separated)")
    ] = "cyl,north,south",
    res: Annotated[float, typer.Option(help="Map pixel size in degrees")] = 0.25,
    lat_limit: Annotated[
        float, typer.Option(help="Cylindrical map from -L to +L degrees latitude")
    ] = 90.0,
    source: Annotated[str, typer.Option(help="conv (sharpened twins) or raw stacks")] = "conv",
    lon_right: Annotated[
        bool,
        typer.Option(
            "--lon-right",
            help="Longitude increasing to the right (default: to the left, as on the disc)",
        ),
    ] = False,
    grid: Annotated[
        bool, typer.Option("--grid/--no-grid", help="Draw a 30 degree grid on the PNG")
    ] = True,
    all_frames: Annotated[
        bool, typer.Option("--all", help="Use every measured stack (no frame selection)")
    ] = False,
    out: Annotated[Path | None, typer.Option(help="Output folder (default: <folder>/maps)")] = None,
    balance: Annotated[
        bool,
        typer.Option(
            "--balance/--no-balance",
            help="Neutral colour in the PNGs (the TIFFs always keep the stacks' colour)",
        ),
    ] = True,
    rings: Annotated[
        bool,
        typer.Option(
            "--rings/--no-rings",
            help="Saturn: also a ring map (flat strip, plan view, profile) of the same stacks",
        ),
    ] = True,
    annotate: Annotated[
        bool,
        typer.Option(
            "--annotate/--no-annotate",
            help="Also <picture>_annotated.png: title, description, grid and degree labels",
        ),
    ] = True,
) -> None:
    """Planet map (WinJUPOS-style map projection) from a night's measured stacks."""
    from derot.core.derotate.session import find_measured
    from derot.core.maps import MapOptions
    from derot.core.maps_session import parse_projections, run_map, system_for

    try:
        projections = parse_projections(proj)
        images, _ = find_measured(paths, None, None, [])
        sys_ = system_for(images[0].meas.target, system) if images else None
        opts = MapOptions(
            system=sys_,
            res_deg=res,
            lat_limit=lat_limit,
            lon_increasing="right" if lon_right else "left",
        )
        run = run_map(
            paths,
            opts,
            projections,
            source,
            out,
            grid,
            all_frames,
            progress=lambda t: typer.echo(t, err=True),
            balance=balance,
            rings=rings,
            annotate=annotate,
        )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    for w in run.warnings:
        typer.echo(w, err=True)
    log = run.map.log
    typer.echo(
        f"{len(run.frames)} stacks, system {log['system']}, "
        f"{log['longitude_covered_pct']} % of longitudes seen"
    )
    for p in run.paths:
        typer.echo(f"  {p}")
