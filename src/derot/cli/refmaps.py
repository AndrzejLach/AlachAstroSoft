"""`derot refmaps`: public reference maps for the simulation, downloaded only on request."""

from __future__ import annotations

from pathlib import Path

import typer

from derot.core.ephem.bodies import Planet
from derot.core.simulate import refmaps

refmaps_app = typer.Typer(help="Public reference maps for the simulation (downloaded on request).")


@refmaps_app.command("list")
def list_cmd() -> None:
    """The catalogue and the maps on disk."""
    have = {it.log.get("refmap_id"): it for it in refmaps.installed()}
    for e in refmaps.catalogue():
        it = have.pop(e.id, None)
        if it is not None:
            state = "on disk" if it.ok else "on disk, CHECKSUM CHANGED (remove and fetch again)"
        else:
            bad = e.problems()
            size = f"{e.size / 1e6:.0f} MB" if e.size else "size unknown"
            state = f"can be fetched ({size})" if not bad else f"not available: {bad[0]}"
        typer.echo(f"{e.id:28} {e.planet.value:8} {state}\n    {e.title}; {e.licence}")
    for rid, it in have.items():
        typer.echo(f"{rid:28} {it.log.get('planet', ''):8} added by the user ({it.tif})")
    typer.echo(f"Folder: {refmaps.store_dir()}")


@refmaps_app.command("fetch")
def fetch_cmd(which: str = typer.Argument(..., help="A map id, a planet, or all")) -> None:
    """Download, check and convert catalogue maps."""
    chosen = [
        e
        for e in refmaps.catalogue()
        if which in ("all", e.id, e.planet.value) and not e.problems()
    ]
    if not chosen:
        raise typer.BadParameter(f"nothing downloadable matches {which!r} (see derot refmaps list)")
    for e in chosen:
        tif = refmaps.fetch(e, progress=lambda msg, _f: typer.echo(f"\r{msg}", nl=False))
        typer.echo(f"\n{e.id}: {tif}")


@refmaps_app.command("add")
def add_cmd(
    picture: Path,
    planet: str = typer.Option(..., help="Planet of the map"),
    system: str = typer.Option(..., help="Longitude system of the map's numbers (e.g. III, II)"),
    epoch: str = typer.Option(None, help="UTC of the observations (ISO)"),
    lon_left: float = typer.Option(360.0, help="Longitude at the left edge"),
    lon_increasing: str = typer.Option("left", help="left | right: how longitude grows across"),
    lon_positive: str = typer.Option("west", help="west | east: sign of the longitude numbers"),
    lat: str = typer.Option("planetographic", help="planetographic | planetocentric"),
    lat_range: str = typer.Option("90,-90", help="Latitude at the top and bottom edges"),
) -> None:
    """Add your own equirectangular map (converted and stored like the catalogue's)."""
    top, bottom = (float(v) for v in lat_range.split(","))
    conv = refmaps.SourceConvention(
        system, lon_positive, lon_increasing, lon_left, lat, top, bottom
    )
    tif = refmaps.add_map(picture, Planet.parse(planet), conv, epoch)
    typer.echo(str(tif))


@refmaps_app.command("remove")
def remove_cmd(which: str = typer.Argument(..., help="A map id, a planet, or all")) -> None:
    """Delete converted maps from disk."""
    gone = refmaps.remove(which)
    typer.echo(f"Removed {len(gone)} files" if gone else f"Nothing matches {which!r}")
