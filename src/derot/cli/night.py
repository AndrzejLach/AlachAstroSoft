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


def _stacks(g: Any) -> str:
    badges = [pr.badge for pr in g.stack_pairs()]
    counts = {b: badges.count(b) for b in ("raw + conv", "raw only", "conv only") if b in badges}
    return "  " + ", ".join(f"{n} {b}" for b, n in counts.items())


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
    outputs: Annotated[
        str | None,
        typer.Option(help="raw, preview or raw,preview (default: the preset's, normally both)"),
    ] = None,
) -> None:
    """Measure and derotate every stack group of a night in one go."""
    import dataclasses

    total_errors = 0
    for folder in folders:
        p = presets_mod.resolve(preset, folder if folder.is_dir() else None)
        if outputs:
            from derot.core.derotate.session import parse_outputs

            try:
                p = dataclasses.replace(p, outputs=parse_outputs(outputs))
            except ValueError as exc:
                typer.echo(str(exc), err=True)
                raise typer.Exit(1) from exc
        if overwrite or workers is not None:
            p = dataclasses.replace(
                p,
                overwrite=overwrite or p.overwrite,
                workers=workers if workers is not None else p.workers,
            )
        groups, notes = discover([folder], p)
        typer.echo(f"{folder}  —  preset {p.name}: {p.description}")
        captures: list[Path] = []
        if p.stack:  # Phase 6: captures are stacked first, groups are found afterwards
            from derot.core.stack.pipeline import find_captures

            captures = find_captures([folder], recursive=True)
            for c in captures:
                typer.echo(f"  capture  {c.relative_to(folder) if folder.is_dir() else c.name}")
            if not captures and not groups:
                typer.echo("  no SER/AVI captures and no stack groups found")
                continue
        if not groups and not captures:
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
                f"{g.size[0]}x{g.size[1]}  {where}  [{g.family}]" + _stacks(g)
            )
        for n in notes:
            typer.echo(f"  ({n})")
        if dry_run:
            continue
        t0 = time.time()

        shown_notes = set(notes)

        def show(ev: dict[str, Any], shown_notes: set[str] = shown_notes) -> None:
            k = ev["kind"]
            if k == "step":
                typer.echo(
                    f"\n[{ev['index'] + 1}/{ev['total']}] {ev['group']}: {ev['step']} ({ev['n']})"
                )
            elif k == "progress":
                typer.echo(f"    {ev['text']}", err=True)
            elif k == "error":
                typer.echo(f"    ERROR {ev['text']}", err=True)
            elif k == "needs-filters":
                typer.echo(f"\n{ev['text']}")
                for r in ev["rows"]:
                    sc = "-" if r["score"] is None else f"{r['score']:.3f}"
                    typer.echo(
                        f"    {r['tag']:8s} {sc:>6s}  {r['filter'] or r['suggestion'] or '?'}"
                    )
            elif k == "note" and ev.get("text") and ev["text"] not in shown_notes:
                typer.echo(f"    note: {ev['text']}", err=True)
            elif k == "group-done":
                e = ev["entry"]
                typer.echo(
                    f"    done: {e['measured']} measured ({e['flagged']} to review), "
                    f"{len(e['outputs'])} derotated"
                )

        report = process_night([folder], p, emit=show, groups=None if p.stack else groups)
        total_errors += len(report.errors)
        typer.echo(
            f"\nfinished in {time.time() - t0:.0f} s; report: "
            f"{report.night / 'derot-night' / 'report.json'}"
        )
    if total_errors:
        raise typer.Exit(2)
