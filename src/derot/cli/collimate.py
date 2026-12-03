"""`derot collimate`: read defocused stars from files or a watched folder (Phase 7a)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Annotated

import typer

from derot.core.collimate.measure import Reading, direction_words, measure
from derot.core.collimate.session import combine
from derot.core.collimate.sources import FRAME_SUFFIXES, FolderWatcher, read_frames

collimate_app = typer.Typer(
    help="Collimation helper: measure defocused stars.", no_args_is_help=True
)


def _files(paths: list[Path]) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if f.suffix.lower() in FRAME_SUFFIXES)
        else:
            out.append(p)
    return out


def _line(name: str, r: Reading) -> str:
    if not r.ok:
        return f"{name[:44]:<44} {r.error}"
    w = f"  ! {' '.join(r.warnings)}" if r.warnings else ""
    return (
        f"{name[:44]:<44} offset {r.magnitude:6.1%} {direction_words(r.off_x, r.off_y):<10} "
        f"R {r.radius:6.1f} px  obstruction {r.obstruction:4.0%}{w}"
    )


def _read(path: Path, max_frames: int) -> list[Reading]:
    out = []
    for data, bayer, t in read_frames(path, max_frames):
        r = measure(data, bayer)
        r.time, r.source = t, str(path)
        out.append(r)
    return out


@collimate_app.command("analyse")
def analyse_cmd(
    paths: Annotated[list[Path], typer.Argument(help="Frames, captures or folders", exists=True)],
    frames: Annotated[int, typer.Option(help="Frames read from each SER/AVI capture")] = 30,
    as_json: Annotated[bool, typer.Option("--json", help="JSON output")] = False,
) -> None:
    """Measure each frame and the average offset (shadow vs disc, fraction of the radius)."""
    readings: list[Reading] = []
    for f in _files(paths):
        try:
            rs = _read(f, frames)
        except Exception as e:  # bulk: report and go on
            typer.echo(f"{f.name}: {e}", err=True)
            continue
        readings += rs
        if not as_json:
            for k, r in enumerate(rs):
                typer.echo(_line(f.name + (f"#{k}" if len(rs) > 1 else ""), r))
    avg = combine(readings)
    if as_json:
        typer.echo(json.dumps({
            "readings": [r.to_json() for r in readings],
            "average": avg.to_json() if avg else None,
        }, indent=1))  # fmt: skip
        return
    if avg is None:
        typer.echo("No usable frames.")
        raise typer.Exit(1)
    typer.echo(
        f"\nAverage of {avg.n} frames ({avg.rejected} rejected): offset {avg.magnitude:.1%} "
        f"± {avg.se:.1%} {direction_words(*avg.offset)}, R {avg.radius:.1f} px"
    )


@collimate_app.command("watch")
def watch_cmd(
    folder: Annotated[
        Path, typer.Argument(help="Folder the capture software saves to", exists=True)
    ],
    interval: Annotated[float, typer.Option(help="Seconds between folder scans")] = 0.5,
) -> None:
    """Print a reading for every new snapshot saved under the folder (Ctrl-C to stop)."""
    w = FolderWatcher(folder)
    typer.echo(f"Watching {folder} …")
    try:
        while True:
            for f in w.poll():
                try:
                    for r in _read(f, 30):
                        typer.echo(_line(f.name, r))
                except Exception as e:
                    typer.echo(f"{f.name}: {e}", err=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
