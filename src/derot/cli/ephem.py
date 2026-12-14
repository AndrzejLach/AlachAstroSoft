"""`derot ephem` and `derot kernels` commands."""

from __future__ import annotations

import csv
import json
import sys
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer
from astropy.time import Time

from derot.core.config import default_site
from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import Site
from derot.core.ephem.rotation import default_systems
from derot.core.ephem.table import ephemeris_rows, guess_planet, parse_step, time_range


class Format(StrEnum):
    table = "table"
    csv = "csv"
    json = "json"


kernels_app = typer.Typer(help="Manage JPL ephemeris kernels.", no_args_is_help=True)


@kernels_app.command("download")
def kernels_download() -> None:
    """Download DE440s and the 1990-2040 satellite kernels (~110 MB)."""
    kernels.download_all(progress=typer.echo)
    typer.echo(f"kernels in {kernels.kernel_dir()}")


@kernels_app.command("path")
def kernels_path() -> None:
    """Print the kernel folder."""
    typer.echo(kernels.kernel_dir())


def _emit(rows: list[dict[str, Any]], fmt: Format, title: str | None = None) -> None:
    if not rows:
        return
    if fmt is Format.json:
        typer.echo(json.dumps(rows, indent=1))
        return
    if fmt is Format.csv:
        w = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
        return
    if title:
        typer.echo(f"\n{title}")
    keys = list(rows[0])
    widths = {k: max(len(k), *(len(str(r.get(k, ""))) for r in rows)) for k in keys}
    typer.echo("  ".join(k.rjust(widths[k]) for k in keys))
    for r in rows:
        typer.echo("  ".join(str(r.get(k, "")).rjust(widths[k]) for k in keys))


def _parse_time(text: str) -> Time:
    try:
        if text.replace(".", "", 1).isdigit():
            return Time(float(text), format="jd", scale="utc")
        return Time(text, scale="utc")
    except ValueError as exc:
        raise typer.BadParameter(f"cannot parse time {text!r}: {exc}") from exc


def ephem(
    planet: Annotated[str | None, typer.Argument(help="mercury ... neptune")] = None,
    time: Annotated[str | None, typer.Option("--time", "-t", help="UTC ISO time or JD")] = None,
    start: Annotated[str | None, typer.Option("--from", help="Range start (UTC)")] = None,
    end: Annotated[str | None, typer.Option("--to", help="Range end (UTC)")] = None,
    step: Annotated[str, typer.Option(help="Range step: 30s, 10m, 1h, 1d")] = "10m",
    files: Annotated[
        Path | None, typer.Option("--files", help="One row per image/video at its capture time")
    ] = None,
    site: Annotated[
        str | None, typer.Option(help="lat,lon[,elev_m]; 'geo' = geocentre; default: config")
    ] = None,
    systems: Annotated[
        str | None, typer.Option(help="Longitude systems, e.g. I,II,III (default: all)")
    ] = None,
    moons: Annotated[bool, typer.Option("--moons", help="Also list moon positions")] = False,
    night: Annotated[
        str | None,
        typer.Option(
            "--night",
            help="Night planner for the night of YYYY-MM-DD (or 'tonight'): twilight, rising, "
            "transit, setting, observable hours and a timeline (needs a site)",
        ),
    ] = None,
    season: Annotated[
        str | None,
        typer.Option(
            "--season",
            help="Season strip from YYYY-MM-DD (or 'tonight'): diameter, transit altitude, "
            "observable hours, phase and (Saturn) ring tilt B night by night (needs a site)",
        ),
    ] = None,
    days: Annotated[int, typer.Option("--days", help="Nights in the season strip")] = 180,
    fmt: Annotated[Format, typer.Option("--format", "-f")] = Format.table,
) -> None:
    """Planet geometry (CM, P, De, Ds, diameter, phase, rings, moons) for times or files."""
    obs: Site | None
    if site is None:
        obs = default_site()
    elif site.lower() in ("geo", "geocentre", "geocenter"):
        obs = None
    else:
        obs = Site.parse(site)

    if night is not None:
        if planet is None:
            raise typer.BadParameter("give a planet with --night")
        if obs is None:
            raise typer.BadParameter("--night needs a site: --site lat,lon or Settings → Site")
        _night(Planet.parse(planet), night, obs, step, fmt)
        return
    if season is not None:
        if planet is None:
            raise typer.BadParameter("give a planet with --season")
        if obs is None:
            raise typer.BadParameter("--season needs a site: --site lat,lon or Settings → Site")
        _season(Planet.parse(planet), season, days, obs, fmt)
        return

    jobs: list[tuple[Planet, Time, str]] = []
    if files is not None:
        from derot.cli.main import _media_files
        from derot.core.io.timestamps import capture_time

        for f in _media_files([files], recursive=False):
            p = Planet.parse(planet) if planet else guess_planet(f)
            if p is None:
                typer.echo(f"{f.name}: cannot tell the planet; pass it as an argument", err=True)
                continue
            jobs.append((p, capture_time(f).time, f.name))
    else:
        if planet is None:
            raise typer.BadParameter("give a planet (or --files)")
        p = Planet.parse(planet)
        if start or end:
            if not (start and end):
                raise typer.BadParameter("--from and --to go together")
            times = list(time_range(_parse_time(start), _parse_time(end), parse_step(step)))
        else:
            times = [_parse_time(time) if time else Time.now()]
        jobs = [(p, t, "") for t in times]

    rows: list[dict[str, Any]] = []
    mrows: list[dict[str, Any]] = []
    for p, t, label in jobs:
        sys_list = default_systems(p)
        if systems:
            wanted = {s.strip().upper() for s in systems.split(",")}
            sys_list = [s for s in sys_list if s.name.upper() in wanted] or sys_list
        r, m = ephemeris_rows(p, [t], obs, sys_list, with_moons=moons)
        if label:
            r[0] = {"file": label, **r[0]}
        rows.extend(r)
        mrows.extend(m)

    where = "geocentre" if obs is None else f"site {obs.lat_deg:.2f}, {obs.lon_deg:.2f}"
    if fmt is Format.table:
        typer.echo(f"# {where}; De/Ds planetocentric; P from true-of-date north")
    _emit(rows, fmt)
    if moons:
        _emit(mrows, fmt, title="Moons (offsets from planet centre; x/y in equatorial radii)")


