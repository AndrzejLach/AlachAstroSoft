"""`derot simulate`: each measured image beside a simulated image of the planet at the same
moment, orientation and scale (docs/design/simulation.md)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from derot.core.simulate.sheet import images_to_simulate

__all__ = ["images_to_simulate", "simulate_cmd"]


def simulate_cmd(
    paths: Annotated[list[Path], typer.Argument(help="Images and/or folders", exists=True)],
    use_map: Annotated[
        str, typer.Option("--map", help="auto (the night's map), none, or a map .tif")
    ] = "auto",
    processed: Annotated[
        bool,
        typer.Option(
            "--processed/--original",
            help="The map's newest processed version (default: the original, stacks' colour)",
        ),
    ] = False,
    system: Annotated[
        str | None, typer.Option(help="Longitude system (default: the map's, else II/III/...)")
    ] = None,
    lon_offset: Annotated[
        float, typer.Option(help="Shift the map's longitudes (degrees, a map from another date)")
    ] = 0.0,
    drift: Annotated[
        float | None,
        typer.Option(help="Or: drift since the map's mid time, degrees per day (Jupiter II)"),
    ] = None,
    shading: Annotated[str, typer.Option(help="phase, limb or flat")] = "phase",
    ld_k: Annotated[
        str, typer.Option(help="Limb darkening: fit (from the image), map, or a number")
    ] = "fit",
    rings: Annotated[str, typer.Option(help="auto, map, nominal or off (Saturn)")] = "auto",
    moons: Annotated[bool, typer.Option("--moons/--no-moons")] = True,
    shadows: Annotated[bool, typer.Option("--shadows/--no-shadows", help="Moon shadows")] = True,
    match: Annotated[
        bool, typer.Option("--match/--no-match", help="Scale to the image's levels")
    ] = True,
    blur: Annotated[
        str, typer.Option(help="match (the image's limb blur), 0, or a sigma in px")
    ] = "match",
    grid: Annotated[float, typer.Option(help="Graticule spacing of the outlines, degrees")] = 15.0,
    colour: Annotated[
        str, typer.Option(help="Planet colour: auto, map, or image (the map's brightness only)")
    ] = "auto",
    outlines_on: Annotated[
        str,
        typer.Option(help="Outlines on side/swipe/blink pictures: none, image, simulation, both"),
    ] = "none",
    layers: Annotated[
        str,
        typer.Option(help="Outlines drawn: limb, terminator, grid, cm, lon0, rings, moons"),
    ] = "limb,terminator,grid,lon0,rings,moons",
    compare: Annotated[
        str, typer.Option(help="Pictures: side, overlay, swipe, blink (comma-separated)")
    ] = "side,overlay,swipe,blink",
    source: Annotated[str, typer.Option(help="Of a raw + _conv pair: conv, raw or both")] = "conv",
    out: Annotated[
        Path | None,
        typer.Option(help="Output folder (default: <image folder>/simulated; for testdata/)"),
    ] = None,
) -> None:
    """Simulate measured images: `<image>_sim.tif/.png`, comparison pictures and `.sim.json`."""
    from derot.core.io.images import read_image
    from derot.core.simulate import SimOptions, simulate_image
    from derot.core.simulate.sheet import write_simulation

    if source not in ("conv", "raw", "both"):
        typer.echo(f"--source is conv, raw or both, not {source!r}", err=True)
        raise typer.Exit(1)
    try:
        k: float | str = float(ld_k)
    except ValueError:
        k = ld_k
    try:
        b: float | str = float(blur)
    except ValueError:
        b = blur
    opts = SimOptions(
        texture=str(use_map), processed_map=processed, lon_offset_deg=lon_offset,
        drift_deg_per_day=drift, system=system, shading=shading, ld_k=k, rings=rings,
        moons=moons, moon_shadows=shadows, match_levels=match, blur=b, grid_deg=grid,
        colour=colour,
    )  # fmt: skip
    lay = tuple(x.strip().lower() for x in layers.split(",") if x.strip())
    kinds = tuple(x.strip().lower() for x in compare.split(",") if x.strip())
    images = images_to_simulate(paths, source)
    if not images:
        typer.echo("no images found", err=True)
        raise typer.Exit(1)
    done, skipped = 0, []
    for img in images:
        try:
            data = read_image(img).data
            res = simulate_image(img, opts, data)
            files = write_simulation(
                res, img, data, out, kinds, opts, outlines_on=outlines_on, layers=lay
            )
        except ValueError as exc:
            skipped.append(f"{img.name}: {exc}")
            continue
        done += 1
        m = res.facts.get("match")
        score = f"match {m:.3f}" if m is not None else "no match score"
        tex = Path(res.facts["texture"]).name if res.facts.get("texture") else "no map"
        typer.echo(f"{img.name}: {score}, {tex} -> {files[0].parent}")
    for s in skipped:
        typer.echo(f"skipped {s}", err=True)
    typer.echo(f"{done} simulated, {len(skipped)} skipped")
    if not done:
        raise typer.Exit(1)
