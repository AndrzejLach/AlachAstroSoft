"""`derot ingest` (Phase 6a): find, centre and crop the planet in SER/AVI captures, reject
unusable frames with a reason, and time every frame in UTC (what PIPP does)."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Annotated

import typer

from derot.core.io.video import VIDEO_SUFFIXES
from derot.core.stack.ingest import INGEST_VERSION, IngestResult
from derot.core.stack.quality import parse_keep


def capture_files(paths: list[Path]) -> list[Path]:
    """SER/AVI files given directly or found in the given folders (not in our own outputs)."""
    out: list[Path] = []
    for p in paths:
        if p.is_dir():
            out += sorted(
                f
                for f in p.iterdir()
                if f.suffix.lower() in VIDEO_SUFFIXES and not f.name.startswith(".")
            )
        else:
            out.append(p)
    return out


def ingest_dir(capture: Path, out: Path | None) -> Path:
    """Where a capture's ingest results go: <capture folder>/stacks/ingest/ (or ``out``)."""
    return out if out is not None else capture.parent / "stacks" / "ingest"


def _one(args: tuple[Path, Path | None, int | None, str | None, bool, int | None]) -> str:
    from derot.core.stack.ingest import IngestOptions, ingest, write_cropped_ser

    cap, out, crop, bayer, ser, max_frames = args
    r = ingest(cap, IngestOptions(crop=crop, bayer=bayer, max_frames=max_frames))
    folder = ingest_dir(cap, out)
    r.save(folder / f"{cap.name}.ingest.json")
    extra = ""
    if ser:
        target = write_cropped_ser(r, folder / f"{cap.stem}_crop.ser", bayer)
        extra = f", SER {target.name}"
    rej = ", ".join(f"{v} {k}" for k, v in r.rejected_counts.items()) or "none"
    return (
        f"{cap.name}: {len(r.used)}/{len(r.frames)} frames used (rejected: {rej}), "
        f"crop {r.crop} px, "
        f"mid {r.mid_utc[:23] if r.mid_utc else '?'} UT [{r.times_source}], "
        f"{r.frames_per_s:.0f} frames/s{extra}"
    )


def ingest_cmd(
    paths: Annotated[list[Path], typer.Argument(help="SER/AVI captures or folders", exists=True)],
    crop: Annotated[int | None, typer.Option(help="Crop side in px (default: auto)")] = None,
    bayer: Annotated[
        str | None, typer.Option(help="Bayer pattern override (RGGB, GRBG, GBRG, BGGR)")
    ] = None,
    ser: Annotated[
        bool, typer.Option("--ser/--no-ser", help="Also write the cropped frames as SER")
    ] = False,
    out: Annotated[
        Path | None, typer.Option(help="Output folder (default: <capture folder>/stacks/ingest)")
    ] = None,
    workers: Annotated[int, typer.Option(help="Captures processed in parallel")] = 4,
    max_frames: Annotated[int | None, typer.Option(help="Only the first N frames")] = None,
) -> None:
    """Find, centre and crop the planet in every frame; reject frames (planet missing, partly
    outside the frame, brightness drop, extreme blur) with a reason; UTC per frame. Writes
    <capture>.ingest.json (and with --ser a cropped SER with timestamps)."""
    caps = capture_files(paths)
    if not caps:
        typer.echo("No SER/AVI captures found.", err=True)
        raise typer.Exit(1)
    jobs = [(c, out, crop, bayer, ser, max_frames) for c in caps]
    lines: Iterator[str]
    if workers <= 1 or len(caps) == 1:
        lines = map(_one, jobs)
    else:
        pool = ProcessPoolExecutor(max_workers=min(workers, len(caps)))
        lines = pool.map(_one, jobs)
    for line in lines:
        typer.echo(line)
    typer.echo(f"results in {ingest_dir(caps[0], out)}")


def ingested(
    cap: Path, out: Path | None, crop: int | None = None, bayer: str | None = None
) -> IngestResult:
    """The capture's ingest result: the saved one when newer than the capture, else ingest now."""
    from derot.core.stack.ingest import IngestOptions, ingest

    saved = ingest_dir(cap, out) / f"{cap.name}.ingest.json"
    if saved.exists() and saved.stat().st_mtime >= cap.stat().st_mtime and crop is None:
        old = IngestResult.load(saved)
        if old.version == INGEST_VERSION:
            return old
    r = ingest(cap, IngestOptions(crop=crop, bayer=bayer))
    r.save(saved)
    return r


def _grade_one(args: tuple[Path, Path | None, float | None, int | None, int | None]) -> str:
    from derot.core.stack.quality import GradeOptions, grade

    cap, out, keep_pct, keep_frames, noise_robust = args
    ing = ingested(cap, out)
    g = grade(ing, GradeOptions(noise_robust, keep_pct, keep_frames))
    g.save(ingest_dir(cap, out) / f"{cap.name}.grade.json")
    c = g.curve
    curve = " ".join(f"{c[int(i * (len(c) - 1) / 4)]:.0f}" for i in range(5)) if c else "-"
    return (
        f"{cap.name}: graded {len(g.indices)} frames (lapl{g.noise_robust}), quality curve "
        f"best..worst {curve}; keep {len(g.keep)} ({g.keep_pct:.0f} %): {g.reason}; "
        f"mid {g.mid_utc[:23] if g.mid_utc else '?'} UT; {g.frames_per_s:.0f} frames/s"
    )