def _season(p: Planet, when: str, days: int, site: Site, fmt: Format) -> None:
    from datetime import date

    from derot.core.ephem.night import night_of
    from derot.core.ephem.season import season_report

    d = night_of(Time.now(), site) if when.lower() == "tonight" else date.fromisoformat(when)
    try:
        rep = season_report(p, d, days, site)
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e
    if fmt is Format.json:
        typer.echo(json.dumps(rep, indent=1))
        return
    rows = [
        {
            "night": r["night"],
            "transit": (r["transit"] or "")[11:16],
            "transit alt": r["transit_alt_deg"],
            "best dark alt": r["best_alt_deg"],
            "observable h": r["observable_h"],
            'diam"': r["diameter_arcsec"],
            "phase": r["phase_deg"],
            **({"B": r["ring_b_deg"]} if p is Planet.SATURN else {}),
            "elong": r["elongation_deg"],
        }
        for r in rep["nights"]
    ]
    if fmt is Format.table:
        typer.echo(
            f"# {p.value.title()} season, {days} nights from {d}, site {site.lat_deg:.2f}, "
            f"{site.lon_deg:.2f}; transit UT; observable = Sun < {rep['sun_limit_deg']:g} deg and "
            f"{p.value} > {rep['min_alt_deg']:g} deg; elongation + east of the Sun"
        )
    _emit(rows, fmt)


def _night(p: Planet, when: str, site: Site, step: str, fmt: Format) -> None:
    from datetime import date

    import astropy.units as u

    from derot.core.ephem.night import night_of, night_plan, plan_dict

    d = night_of(Time.now(), site) if when.lower() == "tonight" else date.fromisoformat(when)
    plan = plan_dict(night_plan(p, d, site, step_min=parse_step(step).sec / 60.0))
    s = plan["samples"]
    rows = [
        {
            "utc": t[:16].replace("T", " "),
            "alt": a,
            "az": z,
            "sun alt": sa,
            **{f"CM {k}": v[i] for k, v in s["cm"].items()},
            'diam"': s["diameter"][i],
        }
        for i, (t, a, z, sa) in enumerate(
            zip(s["time"], s["alt"], s["az"], s["sun_alt"], strict=True)
        )
    ]
    if fmt is Format.json:
        typer.echo(json.dumps(plan, indent=1))
        return
    if fmt is Format.csv:
        _emit(rows, fmt)
        return

    def hm(t: str | None) -> str:  # to the nearest minute
        if t is None:
            return "--:--"
        return str((Time(t.rstrip("Z"), scale="utc") + 30 * u.s).isot)[11:16]

    tw = plan["twilight"]
    obs = ", ".join(f"{hm(i['start'])}-{hm(i['end'])}" for i in plan["observable"]) or "none"
    typer.echo(
        f"# {p.value.title()}, night of {d}, site {site.lat_deg:.2f}, {site.lon_deg:.2f}; UT"
    )
    typer.echo(f"Sun:     set {hm(plan['sunset'])}  rise {hm(plan['sunrise'])}")
    for k in ("civil", "nautical", "astronomical"):
        typer.echo(f"  {k:<13} dusk {hm(tw[k]['dusk'])}  dawn {hm(tw[k]['dawn'])}")
    typer.echo(
        f"{p.value.title()}: rise {hm(plan['planet_rise'])}  transit {hm(plan['planet_transit'])}"
        f"  set {hm(plan['planet_set'])}  highest {plan['max_alt_deg']:.1f} deg"
        f" at {hm(plan['max_alt_time'])}"
    )
    typer.echo(
        f"Observable (Sun < {plan['sun_limit_deg']:g} deg,"
        f" {p.value} > {plan['min_alt_deg']:g} deg): "
        f"{obs} ({plan['observable_minutes'] / 60:.1f} h)"
    )
    shown = [r for r in rows if r["sun alt"] < 0 or r["alt"] > 0]
    _emit(shown, fmt)


