"""`derot filters` (which filter each stack was taken through) and `derot deghost` (remove the
IR ghost from UV stacks); see docs/design/venus-uvir.md."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer


def filters_cmd(
    folder: Annotated[Path, typer.Argument(help="Folder of stacks (raw + _conv twins)")],
    set_: Annotated[
        list[str] | None,
        typer.Option("--set", help="Override one stack: 1749_0=IR (repeatable)"),
    ] = None,
    write: Annotated[
        bool,
        typer.Option(
            "--write",
            help="Store the table in derot.toml \\[filters], link the stacks into filters/<TAG>/",
        ),
    ] = False,
) -> None:
    """Show (and with --write store) the filter of every stack: given in derot.toml, the file
    or folder name, else suggested from the IR ghost."""
    from derot.core.venus.filters import FILTERS, classify, resolved, save_config, split_folder

    if not folder.is_dir():
        raise typer.BadParameter(f"{folder} is not a folder")
    rows = classify(folder)
    if not rows:
        typer.echo(f"{folder}: no stacks with a capture time in their names")
        raise typer.Exit(1)
    assign = resolved(rows)
    for item in set_ or []:
        tag, _, flt = item.partition("=")
        flt = flt.strip().upper()
        if tag.strip() not in assign or flt not in (*FILTERS, "-"):
            raise typer.BadParameter(f"--set {item}: expected <frame tag>=<{'|'.join(FILTERS)}|->")
        assign[tag.strip()] = None if flt == "-" else flt
    typer.echo(f"{'stack':8s} {'UT':8s} {'ghost':>6s}  {'filter':6s} from")
    for r in rows:
        flt = assign[r.tag] or "?"
        if r.filter:
            src = r.source
        elif r.suggestion:
            src = "suggested"
        else:
            src = "unsure"
        if flt != (r.filter or r.suggestion or "?"):
            src = "--set"
        ut = r.time.to_datetime().strftime("%H:%M:%S")
        score = f"{r.score:.3f}" if r.score is not None else "-"
        typer.echo(f"{r.tag:8s} {ut:8s} {score:>6s}  {flt:6s} {src}")
    counts = {f: sum(1 for v in assign.values() if v == f) for f in FILTERS}
    unsure = sum(1 for v in assign.values() if v is None)
    summary = ", ".join(f"{n} {f}" for f, n in counts.items() if n)
    typer.echo(f"{summary or 'nothing tagged'}" + (f", {unsure} unsure" if unsure else ""))
    if not write:
        typer.echo("Check the table; --set fixes a stack, --write stores it.")
        return
    if unsure:
        typer.echo(f"{unsure} stacks have no filter: they are left out of filters/ (use --set)")
    cfg = save_config(folder, assign)
    dirs = split_folder(folder, rows, assign)
    typer.echo(f"wrote {cfg}")
    for flt, d in dirs.items():
        typer.echo(f"  {flt}: {d}")


def deghost_cmd(
    folder: Annotated[
        Path,
        typer.Argument(help="UV folder (uv/, filters/UV/) or a folder with derot.toml \\[filters]"),
    ],
    ir: Annotated[
        Path | None, typer.Option("--ir", help="Folder of IR stacks (default: the IR sibling)")
    ] = None,
    template: Annotated[
        str, typer.Option("--template", help="auto (IR stack if any) | ir | self")
    ] = "auto",
    out: Annotated[
        Path | None, typer.Option("--out", help="Output folder (default <uv folder>/deghost)")
    ] = None,
) -> None:
    """Remove the IR ghost from UV stacks into <uv folder>/deghost/ (+ deghost.json)."""
    from derot.core.venus.ghost import deghost_folder

    try:
        res = deghost_folder(
            folder, ir, template, out, progress=lambda s: typer.echo(f"  {s}", err=True)
        )
    except ValueError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    for note in res.notes:
        typer.echo(note)
    for name, fit in res.fits.items():
        state = "cleaned" if fit.ok else (fit.note or "left as it was")
        typer.echo(
            f"{name}: ghost {fit.amp:.2f} of the planet at ({fit.dx:+.1f}, {fit.dy:+.1f}) px, "
            f"light beside the disc {fit.before:.3f} -> {fit.after:.3f} ({state})"
        )
    typer.echo(f"{res.cleaned}/{len(res.fits)} stacks cleaned -> {res.folder}")


def compose_cmd(
    folder: Annotated[
        Path,
        typer.Argument(
            help="Night folder with filters/UV + filters/IR, or a UV folder (IR sibling)"
        ),
    ],
    ref: Annotated[
        str, typer.Option("--ref", help="Moment: mid, HH:MM[:SS], ISO time or an image name")
    ] = "mid",
    window: Annotated[
        str | None, typer.Option(help="Use only stacks within e.g. 30m around the moment")
    ] = None,
    every: Annotated[
        str | None, typer.Option(help="Make a series: one image every e.g. 2m (needs --window)")
    ] = None,
    g_ir: Annotated[float, typer.Option("--g-ir", help="IR share of green (0..1)")] = 0.5,
    lum: Annotated[
        str, typer.Option("--lum", help="uv: brightness from UV | none: the mix as it is")
    ] = "uv",
    source: Annotated[
        str,
        typer.Option("--source", help="proc: newest processed version if any | derot"),
    ] = "proc",
    rederotate: Annotated[
        bool, typer.Option("--rederotate", help="Derotate UV and IR again even if done")
    ] = False,
    colour_glow: Annotated[
        bool,
        typer.Option(
            "--colour-glow", help="Keep the glow beyond the limb in colour (default grey)"
        ),
    ] = False,
) -> None:
    """Venus colour from UV + IR: derotate both to shared moments and frame, then mix
    R = IR, G = IR/2 + UV/2, B = UV, brightness = UV -> <night>/compose/."""
    from derot.core.ephem.table import parse_step
    from derot.core.venus.compose import ComposeOptions, run_compose

    opts = ComposeOptions(
        g_ir=g_ir,
        lum=lum,
        source=source,
        ref=ref,
        window_min=parse_step(window).sec / 60.0 if window else None,
        every_min=parse_step(every).sec / 60.0 if every else None,
        rederotate=rederotate,
        halo_grey=not colour_glow,
    )
    try:
        res = run_compose(folder, opts, progress=lambda s: typer.echo(f"  {s}", err=True))
    except ValueError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    for note in res.notes:
        typer.echo(note)
    for p in res.outputs:
        typer.echo(f"wrote {p}")
    typer.echo(f"{len(res.outputs)} files -> {res.folder}")