def grade_cmd(
    paths: Annotated[list[Path], typer.Argument(help="SER/AVI captures or folders", exists=True)],
    keep: Annotated[
        str | None,
        typer.Option(
            help="Frames to keep: any '%' ('25%', '12.5%') or a frame count ('800'); "
            "default: the rules"
        ),
    ] = None,
    noise_robust: Annotated[
        int | None, typer.Option(help="Quality metric smoothing k (lapl<k>, default 6)")
    ] = None,
    out: Annotated[
        Path | None, typer.Option(help="Output folder (default: <capture folder>/stacks/ingest)")
    ] = None,
    workers: Annotated[int, typer.Option(help="Captures processed in parallel")] = 4,
) -> None:
    """Grade every frame (Phase 6b, the AS!3 analysis) and choose the frames to stack: best N %
    or N frames, or the stack rules in recommend_rules.yaml. Writes <capture>.grade.json."""
    caps = capture_files(paths)
    if not caps:
        typer.echo("No SER/AVI captures found.", err=True)
        raise typer.Exit(1)
    try:
        pct, frames = parse_keep(keep)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    jobs = [(c, out, pct, frames, noise_robust) for c in caps]
    lines: Iterator[str]
    if workers <= 1 or len(caps) == 1:
        lines = map(_grade_one, jobs)
    else:
        lines = ProcessPoolExecutor(max_workers=min(workers, len(caps))).map(_grade_one, jobs)
    for line in lines:
        typer.echo(line)


def stack_cmd(
    paths: Annotated[list[Path], typer.Argument(help="SER/AVI captures or folders", exists=True)],
    keep: Annotated[
        str | None,
        typer.Option(
            help="Frames to stack: any '%' ('25%', '12.5%') or a frame count ('800' -> AS_F800); "
            "default: the rules"
        ),
    ] = None,
    ap_size: Annotated[
        int | None, typer.Option(help="Alignment point size, px (default auto)")
    ] = None,
    drizzle: Annotated[float, typer.Option(help="1 (off), 1.5 or 2")] = 1.0,
    conv: Annotated[
        bool, typer.Option("--conv/--no-conv", help="Also write the _conv twin")
    ] = True,
    conv_blend: Annotated[
        float,
        typer.Option(
            min=0, max=100, help="Raw stack blended into the _conv twin, % (AS!3's Blend RAW in)"
        ),
    ] = 0.0,
    crop: Annotated[int | None, typer.Option(help="Crop side in px (default auto)")] = None,
    out: Annotated[
        Path | None, typer.Option(help="Stacks folder (default: <capture folder>/stacks)")
    ] = None,
    workers: Annotated[int, typer.Option(help="Captures processed in parallel")] = 4,
    recursive: Annotated[bool, typer.Option("--recursive", "-r", help="Scan sub-folders")] = False,
) -> None:
    """Captures to stacks (Phase 6, replaces PIPP + AutoStakkert!3): ingest, grade, align
    (global + alignment points) and stack every capture. Writes AS!3-style raw + _conv TIFFs
    in <stacks>/AS_P<pct>/ (or AS_F<n>/ for a frame count) named after the mid-time, so
    measure/derotate run on them as before."""
    from derot.core.stack.ingest import IngestOptions
    from derot.core.stack.pipeline import StackJob, find_captures, run_many
    from derot.core.stack.quality import GradeOptions
    from derot.core.stack.stack import StackOptions

    caps = find_captures(paths, recursive)
    if not caps:
        typer.echo("No SER/AVI captures found.", err=True)
        raise typer.Exit(1)
    try:
        pct, frames = parse_keep(keep)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    jobs = [
        StackJob(
            c,
            out,
            IngestOptions(crop=crop),
            GradeOptions(keep_pct=pct, keep_frames=frames),
            StackOptions(ap_size=ap_size, drizzle=drizzle, conv=conv, conv_blend=conv_blend / 100),
        )
        for c in caps
    ]
    failed = 0
    for r in run_many(jobs, workers, progress=lambda t: typer.echo(t, err=True)):
        name = Path(r.capture).name
        if not r.ok or r.stack is None:
            failed += 1
            typer.echo(f"{name}: FAILED {r.error}", err=True)
            continue
        s = r.stack
        typer.echo(
            f"{name}: {r.kept} of {r.used} frames ({r.keep_reason}), {s['ap_grid']['count']} APs, "
            f"{s['seconds']:.1f} s -> {Path(s['raw']).name}"
        )
    if failed:
        raise typer.Exit(2)
