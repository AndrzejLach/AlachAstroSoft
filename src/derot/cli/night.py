"""`derot night` and `derot presets`: process a whole night in one command."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Annotated, Any

import typer

from derot.core.batch import presets as presets_mod
from derot.core.batch.night import discover, process_night

presets_app = typer.Typer(help="List night-processing presets.", no_args_is_help=False)


@presets_app.callback(invoke_without_command=True)
def presets_list() -> None:
    """Show available presets (built-in and your own)."""
    for name, p in presets_mod.available().items():
        typer.echo(f"{name:<16} {p.description}")
    typer.echo(f"\nYour presets: {presets_mod.presets_dir()}")


def night_cmd(
    folders: Annotated[
        list[Path], typer.Argument(help="Night folder(s) or stack folders", exists=True)
    ],
    preset: Annotated[str | None, typer.Option(help="Preset name (see `derot presets`)")] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Only show what would be done")
    ] = False,
    overwrite: Annotated[bool, typer.Option(help="Redo already measured/derotated files")] = False,
    workers: Annotated[
        int | None, typer.Option(help="Parallel processes (default: cores - 1)")
    ] = None,
) -> None:
    """Measure and derotate every stack group of a night in one go."""
    import dataclasses

    total_errors = 0
    for folder in folders:
        p = presets_mod.resolve(preset, folder if folder.is_dir() else None)
        if overwrite or workers is not None:
            p = dataclasses.replace(
                p,
                overwrite=overwrite or p.overwrite,
                workers=workers if workers is not None else p.workers,
            )
        groups, notes = discover([folder], p)
        typer.echo(f"{folder}  —  preset {p.name}: {p.description}")
        if not groups:
            typer.echo("  no stack groups found")
            for n in notes:
                typer.echo(f"  ({n})")
            continue
        for g in groups:
            where = (
                g.folder.relative_to(folder)
                if folder.is_dir() and g.folder != folder
                else g.folder.name
            )
            typer.echo(
                f"  {g.planet.value:<8} {len(g.files):3d} frames  {g.span_min:5.1f} min  "
                f"{g.size[0]}x{g.size[1]}  {where}  [{g.family}]"
            )
        for n in notes:
            typer.echo(f"  ({n})")
        if dry_run:
            continue
        t0 = time.time()

        def show(ev: dict[str, Any]) -> None:
            k = ev["kind"]
            if k == "step":
                typer.echo(
                    f"\n[{ev['index'] + 1}/{ev['total']}] {ev['group']}: {ev['step']} ({ev['n']})"
                )
            elif k == "progress":
                typer.echo(f"    {ev['text']}", err=True)
            elif k == "error":
                typer.echo(f"    ERROR {ev['text']}", err=True)
            elif k == "group-done":
                e = ev["entry"]
                typer.echo(
                    f"    done: {e['measured']} measured ({e['flagged']} to review), "
                    f"{len(e['outputs'])} derotated"
                )

        report = process_night([folder], p, emit=show, groups=groups)
        total_errors += len(report.errors)
        typer.echo(
            f"\nfinished in {time.time() - t0:.0f} s; report: "
            f"{report.night / 'derot-night' / 'report.json'}"
        )
    if total_errors:
        raise typer.Exit(2)