def events_cmd(
    planet: Annotated[
        str, typer.Argument(help="Planet with moons (Mars, Jupiter, Saturn, Uranus, Neptune)")
    ],
    start: Annotated[
        str, typer.Option("--from", help="First night (YYYY-MM-DD) or 'tonight'")
    ] = "tonight",
    nights: Annotated[int, typer.Option(help="How many nights")] = 30,
    kinds: Annotated[
        str | None,
        typer.Option(help="transit,shadow,occultation,eclipse,double-shadow,grs (default: all)"),
    ] = None,
    site: Annotated[
        str | None, typer.Option(help="lat,lon[,elev_m]; 'geo' = geocentre; default: config")
    ] = None,
    sun: Annotated[float | None, typer.Option(help="Sun limit (deg), default: config")] = None,
    alt: Annotated[float | None, typer.Option(help="Planet altitude limit (deg)")] = None,
    all_: Annotated[
        bool, typer.Option("--all", help="Also events that cannot be seen from the site")
    ] = False,
    fmt: Annotated[Format, typer.Option("--format", "-f")] = Format.table,
) -> None:
    """Moon events (transits, shadows, occultations, eclipses, double shadows) and the GRS on
    the central meridian, night by night, with what can be seen from the site."""
    from datetime import date

    from derot.core.ephem.events import events_report, parse_kinds
    from derot.core.ephem.night import night_of

    p = Planet.parse(planet)
    s = _site(site)
    if start.lower() == "tonight":
        first = night_of(Time.now(), s) if s else Time.now().to_datetime().date()
    else:
        first = date.fromisoformat(start)
    try:
        rep = events_report(p, first, nights, s, sun, alt, parse_kinds(kinds), not all_)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if fmt is Format.json:
        typer.echo(json.dumps(rep, indent=1))
        return

    def hm(e: dict[str, Any]) -> str:
        t = e["time"][11:16]
        if e["hidden"]:
            return f"[{t}]"
        return f"({t})" if e["observable"] is False else t

    rows = [
        {
            "night": r["night"],
            "event": _event_name(r),
            "start": hm(r["start"]),
            "end": hm(r["end"]) if r["kind"] != "grs" else "",
            "alt": ""
            if r["start"]["planet_alt_deg"] is None
            else f"{r['start']['planet_alt_deg']:.0f}",
            "seen": r["observable"],
        }
        for r in rep["events"]
    ]
    if fmt is Format.csv:
        _emit(rows, fmt)
        return
    where = "geocentric (no site)" if s is None else f"site {s.lat_deg:.2f}, {s.lon_deg:.2f}"
    typer.echo(
        f"# {p.value.title()} events, {nights} nights from {first}, {where}; UT"
        f" ((hh:mm): not observable, [hh:mm]: hidden behind or in the shadow of the planet)"
    )
    _emit(rows, fmt)


def _event_name(r: dict[str, Any]) -> str:
    k = r["kind"]
    if k == "grs":
        return "GRS on the CM"
    if k == "double-shadow":
        return (
            ("Triple" if r["note"] == "triple" else "Double") + " shadow: " + ", ".join(r["moons"])
        )
    names = {
        "transit": "transit",
        "shadow": "shadow transit",
        "occultation": "occultation",
        "eclipse": "eclipse",
    }
    if k in ("mutual-occultation", "mutual-eclipse"):  # "Io occults Europa (partial)"
        verb = "occults" if k == "mutual-occultation" else "eclipses"
        return f"{r['moons'][0]} {verb} {r['moons'][1]} ({r['note']})"
    if k in ("ring-occultation", "ring-shadow"):  # Saturn: "Mimas behind the B ring"
        return f"{r['moons'][0]}{' shadow' if k == 'ring-shadow' else ''} {r['note']}"
    return f"{r['moons'][0]} {names.get(k, k)}"


def _site(text: str | None) -> Site | None:
    if text is None:
        return default_site()
    if text.lower() in ("geo", "geocentre", "geocenter"):
        return None
    return Site.parse(text)
