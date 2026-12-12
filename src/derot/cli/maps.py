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
    uvir: Annotated[
        bool,
        typer.Option(
            "--uvir",
            help="Venus UV + IR night: UV map, IR map and the colour map mixed from them",
        ),
    ] = False,
) -> None:
    """Planet map (WinJUPOS-style map projection) from a night's measured stacks."""
    if uvir:
        _uvir_maps(
            paths, system, proj, res, lat_limit, source, lon_right, grid, all_frames, annotate
        )
        return
    from derot.core.derotate.session import find_measured
    from derot.core.maps.build import MapOptions
    from derot.core.maps.session import parse_projections, run_map, system_for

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


def _uvir_maps(
    paths: list[Path],
    system: str | None,
    proj: str,
    res: float,
    lat_limit: float,
    source: str,
    lon_right: bool,
    grid: bool,
    all_frames: bool,
    annotate: bool,
) -> None:
    from derot.core.ephem.bodies import Planet
    from derot.core.maps.build import MapOptions
    from derot.core.maps.session import parse_projections, system_for
    from derot.core.venus.uvir_maps import run_uvir_maps

    if len(paths) != 1 or not paths[0].is_dir():
        raise typer.BadParameter("--uvir takes one night folder (or its UV folder)")
    try:
        opts = MapOptions(
            system=system_for(Planet.VENUS, system),
            res_deg=res,
            lat_limit=lat_limit,
            lon_increasing="right" if lon_right else "left",
        )
        res_ = run_uvir_maps(
            paths[0],
            opts,
            projections=parse_projections(proj),
            source=source,
            grid=grid,
            all_frames=all_frames,
            annotate=annotate,
            progress=lambda t: typer.echo(t, err=True),
        )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    for note in res_.notes:
        typer.echo(note, err=True)
    for name, run in (("UV", res_.uv), ("IR", res_.ir), ("colour", res_.colour)):
        for w in run.warnings if name != "colour" else []:
            typer.echo(f"{name}: {w}", err=True)
        typer.echo(
            f"{name}: {len(run.frames)} stacks, {run.map.log['longitude_covered_pct']} % of "
            f"longitudes seen -> {run.out_dir}"
        )
    u = res_.colour.map.log["uvir"]
    typer.echo(
        f"colour: both filters seen on {u['both_seen_pct']} % of the map, "
        f"UV only on {u['uv_only_pct']} %"
    )
    for p in res_.colour.paths:
        typer.echo(f"  {p}")


def map_combine_cmd(
    paths: Annotated[
        list[Path], typer.Argument(help="Folders to search for nights (e.g. a year)", exists=True)
    ],
    planet: Annotated[
        str | None, typer.Option(help="Planet (needed when the folders hold several)")
    ] = None,
    system: Annotated[
        str | None, typer.Option(help="Longitude system (default as derot map)")
    ] = None,
    coverage: Annotated[
        float, typer.Option(help="Suggest the shortest run of nights reaching this % of longitudes")
    ] = 99.0,
    max_days: Annotated[
        int | None, typer.Option(help="Only runs of nights within this many days")
    ] = None,
    nights: Annotated[
        str | None,
        typer.Option(help="Choose the nights yourself: dates (2026-03-04 or 03-04) or folders"),
    ] = None,
    out: Annotated[
        Path | None, typer.Option(help="Combined folder (default: <first folder>/combined/...)")
    ] = None,
    measure: Annotated[
        bool, typer.Option("--measure", help="Measure nights that are not measured yet")
    ] = False,
    proj: Annotated[str, typer.Option(help="Projections: cyl, north, south")] = "cyl,north,south",
    res: Annotated[float, typer.Option(help="Map pixel size in degrees")] = 0.25,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="List the nights and the suggestion only")
    ] = False,
) -> None:
    """One map from several nights: finds the nights, suggests the shortest run with full
    longitude coverage, builds a combined session folder (links, never copies of your stacks)
    and maps it, with a sessions table."""
    from derot.core.ephem.bodies import Planet
    from derot.core.maps.combine import run_combine
    from derot.core.maps.session import parse_projections

    try:
        pl = Planet(planet.lower()) if planet else None
    except ValueError:
        typer.echo(f"unknown planet {planet}", err=True)
        raise typer.Exit(1) from None
    names = [s.strip() for s in nights.split(",") if s.strip()] if nights else None
    try:
        run = run_combine(
            paths,
            pl,
            system,
            coverage,
            max_days,
            names,
            out,
            measure,
            dry_run,
            projections=parse_projections(proj),
            res_deg=res,
            progress=lambda t: typer.echo(t, err=True),
        )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    chosen = {id(n) for n in run.window.nights}
    typer.echo(f"{run.scan.planet.value}, system {run.scan.system.name}:")
    for n in run.scan.nights:
        mark = "*" if id(n) in chosen else " "
        t0, t1 = str(n.first.utc.isot)[11:16], str(n.last.utc.isot)[11:16]
        typer.echo(
            f" {mark} {n.date}  {len(n.chosen):4d} stacks  {t0}-{t1} UT  "
            f"{n.coverage_pct:5.1f} %  {n.folder}"
        )
    for note in run.scan.notes:
        typer.echo(f"   note: {note}", err=True)
    w = run.window
    state = "reached" if w.reached else f"below {coverage:g} %"
    typer.echo(
        f"chosen: {len(w.nights)} nights over {w.span_days} days, {w.stacks} stacks, "
        f"{w.coverage_pct:g} % of longitudes ({state})"
    )
    for wmsg in run.warnings:
        typer.echo(wmsg, err=True)
    if run.folder:
        typer.echo(f"folder: {run.folder}")
        for p in run.map_paths:
            typer.echo(f"  {p}")


def map_sessions_cmd(
    paths: Annotated[
        list[Path], typer.Argument(help="Map logs (.map.json) or maps folders", exists=True)
    ],
    link: Annotated[
        str | None,
        typer.Option(
            help="Photo link pattern ({date}, {planet}, {Planet}, {year}, {month}, {day}); "
            "default: Settings / config.toml [gallery] link"
        ),
    ] = None,
    show: Annotated[
        str, typer.Option(help="Print the table as text, md, html or nothing (none)")
    ] = "text",
) -> None:
    """Sessions table of a map (nights, stacks, UT, longitudes, photo links):
    <map>_sessions.md/.txt/.csv/.html beside the map."""
    import json

    from derot.core.config import photo_link
    from derot.core.maps.sessions_table import (
        table_from_log,
        to_html,
        to_markdown,
        to_text,
        write_sessions,
    )

    logs: list[Path] = []
    for p in paths:
        if p.is_dir():
            logs += sorted(
                f for f in p.glob("*.map.json") if "_proc" not in f.name and "_rings" not in f.name
            )
        else:
            logs.append(p)
    if not logs:
        typer.echo("no .map.json found", err=True)
        raise typer.Exit(1)
    pattern = photo_link() if link is None else link
    for js in logs:
        written = write_sessions(js, pattern)
        t = table_from_log(json.loads(js.read_text()), pattern)
        printer = {"text": to_text, "md": to_markdown, "html": to_html}.get(show)
        if printer:
            typer.echo(printer(t))
        for w in written:
            typer.echo(f"  {w}", err=True)
