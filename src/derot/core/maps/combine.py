"""Combine several nights into one map with the best longitude coverage.

1. ``scan_nights``: every night (stack group) of one planet under the given folders, measured
   (optionally measuring the ones that are not), with the longitudes each night shows. Coverage
   comes from the stack times and the ephemeris (no map is built), so a season scans in seconds.
2. ``suggest``: the shortest run of nights reaching the target coverage (features drift between
   nights, so fewer days make a sharper map); ties go to more coverage, then more stacks.
3. ``make_combined``: one folder holding links to the chosen nights' stacks (raw + sharpened
   twins), copies of their measurements and each night's frame selection, plus ``combine.json``.
   It opens like any session; the nights' own folders are never changed.
4. ``run_combine``: all of the above, then the map (and its sessions table).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.derotate.session import (
    FrameSelection,
    MeasuredImage,
    apply_selection,
    find_measured,
)
from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.ephem.rotation import LongitudeSystem
from derot.core.io.pairs import DEFAULT_SUFFIX, conv_suffix
from derot.core.maps.sessions_table import NIGHT_GAP_H

COMBINE_FILE = "combine.json"
COMBINE_VERSION = 1
SAMPLE_MIN = 5.0  # coverage: one stack every 5 minutes is plenty (a turn of ~3 degrees)
LATS = (-20.0, 0.0, 20.0)  # planetographic latitudes sampled for coverage

Progress = Callable[[str], None]


@dataclass
class Night:
    folder: Path
    planet: Planet
    family: str
    images: list[MeasuredImage]  # measured stacks (selected or not)
    seen: NDArray[np.bool_]  # per degree of longitude, from the selected stacks
    unmeasured: int = 0

    @property
    def chosen(self) -> list[MeasuredImage]:
        return [mi for mi in self.images if mi.selected]

    @property
    def first(self) -> Time:
        return min((mi.meas.time for mi in self.chosen or self.images), key=lambda t: t.jd)

    @property
    def last(self) -> Time:
        return max((mi.meas.time for mi in self.chosen or self.images), key=lambda t: t.jd)

    @property
    def date(self) -> str:
        return str(self.first.utc.isot)[:10]

    @property
    def id(self) -> str:
        """Stable id of the night across scans: folder and stack family."""
        return f"{self.folder}|{self.family}"

    @property
    def key(self) -> str:
        return f"{self.date} {self.folder.name}" + (f"/{self.family}" if self.family else "")

    @property
    def coverage_pct(self) -> float:
        return round(100.0 * float(self.seen.mean()), 1)

    @property
    def stems(self) -> set[str]:
        return {mi.path.stem.split("_lapl")[0] for mi in self.images}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "folder": str(self.folder),
            "family": self.family,
            "date": self.date,
            "first": str(self.first.utc.isot)[:19],
            "last": str(self.last.utc.isot)[:19],
            "stacks": len(self.chosen),
            "left_out": [f"{mi.path.name} ({mi.why})" for mi in self.images if not mi.selected],
            "unmeasured": self.unmeasured,
            "coverage_pct": self.coverage_pct,
            "seen": _encode_seen(self.seen),
        }


@dataclass
class Window:
    nights: list[Night]
    coverage_pct: float
    span_days: int
    reached: bool  # the target coverage was reached

    @property
    def stacks(self) -> int:
        return sum(len(n.chosen) for n in self.nights)


@dataclass
class Scan:
    planet: Planet
    system: LongitudeSystem
    nights: list[Night] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _encode_seen(seen: NDArray[np.bool_]) -> str:
    """360 booleans as a string of '1'/'0' (compact and readable in JSON)."""
    return "".join("1" if s else "0" for s in seen)


def coverage(images: list[MeasuredImage], system: LongitudeSystem) -> NDArray[np.bool_]:
    """Longitudes (one per degree) the stacks show well enough to count in a map: the map's own
    weight (face-on and lit) above 5 % at the equator and +-20 degrees latitude."""
    from derot.core.derotate.project import frame_geometry, lonlat_to_body
    from derot.core.maps.build import MapOptions, _smooth, _sun_body, graphic_to_centric

    seen = np.zeros(360, dtype=bool)
    if not images:
        return seen
    planet = images[0].meas.target
    data = PLANETS[planet]
    k = data.polar_radius_km / data.equatorial_radius_km
    opts = MapOptions()
    lon = np.arange(360) + 0.5
    lon2, lat2 = np.meshgrid(lon, np.array(LATS))
    b = lonlat_to_body(lon2.ravel(), graphic_to_centric(lat2.ravel(), k), k, data.east_positive)
    nrm = b * np.array([1.0, 1.0, 1.0 / (k * k)])
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True)
    picked: list[MeasuredImage] = []
    for mi in sorted(images, key=lambda m: m.meas.time.jd):
        if not picked or (mi.meas.time - picked[-1].meas.time).sec >= SAMPLE_MIN * 60:
            picked.append(mi)
    if picked[-1] is not images[-1] and len(images) > 1:
        picked.append(max(images, key=lambda m: m.meas.time.jd))
    for mi in picked:
        fg = frame_geometry(mi.meas, system)
        mu = nrm @ (fg.body @ fg.toward_obs)
        mu0 = nrm @ _sun_body(mi.meas, fg.body)
        w = _smooth(mu, *opts.feather) * _smooth(mu0, *opts.feather) * np.clip(mu, 0, 1) ** 2
        seen |= (w.reshape(len(LATS), 360) > 0.05).any(axis=0)
    return seen


def _is_combined(folder: Path) -> bool:
    return (folder / COMBINE_FILE).exists()


def scan_nights(
    roots: list[Path],
    planet: Planet | None = None,
    system: LongitudeSystem | str | None = None,
    measure: bool = False,
    progress: Progress | None = None,
) -> Scan:
    """Every night of one planet under ``roots`` with its coverage. Unmeasured stacks are
    measured first with ``measure`` (sidecars go to each night's ``measurements/`` as usual),
    else listed as unmeasured. Combined folders are skipped; a night found twice (the same
    captures in two folders) is kept once, from the folder with more measured stacks."""
    from derot.core.batch.night import discover, process_night
    from derot.core.batch.presets import BUILTIN, Preset
    from derot.core.derotate.engine import default_derotation_system

    preset = Preset(name="combine", min_frames=1, min_span_min=0.0)
    groups, notes = discover(roots, preset)
    groups = [g for g in groups if not any(_is_combined(p) for p in (g.folder, *g.folder.parents))]
    planets = sorted({g.planet for g in groups}, key=lambda p: p.value)
    if planet is None:
        if len(planets) != 1:
            names = ", ".join(p.value for p in planets) or "none"
            raise ValueError(f"choose a planet (found: {names})")
        planet = planets[0]
    groups = [g for g in groups if g.planet is planet]
    several = _multi_night_folders(groups)
    scan_notes = [f"{f.name}: holds several nights (skipped)" for f in sorted(several)]
    groups = [g for g in groups if g.folder not in several]
    if not groups:
        raise ValueError(f"no {planet.value} stacks found")
    if isinstance(system, str):
        from derot.core.maps.session import system_for

        system = system_for(planet, system)
    system = system or default_derotation_system(planet)
    scan = Scan(planet, system, notes=scan_notes + [n for n in notes if "skipped" not in n])
    for i, g in enumerate(groups):
        if progress:
            progress(f"[{i + 1}/{len(groups)}] {g.folder.name}")
        files = g.all_files()
        images, missing = find_measured(files)
        if missing and measure:
            if progress:
                progress(f"measuring {len(missing)} stacks in {g.folder.name}")
            process_night([g.folder], BUILTIN["measure-only"], groups=[g])
            images, missing = find_measured(files)
        if not images:
            scan.notes.append(f"{g.folder.name}: not measured ({len(missing)} stacks)")
            continue
        apply_selection(images, FrameSelection.load(g.folder))
        if not any(mi.selected for mi in images):
            scan.notes.append(f"{g.folder.name}: every stack left out by the frame selection")
            continue
        night = Night(g.folder, planet, g.family, images, np.zeros(360, bool), len(missing))
        night.seen = coverage(night.chosen, system)
        scan.nights.append(night)
    scan.nights = _dedupe(scan.nights, scan.notes)
    scan.nights.sort(key=lambda n: n.first.jd)
    return scan


def _multi_night_folders(groups: list[Any]) -> set[Path]:
    """Folders whose stacks (by the capture time in their names) span several nights: earlier
    combined folders made by hand. They are not nights of their own."""
    from derot.core.io.timestamps import capture_time

    by_folder: dict[Path, list[float]] = {}
    for g in groups:
        by_folder.setdefault(g.folder, []).extend(capture_time(f).time.jd for f in g.files)
    return {
        f
        for f, jds in by_folder.items()
        if len(jds) > 1 and float(np.max(np.diff(sorted(jds)))) * 24 > NIGHT_GAP_H
    }


def _dedupe(nights: list[Night], notes: list[str]) -> list[Night]:
    kept: list[Night] = []
    for n in sorted(nights, key=lambda n: -len(n.chosen)):
        twin = next(
            (k for k in kept if len(n.stems & k.stems) >= 0.5 * min(len(n.stems), len(k.stems))),
            None,
        )
        if twin is None:
            kept.append(n)
        else:
            notes.append(f"{n.folder}: the same captures as {twin.folder} (used that one)")
    return kept


def _night_day(n: Night) -> int:
    return int(datetime.fromisoformat(n.date).toordinal())


def windows(nights: list[Night]) -> list[Window]:
    """Every run of consecutive nights (by date), with its combined coverage."""
    out: list[Window] = []
    for i in range(len(nights)):
        seen = np.zeros(360, dtype=bool)
        for j in range(i, len(nights)):
            seen = seen | nights[j].seen
            span = _night_day(nights[j]) - _night_day(nights[i])
            out.append(Window(nights[i : j + 1], round(100 * float(seen.mean()), 1), span, False))
    return out


def suggest(nights: list[Night], target_pct: float = 99.0, max_days: int | None = None) -> Window:
    """The shortest run of nights reaching ``target_pct`` of longitudes (ties: more coverage,
    then more stacks). When none reaches it: the most coverage within ``max_days`` (or overall),
    shortest first."""
    if not nights:
        raise ValueError("no nights to choose from")
    ws = windows(sorted(nights, key=lambda n: n.first.jd))
    if max_days is not None:
        ws = [w for w in ws if w.span_days <= max_days] or ws[:1]
    good = [w for w in ws if w.coverage_pct >= target_pct]
    if good:
        best = min(good, key=lambda w: (w.span_days, -w.coverage_pct, -w.stacks))
        best.reached = True
        return best
    return min(ws, key=lambda w: (-w.coverage_pct, w.span_days, -w.stacks))


def pick(nights: list[Night], names: list[str]) -> list[Night]:
    """Nights chosen by id, date (YYYY-MM-DD or MM-DD), folder name or folder path."""
    out = []
    for n in nights:
        if any(s in (n.id, n.date, n.date[5:], n.folder.name, str(n.folder)) for s in names):
            out.append(n)
    if not out:
        raise ValueError(f"none of the nights match {', '.join(names)}")
    return out


def default_folder(roots: list[Path], nights: list[Night]) -> Path:
    base = roots[0] if roots[0].is_dir() else roots[0].parent
    planet = nights[0].planet.value.lower()
    a, b = nights[0].date, nights[-1].date
    return base / "combined" / (f"{planet}-{a}" if a == b else f"{planet}-{a}_{b}")


def _sidecar_file(f: Path) -> Path | None:
    from derot.core.measure.model import sidecar_path

    p = sidecar_path(f)
    return p if p.exists() else None


def make_combined(
    nights: list[Night],
    dest: Path,
    system: LongitudeSystem,
    target_pct: float | None = None,
) -> Path:
    """Build the combined session folder (links + measurement copies + derot.toml +
    combine.json). An existing combined folder is refreshed; any other non-empty folder is
    refused."""
    from derot.core.derotate.session import _dump_toml

    if not nights:
        raise ValueError("no nights chosen")
    if dest.exists() and any(dest.iterdir()) and not _is_combined(dest):
        raise ValueError(f"{dest} is not empty and not a combined folder")
    dest.mkdir(parents=True, exist_ok=True)
    meas_dir = dest / "measurements"
    if _is_combined(dest):  # refresh: drop our links and measurement copies, keep outputs
        for p in dest.iterdir():
            if p.is_symlink():
                p.unlink()
        if meas_dir.exists():
            for p in meas_dir.glob("*.derot.json"):
                p.unlink()
    meas_dir.mkdir(exist_ok=True)
    suffixes = {conv_suffix(n.folder) for n in nights}
    exclude: list[str] = []
    for n in sorted(nights, key=lambda n: n.first.jd):
        for mi in n.images:
            for f in dict.fromkeys(x for x in (mi.raw, mi.conv, mi.path) if x is not None):
                link = dest / f.name
                if not link.exists():
                    link.symlink_to(f.resolve())
                sc = _sidecar_file(f)
                if sc is not None:
                    shutil.copy2(sc, meas_dir / sc.name)
            if not mi.selected:
                exclude.append(mi.path.stem.split("_lapl")[0])
    toml: dict[str, Any] = {
        "derotate": {
            "exclude": sorted(set(exclude)),
            "include": [],
            "min_sharpness": 0.0,  # each night was selected on its own (seeing differs)
            "drop_flagged": True,
        }
    }
    if len(suffixes) == 1 and (s := suffixes.pop()) != DEFAULT_SUFFIX:
        toml["pairing"] = {"suffix": s}
    (dest / "derot.toml").write_text(_dump_toml(toml))
    seen = np.any([n.seen for n in nights], axis=0)
    info = {
        "version": COMBINE_VERSION,
        "planet": nights[0].planet.value,
        "system": system.name,
        "target_pct": target_pct,
        "coverage_pct": round(100 * float(seen.mean()), 1),
        "span_days": _night_day(nights[-1]) - _night_day(nights[0]),
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "nights": [n.to_dict() for n in nights],
    }
    (dest / COMBINE_FILE).write_text(json.dumps(info, indent=1))
    return dest


@dataclass
class CombineRun:
    scan: Scan
    window: Window
    folder: Path | None = None
    map_paths: list[Path] = field(default_factory=list)
    sessions: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def run_combine(
    roots: list[Path],
    planet: Planet | None = None,
    system: LongitudeSystem | str | None = None,
    target_pct: float = 99.0,
    max_days: int | None = None,
    names: list[str] | None = None,
    out: Path | None = None,
    measure: bool = False,
    dry_run: bool = False,
    projections: tuple[str, ...] | None = None,
    res_deg: float = 0.25,
    progress: Progress | None = None,
    **map_kwargs: Any,
) -> CombineRun:
    """Scan, choose (``names`` or the suggestion), build the folder and map it (extra keyword
    arguments go to ``run_map``: balance, rings, annotate, ...)."""
    from derot.core.maps.build import MapOptions
    from derot.core.maps.session import PROJECTIONS, run_map

    scan = scan_nights(roots, planet, system, measure, progress)
    if not scan.nights:
        raise ValueError("no measured nights found (try --measure)")
    if names:
        chosen = pick(scan.nights, names)
        seen = np.any([n.seen for n in chosen], axis=0)
        span = _night_day(chosen[-1]) - _night_day(chosen[0])
        cov = round(100 * float(seen.mean()), 1)
        window = Window(chosen, cov, span, cov >= target_pct)
    else:
        window = suggest(scan.nights, target_pct, max_days)
    run = CombineRun(scan, window)
    if dry_run:
        return run
    dest = out or default_folder(roots, window.nights)
    run.folder = make_combined(window.nights, dest, scan.system, target_pct)
    opts = MapOptions(system=scan.system, res_deg=res_deg)
    mr = run_map([run.folder], opts, projections or PROJECTIONS, progress=progress, **map_kwargs)
    run.map_paths = mr.paths
    run.warnings = mr.warnings
    run.sessions = [p for p in mr.paths if "_sessions." in p.name]
    return run
