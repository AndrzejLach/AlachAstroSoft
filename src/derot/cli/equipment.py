"""`derot equipment`: scopes, cameras and setups (shared with Settings -> Equipment)."""

from __future__ import annotations

from dataclasses import replace
from typing import Annotated

import typer

from derot.core.capture.equipment import (
    EquipmentError,
    equipment_path,
    load_equipment,
    measured_summary,
    save_equipment,
)

equipment_app = typer.Typer(help="Telescope, camera, barlow and ADC setups.", no_args_is_help=True)


def _fail(e: Exception) -> None:
    typer.echo(f"error: {e}", err=True)
    raise typer.Exit(1)


@equipment_app.command("list")
def list_cmd() -> None:
    """All setups (* = active)."""
    try:
        eq = load_equipment()
    except EquipmentError as e:
        _fail(e)
        return
    p = equipment_path()
    typer.echo(f"{p}{'' if p.exists() else ' (not saved yet)'}")
    if not eq.setups:
        typer.echo("No equipment yet: add it in the app (Settings -> Equipment).")
    for st in eq.setups:
        o = eq.optics(st.name)
        barlow = f"barlow {o.barlow:g}x" if o.barlow > 1 else "no barlow"
        typer.echo(
            f"{'*' if st.name == eq.active else ' '} {st.name}: {st.scope} + {st.camera}, "
            f"{barlow}, "
            f'ADC {"yes" if st.adc else "no"} -> f/{o.f_ratio:.1f}, {o.arcsec_per_px:.4f}"/px'
        )


@equipment_app.command("show")
def show_cmd(
    setup: Annotated[str | None, typer.Argument(help="Setup (default: active)")] = None,
) -> None:
    """Derived optics of one setup."""
    try:
        o = load_equipment().optics(setup)
    except EquipmentError as e:
        _fail(e)
        return
    sc, cam = o.scope, o.camera
    typer.echo(f"{o.setup}")
    typer.echo(f"  scope   {sc.name}: {sc.aperture_mm:g} mm, {sc.focal_mm:g} mm ({sc.kind})"
               + (f", obstruction {sc.obstruction:.0%}" if sc.obstruction else ""))  # fmt: skip
    typer.echo(f"  camera  {cam.name}: {cam.pixel_um:g} um, {cam.width_px}x{cam.height_px}, "
               f"{cam.colour}, {cam.bit_depth}-bit")  # fmt: skip
    typer.echo(
        f"  barlow  {f'{o.barlow:g}x' if o.barlow > 1 else 'none'}   ADC {'yes' if o.adc else 'no'}"
    )
    typer.echo(f"  EFL {o.efl_mm:.0f} mm, f/{o.f_ratio:.1f}, {o.arcsec_per_px:.4f}\"/px "
               f"({o.sampling} sampling; Nyquist f/{o.nyquist_f_ratio:.1f})")  # fmt: skip
    typer.echo(f'  resolution: Rayleigh {o.rayleigh_arcsec:.2f}", Dawes {o.dawes_arcsec:.2f}"')
    if o.fov_arcmin:
        typer.echo(f"  field {o.fov_arcmin[0]:.1f}' x {o.fov_arcmin[1]:.1f}'")
    m = measured_summary(o.setup, o.barlow)
    if m:
        typer.echo(
            f'  measured on {m["nights"]} night(s): {m["arcsec_per_px"]:.4f}"/px '
            f"= barlow {m['barlow']:.3f}x"
        )


@equipment_app.command("use")
def use_cmd(setup: Annotated[str, typer.Argument(help="Setup to make active")]) -> None:
    """Make a setup the active one."""
    try:
        eq = load_equipment()
        eq.setup(setup)
        eq.active = setup
        typer.echo(f"active: {setup} ({save_equipment(eq)})")
    except EquipmentError as e:
        _fail(e)


@equipment_app.command("set")
def set_cmd(
    setup: Annotated[str | None, typer.Argument(help="Setup (default: active)")] = None,
    barlow: Annotated[float | None, typer.Option(help="Barlow factor, 0 = none")] = None,
    adc: Annotated[bool | None, typer.Option("--adc/--no-adc", help="ADC in the train")] = None,
) -> None:
    """Change a setup's barlow or ADC."""
    try:
        eq = load_equipment()
        st = eq.setup(setup)
        new = replace(st, barlow=st.barlow if barlow is None else barlow,
                      adc=st.adc if adc is None else adc)  # fmt: skip
        eq.setups = [new if s.name == st.name else s for s in eq.setups]
        save_equipment(eq)
    except EquipmentError as e:
        _fail(e)
        return
    show_cmd(new.name)


@equipment_app.command("cameras")
def cameras_cmd(
    brand: Annotated[
        str | None, typer.Argument(help="ZWO, Player One, QHY, SVBONY or Altair")
    ] = None,
    find: Annotated[str, typer.Option("--find", help="Part of the model or sensor, e.g. 462")] = "",
) -> None:
    """Cameras in the catalog (Settings -> Equipment -> Cameras -> Add from the catalog)."""
    from derot.core.capture.camera_catalog import brands
    from derot.core.capture.camera_catalog import find as find_cameras

    rows = find_cameras(brand, find)
    if not rows:
        _fail(EquipmentError(f"no catalog camera matches; brands: {', '.join(brands())}"))
    for c in rows:
        typer.echo(
            f"{c.name:28} {c.sensor:12} {c.pixel_um:5.2f} um {c.width_px:5d} x {c.height_px:<5d}"
            f" {c.colour:5} {c.bit_depth} bit"
        )
