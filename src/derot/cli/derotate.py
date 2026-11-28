"""`derot derotate`: combine measured images into derotated images (single or a series)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from derot.core.derotate.engine import DerotateOptions
from derot.core.derotate.session import (
    FrameSelection,
    apply_selection,
    choose_frames,
    find_measured,
    parse_outputs,
    parse_reference,
    run_derotation,
    series_epochs,
)
from derot.core.ephem.rotation import default_systems
from derot.core.ephem.table import parse_step


def derotate_cmd(
    paths: Annotated[list[Path], typer.Argument(help="Measured images or folders", exists=True)],
    ref: Annotated[str, typer.Option(help="mid, HH:MM[:SS], ISO time or an image name")] = "mid",
    window: Annotated[
        str | None, typer.Option(help="Use frames within this span, e.g. 20m")
    ] = None,
    count: Annotated[
        int | None, typer.Option(help="Use the N frames nearest the reference")
    ] = None,
    every: Annotated[
        str | None, typer.Option(help="Make a series: one image every e.g. 2m (needs --window)")
    ] = None,
    system: Annotated[
        str | None,
        typer.Option(help="Longitude system: I, II, III (default: II Jupiter, III Saturn)"),
    ] = None,
    view: Annotated[
        str, typer.Option(help="corrected (unmirrored, axis up) or captured")
    ] = "corrected",
    out: Annotated[
        Path | None, typer.Option(help="Output folder (default: <folder>/derotated)")
    ] = None,
    exclude: Annotated[
        str | None, typer.Option(help="Frames to leave out, e.g. 1956_5,1958_2 (saved per night)")
    ] = None,
    include: Annotated[
        str | None, typer.Option(help="Frames to force in, overriding the auto rule (saved)")
    ] = None,
    min_sharpness: Annotated[
        float | None, typer.Option(help="Auto: leave out frames below this share of the best")
    ] = None,
    all_frames: Annotated[
        bool, typer.Option("--all", help="Use every measured frame (no auto selection)")
    ] = False,
    sidecars: Annotated[
        Path | None, typer.Option(help="Folder holding the .derot.json files")
    ] = None,
    outputs: Annotated[
        str,
        typer.Option(
            help="raw (main, from unsharpened stacks), preview (from _conv stacks) or raw,preview"
        ),
    ] = "raw,preview",
    rolling: Annotated[
        int | None,
        typer.Option(
            help="Animation series: derotate every N consecutive frames (1-N, 2-N+1, ...)"
        ),
    ] = None,
    step: Annotated[int, typer.Option(help="Rolling: move the batch by this many frames")] = 1,
    recipe: Annotated[
        str | None,
        typer.Option(help="Rolling: post-process each image with this recipe (e.g. auto)"),
    ] = None,
    animate: Annotated[
        str | None,
        typer.Option(help="Rolling: animation of the processed images: apng, gif, webp"),
    ] = None,
    fps: Annotated[float, typer.Option(help="Rolling: animation frames per second")] = 8.0,
    align_rgb: Annotated[
        bool,
        typer.Option(
            "--align-rgb/--no-align-rgb",
            help="Align red and blue to green in every stack before derotating (dispersion)",
        ),
    ] = True,
    preset: Annotated[
        str | None,
        typer.Option(help="'recommended': use the session's recommended preset (derot recommend)"),
    ] = None,
    conv_suffix_opt: Annotated[
        str | None,
        typer.Option(
            "--conv-suffix", help="Sharpened-twin suffix (default: derot.toml [pairing] or _conv)"
        ),
    ] = None,
) -> None:
    """Derotate and stack measured images to a reference time (WinJUPOS-style derotation)."""
    try:
        wanted = parse_outputs(outputs)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    notes: list[str] = []
    images, missing = find_measured(paths, sidecars, conv_suffix_opt, notes)
    # the folder you name holds the session (outputs, selection), even when the raw twins
    # live in a sibling folder such as saturnRaw/
    session_dir = paths[0] if paths[0].is_dir() else paths[0].parent
    for note in notes:
        typer.echo(f"pairing: {note}", err=True)
    rec = None
    if preset is not None and preset != "recommended":
        typer.echo("--preset takes 'recommended' (named presets are for `derot night`)", err=True)
        raise typer.Exit(1)
    if images and preset == "recommended":
        from derot.core.recommend.recommender import apply_recommendation, recommend_folder

        _an, rec = recommend_folder(session_dir)
        unknown = apply_recommendation(images, rec)
        if unknown:
            typer.echo(f"not in the analysis (left out): {', '.join(unknown)}", err=True)
        ref, window, count, every = rec.reference_utc, f"{2 * rec.window_half_min}m", None, None
        for reason in rec.reasons:
            typer.echo(f"· {reason}")
        for warn in rec.warnings:
            typer.echo(f"⚠ {warn}", err=True)
    if images and rec is None:
        folder = session_dir
        sel = FrameSelection.load(folder)
        changed = False
        if exclude:
            sel.exclude += [x.strip() for x in exclude.split(",") if x.strip()]
            changed = True
        if include:
            sel.include += [x.strip() for x in include.split(",") if x.strip()]
            changed = True
        if min_sharpness is not None:
            sel.min_sharpness = min_sharpness
            changed = True
        if changed:
            sel.save(folder)
        if all_frames:
            sel = FrameSelection(min_sharpness=0.0, drop_flagged=False)
        apply_selection(images, sel)
        out_of = [mi for mi in images if not mi.selected]
        if out_of:
            typer.echo("left out: " + ", ".join(f"{mi.tag} ({mi.why})" for mi in out_of))
    if missing:
        typer.echo(
            f"{len(missing)} images have no measurement (run `derot measure` first)", err=True
        )
    if not images:
        typer.echo("No measured images found.")
        raise typer.Exit(1)
    if len({mi.meas.target for mi in images}) > 1:
        typer.echo("Images of more than one planet: pass one planet's images.", err=True)
        raise typer.Exit(1)
    if len({mi.meas.image_size for mi in images}) > 1:
        typer.echo("Note: images of different sizes; each keeps its own measurement.", err=True)
    opts = DerotateOptions(view=view, align_rgb=align_rgb)
    if system:
        planet = images[0].meas.target
        match = [s for s in default_systems(planet) if s.name.upper() == system.upper()]
        if not match:
            typer.echo(f"System {system} not available for {planet.value}", err=True)
            raise typer.Exit(1)
        opts.system = match[0]
    win = parse_step(window).sec / 60.0 if window else None
    out_dir = out or (session_dir / "derotated")
    if rolling is not None:
        _rolling(images, rolling, step, opts, out_dir, wanted, recipe, animate, fps)
        return

    if every:
        if win is None:
            typer.echo("--every needs --window", err=True)
            raise typer.Exit(1)
        epochs = series_epochs(images, win, parse_step(every).sec / 60.0)
    else:
        epochs = [parse_reference(ref, images)]
    for epoch in epochs:
        chosen = choose_frames(images, epoch, win, count)
        if not chosen:
            typer.echo(f"{epoch.utc.isot[:19]}: no frames in range", err=True)
            continue
        r = run_derotation(chosen, epoch, opts, out_dir, outputs=wanted)
        for w in r.warnings:
            typer.echo(f"{epoch.utc.isot[:19]}: warning: {w}", err=True)
        res = r.result
        span = res.measurement.fit["span_min"]
        typer.echo(
            f"{' + '.join(p.name for p in r.paths)}: {len(chosen)} frames over {span:.1f} min, "
            f"system {res.log['system']}, limb darkening k={res.log['limb_darkening_k']}"
        )
    typer.echo(f"output in {out_dir}")


def _rolling(
    images: list,  # type: ignore[type-arg]
    size: int,
    step: int,
    opts: DerotateOptions,
    out_dir: Path,
    wanted: tuple[str, ...],
    recipe: str | None,
    animate: str | None,
    fps: float,
) -> None:
    from derot.core.derotate.session import ANIMATION_FORMATS, run_rolling
    from derot.core.postprocess.run import load_recipe

    formats = tuple(x.strip().lower() for x in (animate or "").split(",") if x.strip())
    bad = [f for f in formats if f not in ANIMATION_FORMATS]
    if bad:
        typer.echo(f"--animate takes {', '.join(ANIMATION_FORMATS)}", err=True)
        raise typer.Exit(1)
    if formats and recipe is None:
        recipe = "auto"
        typer.echo("animations are made from processed images: using recipe 'auto'", err=True)
    try:
        r = run_rolling(
            images,
            size,
            step,
            opts,
            out_dir,
            wanted,
            load_recipe(recipe) if recipe else None,
            formats,
            fps,
            progress=lambda t: typer.echo(t, err=True),
        )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    for w in r.warnings:
        typer.echo(f"warning: {w}", err=True)
    typer.echo(f"{len(r.derotated)} derotated images in {r.folder}")
    if r.processed:
        typer.echo(f"{len(r.processed)} processed")
    for a in r.animations:
        typer.echo(f"animation: {a}")
