"""`derot globe`: the planet map wrapped on a 3D globe, still + turn-around animation."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer


def globe_cmd(
    path: Annotated[
        Path, typer.Argument(help="Night folder (its newest map) or a map .tif", exists=True)
    ],
    lat: Annotated[
        str, typer.Option(help="Sub-observer latitude: 'de' (the night's tilt) or degrees")
    ] = "de",
    cm: Annotated[
        float | None, typer.Option(help="Longitude facing you (default: the night's mid CM)")
    ] = None,
    size: Annotated[int, typer.Option(help="Picture size in pixels")] = 600,
    shading: Annotated[
        str, typer.Option(help="limb (like a photo), flat (like the map) or phase")
    ] = "limb",
    axis: Annotated[
        float, typer.Option(help="North pole direction, degrees counter-clockwise from up")
    ] = 0.0,
    turn: Annotated[
        str, typer.Option(help="full (one rotation), seen (swing over the seen part) or none")
    ] = "seen",
    frames: Annotated[int, typer.Option(help="Frames in the animation")] = 72,
    fps: Annotated[float, typer.Option(help="Frames per second")] = 24.0,
    formats: Annotated[str, typer.Option(help="webp, gif, apng, mp4 (comma-separated)")] = "webp",
    margin: Annotated[
        float,
        typer.Option(help="Empty space on each side, fraction of the width (0.04 = tight)"),
    ] = 0.12,
    webp_quality: Annotated[
        str,
        typer.Option(help="WebP quality 1-100 (lossy, ~10x smaller at 90) or lossless"),
    ] = "90",
    out: Annotated[
        Path | None, typer.Option(help="Output folder (default: beside the map)")
    ] = None,
    balance: Annotated[
        bool,
        typer.Option(
            "--balance/--no-balance", help="Neutral colour like the map PNGs (else the stacks' own)"
        ),
    ] = True,
    use: Annotated[
        str,
        typer.Option(
            "--map",
            help="processed (newest _proc versions of the map and its rings, if any) or original",
        ),
    ] = "processed",
    rings: Annotated[
        str,
        typer.Option(help="auto (Saturn with a ring map), on, or off"),
    ] = "auto",
) -> None:
    """3D globe from a planet map (make one first with `derot map`)."""
    from derot.core.maps.globe import GlobeView, find_map, make_globe
    from derot.core.maps.globe import webp_quality as wq

    try:
        if use not in ("processed", "original"):
            raise ValueError(f"--map is processed or original, not {use!r}")
        tif = find_map(path, use == "processed")
        lat_v: str | float = "de" if lat.lower() == "de" else float(lat)
        run = make_globe(
            tif,
            GlobeView(size=size, shading=shading, axis_deg=axis, margin=margin),
            lat=lat_v,
            cm=cm,
            turn=None if turn == "none" else turn,
            frames=frames,
            fps=fps,
            formats=tuple(x.strip().lower() for x in formats.split(",") if x.strip()),
            out_dir=out,
            progress=lambda t: typer.echo(t, err=True),
            balance=balance,
            rings=rings,
            processed_rings=use == "processed",
            webp_quality=wq(webp_quality),
        )
    except (ValueError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"globe from {tif.name}")
    for p in [run.still, *run.animations]:
        typer.echo(f"  {p}")
