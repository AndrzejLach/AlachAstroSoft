"""`derot analyze`, `derot recommend` and `derot rate`: session analysis and recommendations."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from derot.core.recommend.recommender import hhmm, recommend_folder


def _store(folder: Path, out: Path | None) -> Path | None:
    if out is None:
        return None
    return out / "_".join(folder.resolve().parts[-3:])


def _row(cols: list[str], widths: list[int]) -> str:
    return "  ".join(
        c.ljust(w) if i == len(cols) - 1 else c.rjust(w) if i else c.ljust(w)
        for i, (c, w) in enumerate(zip(cols, widths, strict=True))
    )


def analyze_cmd(
    folders: Annotated[list[Path], typer.Argument(help="Session folder(s)", exists=True)],
    profile: Annotated[str | None, typer.Option(help="Rules profile (telescope/camera)")] = None,
    fresh: Annotated[
        bool, typer.Option(help="Re-analyse even if a saved analysis is current")
    ] = False,
    out: Annotated[
        Path | None,
        typer.Option(help="Write the JSON files to OUT/<folder name> (for read-only folders)"),
    ] = None,
    family: Annotated[
        str | None,
        typer.Option(help="Stack family when a folder holds several, e.g. drizzle"),
    ] = None,
    night: Annotated[
        str | None,
        typer.Option(help="Night (YYYY-MM-DD) when a folder holds several"),
    ] = None,
) -> None:
    """Measure every stack of each session: time, score, SNR, altitude, and whether the
    recommendation keeps it. Writes session.analysis.json and session.recommendation.json."""
    for folder in folders:
        try:
            a, rec = recommend_folder(
                folder, profile, not fresh, _store(folder, out), family, night
            )
        except ValueError as exc:
            typer.echo(f"{folder}: {exc}", err=True)
            continue
        s = a.summary
        typer.echo(
            f"\n{folder}  —  {a.planet.capitalize()}, {s.stacks} stacks over {s.span_min:.0f} min, "
            f"score best {s.best:.0f} / median {s.median:.0f} / worst {s.worst:.0f}, "
            f"seeing {s.trend}"
        )
        widths = [6, 6, 6, 7, 4, 40]
        typer.echo(_row(["time", "score", "SNR", "alt", "use", "reason"], widths))
        by_tag = {d.tag: d for d in rec.stacks}
        for st in a.stacks:
            d = by_tag[st.tag]
            alt = "—" if st.sky.altitude_deg is None else f"{st.sky.altitude_deg:.0f}°"
            typer.echo(
                _row(
                    [
                        hhmm(st.time_utc),
                        f"{st.score:.0f}",
                        f"{st.snr:.0f}",
                        alt,
                        "yes" if d.included else "no",
                        "" if d.included else d.reason,
                    ],
                    widths,
                )
            )
        for w in a.warnings:
            typer.echo(f"warning: {w}", err=True)


def recommend_cmd(
    folders: Annotated[list[Path], typer.Argument(help="Session folder(s)", exists=True)],
    profile: Annotated[str | None, typer.Option(help="Rules profile (telescope/camera)")] = None,
    fresh: Annotated[
        bool, typer.Option(help="Re-analyse even if a saved analysis is current")
    ] = False,
    out: Annotated[
        Path | None,
        typer.Option(help="Write the JSON files to OUT/<folder name> (for read-only folders)"),
    ] = None,
    family: Annotated[
        str | None,
        typer.Option(help="Stack family when a folder holds several, e.g. drizzle"),
    ] = None,
    night: Annotated[
        str | None,
        typer.Option(help="Night (YYYY-MM-DD) when a folder holds several"),
    ] = None,
) -> None:
    """Recommend a derotation preset for each session, with its reasons and warnings."""
    for folder in folders:
        try:
            _a, rec = recommend_folder(
                folder, profile, not fresh, _store(folder, out), family, night
            )
        except ValueError as exc:
            typer.echo(f"{folder}: {exc}", err=True)
            continue
        p = rec.preset
        typer.echo(f"\n{folder}")
        typer.echo(
            f"  reference {rec.reference_utc[:19]} UT, window ±{rec.window_half_min:g} min, "
            f"{len(rec.included)} of {len(rec.stacks)} stacks, limb fit {rec.fit_mode}, "
            f"moons {'on' if rec.moons else 'off'}" + (", rings on" if rec.rings else "")
        )
        typer.echo(
            f"  preset: window_min={p.window_min} reference={p.reference} exclude={list(p.exclude)}"
        )
        for r in rec.reasons:
            typer.echo(f"  · {r}")
        for d in rec.stacks:
            if not d.included:
                typer.echo(f"  · {d.reason}")
        for w in rec.warnings:
            typer.echo(f"  ⚠ {w}")
        typer.echo(f"  saved {(_store(folder, out) or folder) / 'session.recommendation.json'}")


def rate_cmd(
    image: Annotated[Path, typer.Argument(help="A derotated result", exists=True)],
    stars: Annotated[int, typer.Argument(min=1, max=5, help="1 (poor) to 5 (excellent)")],
) -> None:
    """Rate a derotated result (kept in the decisions log for later learning)."""
    from derot.core.recommend.decisions import log_decision
    from derot.core.recommend.recommender import Recommendation

    folder = image.parent.parent if image.parent.name == "derotated" else image.parent
    rec = None
    try:
        rec = Recommendation.load(folder)
    except (OSError, ValueError):
        pass
    p = log_decision("rating", folder, rec, rating=stars, detail={"image": image.name})
    typer.echo(f"rated {image.name}: {stars}/5 ({p})")
