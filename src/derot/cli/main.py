"""`derot` command-line interface."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from derot.core.io.images import IMAGE_SUFFIXES, read_image
from derot.core.io.timestamps import capture_time

app = typer.Typer(help="Planetary ephemerides, measurement and derotation.", no_args_is_help=True)

MEDIA_SUFFIXES = IMAGE_SUFFIXES | {".ser", ".avi"}


def _register() -> None:
    from derot.cli.align import align_rgb_cmd
    from derot.cli.analyze import analyze_cmd, rate_cmd, recommend_cmd
    from derot.cli.collimate import collimate_app
    from derot.cli.derotate import derotate_cmd
    from derot.cli.ephem import ephem, events_cmd, kernels_app
    from derot.cli.equipment import equipment_app
    from derot.cli.filters import compose_cmd, deghost_cmd, filters_cmd
    from derot.cli.globe import globe_cmd
    from derot.cli.maps import map_cmd, map_combine_cmd, map_sessions_cmd
    from derot.cli.measure import import_winjupos_cmd, measure
    from derot.cli.night import night_cmd, presets_app
    from derot.cli.process import animate_cmd, process_cmd
    from derot.cli.refmaps import refmaps_app
    from derot.cli.serve import serve_cmd
    from derot.cli.simulate import simulate_cmd
    from derot.cli.stack import grade_cmd, ingest_cmd, stack_cmd
    from derot.cli.web import web_app

    app.command()(ephem)
    app.command("events")(events_cmd)
    app.command()(measure)
    app.command("import-winjupos")(import_winjupos_cmd)
    app.command("derotate")(derotate_cmd)
    app.command("map")(map_cmd)
    app.command("map-combine")(map_combine_cmd)
    app.command("map-sessions")(map_sessions_cmd)
    app.command("globe")(globe_cmd)
    app.command("simulate")(simulate_cmd)
    app.command("night")(night_cmd)
    app.command("process")(process_cmd)
    app.command("animate")(animate_cmd)
    app.command("analyze")(analyze_cmd)
    app.command("recommend")(recommend_cmd)
    app.command("rate")(rate_cmd)
    app.command("serve")(serve_cmd)
    app.command("align-rgb")(align_rgb_cmd)
    app.command("ingest")(ingest_cmd)
    app.command("grade")(grade_cmd)
    app.command("stack")(stack_cmd)
    app.command("filters")(filters_cmd)
    app.command("deghost")(deghost_cmd)
    app.command("compose")(compose_cmd)
    app.add_typer(presets_app, name="presets")
    app.add_typer(collimate_app, name="collimate")
    app.add_typer(equipment_app, name="equipment")
    app.add_typer(kernels_app, name="kernels")
    app.add_typer(refmaps_app, name="refmaps")
    app.add_typer(web_app, name="web")


@app.callback()
def _main() -> None:
    """Planetary ephemerides, measurement and derotation."""


def _media_files(paths: list[Path], recursive: bool) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        if p.is_dir():
            it = p.rglob("*") if recursive else p.iterdir()
            out.extend(sorted(f for f in it if f.suffix.lower() in MEDIA_SUFFIXES and f.is_file()))
        else:
            out.append(p)
    return out


@app.command()
def info(
    paths: Annotated[list[Path], typer.Argument(help="Files or folders", exists=True)],
    recursive: Annotated[bool, typer.Option("--recursive", "-r", help="Scan sub-folders")] = False,
) -> None:
    """Show type, size, bit depth, frame count and UTC time for each image or video."""
    files = _media_files(paths, recursive)
    if not files:
        typer.echo("No supported files found.")
        raise typer.Exit(1)
    typer.echo(
        f"{'file':<58} {'size':>9} {'bits':>4} {'layout':<10} {'frames':>7}  {'UTC':<23} source"
    )
    errors = 0
    for f in files:
        try:
            vt = None
            if f.suffix.lower() in (".ser", ".avi"):
                from derot.core.io.video import frame_times, open_video

                src = open_video(f)
                try:
                    meta = src.meta
                    vt = frame_times(src)
                finally:
                    src.close()
            else:
                meta = read_image(f).meta
            ts = capture_time(f)
        except Exception as exc:  # report and keep going: this is a bulk command
            typer.echo(f"{f.name:<58} ERROR: {exc}", err=True)
            errors += 1
            continue
        flag = " (uncertain)" if ts.uncertain else ""
        detail = f" [{ts.detail}]" if ts.detail else ""
        if vt is not None and vt.times is not None:  # a video: its first frame's time
            ts = type(ts)(vt.times[0], ts.source, ts.instant, vt.uncertain, ts.detail)
            detail, flag = f" [{vt.source}: {vt.note}]", " (uncertain)" if vt.uncertain else ""
        typer.echo(
            f"{f.name[:58]:<58} {meta.width:>4}x{meta.height:<4} {meta.bit_depth:>4} "
            f"{meta.layout.value:<10} {meta.frame_count:>7}  {ts.iso[:23]:<23} "
            f"{ts.source.value}{detail}{flag}"
        )
    if errors:
        raise typer.Exit(2)


_register()

if __name__ == "__main__":
    app()
