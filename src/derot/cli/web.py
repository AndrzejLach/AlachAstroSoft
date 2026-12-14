"""`derot web`: the static web page of the ephemerides (docs/design/ephemeris-web.md)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import typer

from derot.core.ephem.bodies import Planet

web_app = typer.Typer(help="Static web page of the ephemerides (Tonight).")


def _years(spec: str) -> list[int]:
    if not spec:
        y = datetime.now(UTC).year
        return list(range(y - 6, y + 7))  # last, this and next year, plus five more each side
    if "-" in spec:
        a, b = (int(x) for x in spec.split("-", 1))
        return list(range(a, b + 1))
    return [int(x) for x in spec.split(",")]


@web_app.command("build")
def build_cmd(
    out: str = typer.Option("out/web", "--out", help="Folder for the page"),
    years: str = typer.Option(
        "", "--years", help="2026, 2025-2027 or 2026,2027 (default: this year +-6)"
    ),
    planets: str = typer.Option("all", "--planets", help="all, or jupiter,saturn,..."),
    workers: int = typer.Option(4, "--workers"),
    no_packs: bool = typer.Option(False, "--no-packs", help="Page and textures only (keep packs)"),
) -> None:
    """Copy the page, write ephemeris packs per planet and year, textures and the manifest."""
    from derot.web.site import PLANET_ORDER, build_site

    chosen = PLANET_ORDER if planets == "all" else [Planet.parse(p) for p in planets.split(",")]
    path = build_site(Path(out), chosen, _years(years), workers, not no_packs, typer.echo)
    typer.echo(f"Page in {path} (serve it: python -m http.server -d {path})")


@web_app.command("golden")
def golden_cmd(
    out: str = typer.Option("tests/data/web", "--out", help="Folder for golden.json + packs"),
) -> None:
    """The core's answers for the browser tests (golden.json + short packs)."""
    from derot.web.site import golden

    typer.echo(f"Wrote {golden(Path(out))}")
