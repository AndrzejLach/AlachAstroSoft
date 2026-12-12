"""Planet maps for a whole night: find the measured stacks, apply the frame selection, build the
cylindrical map and the polar views, write them to ``<night>/maps/``."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.derotate.session import (
    FrameSelection,
    MeasuredImage,
    apply_selection,
    find_measured,
    orientation_warning,
    output_name,
)
from derot.core.ephem.bodies import Planet
from derot.core.ephem.rotation import LongitudeSystem, default_systems
from derot.core.io.images import read_image
from derot.core.maps.build import (
    MapFrame,
    MapOptions,
    PlanetMap,
    build_map,
    colour_balance,
    display_white,
    grid_overlay,
    polar_view,
    to_display,
)

PROJECTIONS = ("cyl", "north", "south")
SOURCES = ("conv", "raw")


@dataclass
class MapRun:
    map: PlanetMap
    out_dir: Path
    paths: list[Path] = field(default_factory=list)  # every file written
    previews: dict[str, Path] = field(default_factory=dict)  # projection -> PNG
    warnings: list[str] = field(default_factory=list)
    frames: list[str] = field(default_factory=list)


def parse_projections(text: str | None) -> tuple[str, ...]:
    if not text:
        return PROJECTIONS
    out = tuple(x.strip().lower() for x in text.split(",") if x.strip())
    bad = [x for x in out if x not in PROJECTIONS]
    if bad or not out:
        raise ValueError(f"projections are cyl, north, south (any of them), not {text!r}")
    return out


def system_for(planet: Any, name: str | None) -> LongitudeSystem | None:
    """The planet's longitude system called ``name`` (None = the planet's default)."""
    if not name:
        return None
    match = [s for s in default_systems(planet) if s.name.upper() == name.upper()]
    if not match:
        raise ValueError(f"system {name} is not available for {planet.value}")
    return match[0]


def _load(mi: MeasuredImage, source: str) -> NDArray[Any]:
    path = (mi.conv or mi.path) if source == "conv" else (mi.raw or mi.path)
    data = read_image(path).data
    sh = mi.meas.fit.get("rgb_shift")
    if data.ndim == 3 and sh:
        from derot.core.postprocess.ops import align_stack

        data = align_stack(data, [list(map(float, s)) for s in sh])
    return data


def _to_uint16(img: NDArray[np.float32], scale: float) -> NDArray[np.uint16]:
    out: NDArray[np.uint16] = np.clip(img * scale, 0, 65535).astype(np.uint16)
    return out


def coverage_strip(m: PlanetMap, row_px: int = 10) -> NDArray[np.uint8]:
    """One bar per stack showing the longitudes it contributed, under a 30 degree scale."""
    w = len(m.lon)
    frames = m.log.get("frames", [])
    h = 18 + row_px * max(1, len(frames))
    out = np.full((h, w, 3), 24, np.uint8)
    step = 360.0 / w
    left = m.lon[0] > m.lon[-1]

    def col(lon: float) -> int:
        lv = lon % 360.0
        return round(((360.0 - lv) % 360.0 if left else lv) / step) % w

    for lv in range(0, 360, 30):
        x = col(float(lv))
        cv2.line(out, (x, 0), (x, h - 1), (60, 70, 76), 1)
        cv2.putText(
            out,
            str(lv),
            (min(x + 2, w - 24), 12),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.35,
            (180, 190, 196),
            1,
            cv2.LINE_AA,
        )
    for n, f in enumerate(frames):
        span = f.get("lon_range")
        if not span:
            continue
        y0, y1 = 18 + n * row_px + 1, 18 + (n + 1) * row_px - 2
        a, b = span
        lons = np.arange(a, b + step, step)
        xs = sorted({col(float(v)) for v in lons})
        for x in xs:
            out[y0:y1, x] = (89, 122, 255)  # astro accent "Mars rust" (BGR)
    return out


def run_map(
    paths: list[Path],
    opts: MapOptions | None = None,
    projections: tuple[str, ...] = PROJECTIONS,
    source: str = "conv",
    out_dir: Path | None = None,
    grid: bool = True,
    all_frames: bool = False,
    progress: Callable[[str], None] | None = None,
    balance: bool = True,
    rings: bool = True,
    annotate: bool = True,
) -> MapRun:
    """Map the measured stacks under ``paths`` (folders or images) and write the results.
    ``balance``: neutral colour in the PNGs (the TIFFs keep the stacks' colour). ``annotate``:
    also ``<picture>_annotated.png`` with a title, description, grid and degree labels."""
    if source not in SOURCES:
        raise ValueError(f"source is conv or raw, not {source!r}")
    opts = opts or MapOptions()
    notes: list[str] = []
    images, _missing = find_measured(paths, None, None, notes)
    if not images:
        raise ValueError("no measured stacks found (run `derot measure` first)")
    session_dir = paths[0] if paths[0].is_dir() else paths[0].parent
    sel = (
        FrameSelection(min_sharpness=0.0, drop_flagged=False)
        if all_frames
        else FrameSelection.load(session_dir)
    )
    apply_selection(images, sel)
    chosen = [mi for mi in images if mi.selected]
    warnings = [f"left out: {mi.tag} ({mi.why})" for mi in images if not mi.selected]
    if w := orientation_warning([mi.meas for mi in images if mi.selected]):
        warnings.insert(0, w)
    if not chosen:
        raise ValueError("every stack is left out by the frame selection (try --all)")
    planets = {mi.meas.target for mi in chosen}
    if len(planets) > 1:
        raise ValueError("stacks of more than one planet: map one planet at a time")
    frames: list[MapFrame] = []
    scale = 1.0
    for mi in chosen:
        data = _load(mi, source)
        if np.issubdtype(data.dtype, np.integer):
            scale = 65535.0 / float(np.iinfo(data.dtype).max)
        else:
            scale = 65535.0
        frames.append(MapFrame(data, mi.meas, mi.path.name))
    m = build_map(frames, opts, progress)
    out = out_dir or (session_dir / "maps")
    return write_map(
        m,
        [f.meas.time for f in frames],
        out,
        scale,
        projections=projections,
        grid=grid,
        balance=balance,
        annotate=annotate,
        warnings=warnings,
        frame_names=[f.name for f in frames],
        extra_log={"source": source, "pairing": notes},
        ring_frames=frames if rings else None,
        progress=progress,
    )


def write_map(
    m: PlanetMap,
    times_list: list[Time],
    out: Path,
    scale: float,
    *,
    projections: tuple[str, ...] = PROJECTIONS,
    grid: bool = True,
    balance: bool = True,
    annotate: bool = True,
    warnings: list[str] | None = None,
    frame_names: list[str] | None = None,
    extra_log: dict[str, Any] | None = None,
    ring_frames: list[MapFrame] | None = None,
    suffix: str = "",
    progress: Callable[[str], None] | None = None,
) -> MapRun:
    """Write a built map: TIFF (``image * scale`` as 16 bit), PNG, polar views, annotated
    pictures, coverage strip, ``.map.json`` and the sessions table. ``times_list``: the times
    of the stacks in it (the name's mid time, the facts line)."""
    warnings = warnings or []
    times = Time(times_list)
    mid = Time(float(np.mean(times.jd)), format="jd", scale="utc")
    planet = m.planet
    base = output_name(planet.value, mid).removesuffix("_derot.tif") + f"_map_{m.system}{suffix}"
    out.mkdir(parents=True, exist_ok=True)
    run = MapRun(m, out, warnings=warnings, frames=list(frame_names or []))
    gains = colour_balance(m) if balance else None
    white = display_white(m, gains)  # one white point for the map and its polar views
    import tifffile

    from derot.core.maps.sheet import (
        annotate_cylindrical,
        annotate_polar,
        annotated_name,
        facts_from_log,
    )

    facts = facts_from_log(
        {
            "planet": planet.value,
            "system": m.system,
            "frames": [{"time": str(t.isot)} for t in times],
            "longitude_covered_pct": m.log.get("longitude_covered_pct"),
        }
    )

    def write(
        img: NDArray[np.float32], seen: NDArray[np.bool_], stem: str, proj: str, with_grid: bool
    ) -> None:
        tif = out / f"{stem}.tif"
        data = _to_uint16(img, scale)
        tifffile.imwrite(tif, data, photometric="rgb" if data.ndim == 3 else "minisblack")
        disp = to_display(img, seen, gains=gains, white=white)
        png = out / f"{stem}.png"
        if annotate:
            ann = annotated_name(png)
            pic = (
                annotate_cylindrical(disp, m.lon, m.lat, facts, seen)
                if proj == "cyl"
                else annotate_polar(disp, planet, proj, facts, seen=seen)
            )
            cv2.imwrite(str(ann), pic)
            run.paths.append(ann)
        if with_grid:
            disp = grid_overlay(disp, m)
        cv2.imwrite(str(png), disp)
        run.paths += [tif, png]
        run.previews[proj] = png

    if "cyl" in projections:
        write(m.image, m.seen, base, "cyl", grid)
        strip = out / f"{base}_coverage.png"
        cv2.imwrite(str(strip), coverage_strip(m))
        run.paths.append(strip)
    for pole in ("north", "south"):
        if pole in projections:
            pv = polar_view(m, pole)
            seen = (pv if pv.ndim == 2 else pv.max(axis=2)) > 0
            write(pv, seen, f"{base}_{pole}", pole, False)
    ring_note = None
    if ring_frames and planet is Planet.SATURN and "cyl" in projections:
        ring_note = _write_rings(
            ring_frames, m, out / f"{base}.tif", scale, gains, white, mid, progress
        )
        run.paths += ring_note.pop("paths")
    log = dict(m.log)
    log.update(
        {
            "rings": ring_note,
            "mid_time": str(mid.isot),
            "display_balance": gains,
            "grid": grid,
            "projections": list(projections),
            "warnings": warnings,
            **(extra_log or {}),
            "files": [p.name for p in run.paths],
        }
    )
    js = out / f"{base}.map.json"
    js.write_text(json.dumps(log, indent=1, default=float))
    run.paths.append(js)
    from derot.core.maps.sessions_table import write_sessions

    run.paths += write_sessions(js)
    return run


def _write_rings(
    frames: list[MapFrame],
    m: Any,
    map_tif: Path,
    scale: float,
    gains: list[float] | None,
    white: float,
    mid: Time,
    progress: Callable[[str], None] | None,
) -> dict[str, Any]:
    """Saturn: the ring map of the same stacks, its flat pictures and log beside the map."""
    from derot.core.ephem.geometry import planet_geometry
    from derot.core.maps.globe import GlobeView, render_globe, to_bgr8
    from derot.core.maps.ringmap import build_ring_map, write_ring_products

    rm = build_ring_map(frames, progress=progress)
    from_south = planet_geometry(Planet.SATURN, mid).de_centric_deg < 0
    shown = m
    if gains is not None and m.image.ndim == 3:
        shown = PlanetMap(
            m.image * np.asarray(gains, np.float32),
            m.coverage,
            m.lon,
            m.lat,
            m.system,
            m.planet,
            m.log,
        )
    view = GlobeView(lat=-90.0 if from_south else 90.0, size=420, shading="flat")
    pole = to_bgr8(*render_globe(shown, view), 0.0, white)
    paths = write_ring_products(rm, map_tif, scale, gains, white, pole, from_south)
    return {
        "paths": paths,
        "seen_pct": rm.log["seen_pct"],
        "theta_seen_pct": rm.log["theta_seen_pct"],
        "files": [p.name for p in paths],
    }


__all__ = [
    "PROJECTIONS",
    "SOURCES",
    "MapRun",
    "coverage_strip",
    "parse_projections",
    "run_map",
    "system_for",
]
