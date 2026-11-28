"""`derot measure` and `derot import-winjupos`."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from derot.core.ephem.bodies import Planet
from derot.core.ephem.table import guess_planet
from derot.core.io.images import IMAGE_SUFFIXES, read_image
from derot.core.io.pairs import conv_suffix, pair_stacks
from derot.core.measure.batch import measure_session
from derot.core.measure.model import save_sidecar, sidecar_path
from derot.core.measure.pairing import pair_jobs, transfer_to_raw
from derot.core.measure.review import contact_sheet
from derot.core.measure.session import SessionSettings, import_winjupos, is_winjupos_derotated


def _images(paths: list[Path], recursive: bool, include_derotated: bool = False) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        if p.is_dir():
            it = p.rglob("*") if recursive else p.iterdir()
            out += sorted(
                f
                for f in it
                if f.suffix.lower() in IMAGE_SUFFIXES
                and f.is_file()
                and not f.name.endswith(".derot.json")
            )
        else:
            out.append(p)
    if not include_derotated:
        skipped = [p for p in out if is_winjupos_derotated(p)]
        if skipped:
            typer.echo(
                f"skipping {len(skipped)} WinJUPOS derotated outputs "
                "(--include-derotated to measure them)",
                err=True,
            )
        out = [p for p in out if p not in skipped]
    return out


def measure(
    paths: Annotated[list[Path], typer.Argument(help="Images or folders", exists=True)],
    planet: Annotated[str | None, typer.Option(help="Planet (default: from file names)")] = None,
    mirrored: Annotated[
        bool | None,
        typer.Option(
            "--mirrored/--no-mirrored",
            help="Only if you know it: images are E-W mirror images (default: detect from moons)",
        ),
    ] = None,
    rotation: Annotated[
        float | None, typer.Option(help="Celestial north, deg CCW from image-up")
    ] = None,
    radius: Annotated[str, typer.Option(help="auto (session scale), free, or pixels")] = "auto",
    out: Annotated[
        Path | None, typer.Option(help="Write sidecars here instead of next to images")
    ] = None,
    overwrite: Annotated[bool, typer.Option(help="Replace existing sidecars")] = False,
    review: Annotated[
        bool, typer.Option(help="Write an overlay contact sheet to out/compare")
    ] = False,
    recursive: Annotated[bool, typer.Option("--recursive", "-r")] = False,
    include_derotated: Annotated[
        bool, typer.Option(help="Also measure WinJUPOS derotated outputs")
    ] = False,
    conv_suffix_opt: Annotated[
        str | None,
        typer.Option(
            "--conv-suffix", help="Sharpened-twin suffix (default: derot.toml [pairing] or _conv)"
        ),
    ] = None,
) -> None:
    """Fit the planet's outline in every image and write <image>.derot.json sidecars.
    Raw stacks with a sharpened twin (<name>_conv.tif) are measured on the twin; both get a
    sidecar."""
    files = _images(paths, recursive, include_derotated)
    if not files:
        typer.echo("Nothing to measure.")
        raise typer.Exit(0)
    pairing = pair_stacks(files, conv_suffix(files[0].parent, conv_suffix_opt))
    for note in pairing.notes:
        typer.echo(f"pairing: {note}", err=True)
    n_pairs = sum(p.paired for p in pairing.pairs)
    if n_pairs:
        typer.echo(f"{n_pairs} raw + sharpened pairs (measured on the sharpened twin)")

    def has_sidecar(f: Path | None) -> bool:
        return f is None or (out / sidecar_path(f).name if out else sidecar_path(f)).exists()

    pairs = pairing.pairs
    if not overwrite:
        done = [p for p in pairs if has_sidecar(p.raw) and has_sidecar(p.conv)]
        pairs = [p for p in pairs if p not in done]
        if done:
            typer.echo(f"{len(done)} already measured (use --overwrite to redo)")
    if not pairs:
        typer.echo("Nothing to measure.")
        raise typer.Exit(0)
    files = [p.measure_path for p in pairs]
    settings = SessionSettings.load(files[0].parent)
    if mirrored is not None:
        settings.mirrored = mirrored
    if rotation is not None:
        settings.rotation_deg = rotation
    pl = Planet.parse(planet) if planet else settings.planet
    jobs, bad = pair_jobs(pairs, pl, guess_planet)
    for f, why in bad.items():
        typer.echo(f"{f.name}: {why}", err=True)
    fixed = None if radius in ("auto", "free") else float(radius)
    res = measure_session(
        jobs,
        settings,
        fix_radius=radius == "auto",
        radius_px=fixed,
        progress=lambda s: typer.echo(s, err=True),
    )
    for note in transfer_to_raw(res, pairs):
        typer.echo(f"time: {note}", err=True)
    typer.echo(f'\nscale: {1 / res.px_per_arcsec:.4f}"/px' if res.px_per_arcsec else "")
    o = res.orientation
    typer.echo(
        f"orientation: {o.get('source')}"
        + (
            f" (mirrored={o['mirrored']}, rotation {o['rotation_deg']:.1f} deg)"
            if o.get("mirrored") is not None and o.get("rotation_deg") is not None
            else ""
        )
    )
    for grp in res.groups:
        go = grp["orientation"]
        typer.echo(
            f"  group {grp['size']}: {grp['images']} images, orientation {go.get('source')}"
            + (f" (mirrored={go['mirrored']})" if go.get("mirrored") is not None else "")
        )
    typer.echo(f"{'image':<56} {'cx':>8} {'cy':>8} {'R':>7} {'rot':>6} {'q':>5}")
    flagged = 0
    for p, m in sorted(res.measurements.items()):
        save_sidecar(m, p, out)
        flag = "  review" if m.needs_review else ""
        if m.measured_on:
            flag += f"  (from {m.measured_on})"
        if m.fit.get("orientation_note"):
            flag += f"  ({m.fit['orientation_note']})"
        flagged += m.needs_review
        typer.echo(
            f"{p.name[:56]:<56} {m.center_x:8.2f} {m.center_y:8.2f} {m.eq_radius_px:7.2f} "
            f"{m.rotation_deg:6.1f} {m.quality or 0:5.2f}{flag}"
        )
    for p, why in res.failures.items():
        typer.echo(f"{p.name}: FAILED {why}", err=True)
    typer.echo(
        f"\n{len(res.measurements)} measured, {flagged} to review, {len(res.failures)} failed"
    )
    if review and res.measurements:
        items = [
            (read_image(p).data, m)
            for p, m in sorted(res.measurements.items())
            if not m.measured_on
        ]
        tag = "_".join(files[0].parent.parts[-3:])
        sheet = contact_sheet(items, Path("out/compare") / f"measure_{tag}.png", res.px_per_arcsec)
        typer.echo(f"review sheet: {sheet}")
    if res.failures:
        raise typer.Exit(2)


def import_winjupos_cmd(
    folder: Annotated[Path, typer.Argument(exists=True, file_okay=False)],
    out: Annotated[Path | None, typer.Option(help="Write sidecars here")] = None,
    planet: Annotated[str | None, typer.Option()] = None,
) -> None:
    """Turn WinJUPOS .ims measurements into derot sidecars (image found via the .ims path)."""
    from derot.core.io.winjupos import read_ims

    n = 0
    for ims in sorted(folder.rglob("*.ims")):
        w = read_ims(ims)
        name = Path((w.image_path or "").replace("\\", "/")).name
        cands = [p for p in folder.rglob(name)] if name else []
        if not cands:
            typer.echo(f"{ims.name}: image {name or '?'} not found", err=True)
            continue
        img = cands[0]
        pl = Planet.parse(planet) if planet else guess_planet(img)
        if pl is None:
            typer.echo(f"{ims.name}: cannot tell the planet", err=True)
            continue
        save_sidecar(import_winjupos(ims, img, pl), img, out)
        n += 1
    typer.echo(f"{n} WinJUPOS measurements imported")
