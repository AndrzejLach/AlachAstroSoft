"""Map job for the Derotate tab: a night's measured stacks -> cylindrical map + polar views."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from derot.service.api import ApiError


def map_job(job: Any) -> dict[str, Any]:
    """params: folder, system (I/II/III or ""), proj ("cyl,north,south"), res (deg),
    source (conv/raw), grid (bool), all (bool)."""
    from derot.core.derotate.session import find_measured
    from derot.core.maps.build import MapOptions
    from derot.core.maps.session import parse_projections, run_map, system_for

    p = job.params
    if p.get("uvir"):  # Venus UV + IR: the filter maps and the colour map mixed from them
        from derot.service.uvir_api import uvir_map_job

        return uvir_map_job(job)
    folder = Path(str(p.get("folder") or ""))
    if not folder.is_dir():
        raise ApiError(400, "folder: a night folder with measured stacks")

    def progress(text: str) -> None:
        job.check()
        m = re.match(r"\[(\d+)/(\d+)\]", text)
        job.progress(text, int(m.group(1)) / int(m.group(2)) if m else None)

    try:
        projections = parse_projections(str(p.get("proj") or ""))
        images, _ = find_measured([folder], None, None, [])
        system = system_for(images[0].meas.target, str(p.get("system") or "")) if images else None
        opts = MapOptions(system=system, res_deg=float(p.get("res", 0.25) or 0.25))
        run = run_map(
            [folder],
            opts,
            projections,
            str(p.get("source", "conv")),
            grid=bool(p.get("grid", True)),
            all_frames=bool(p.get("all", False)),
            progress=progress,
            balance=bool(p.get("balance", True)),
            rings=bool(p.get("rings", True)),
            annotate=bool(p.get("annotate", True)),
        )
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    log = run.map.log
    return {
        "out_dir": str(run.out_dir),
        "files": [str(x) for x in run.paths],
        "previews": {k: str(v) for k, v in run.previews.items()},
        "coverage": next((str(x) for x in run.paths if x.name.endswith("_coverage.png")), None),
        "system": log["system"],
        "planet": log["planet"],
        "covered_pct": log["longitude_covered_pct"],
        "frames": len(run.frames),
        "warnings": run.warnings,
    }


def globe_job(job: Any) -> dict[str, Any]:
    """params: map (a map .tif) or folder, size, shading, lat ("de" or degrees), cm, axis,
    turn (full/seen/none), frames, fps, formats ("webp,mp4"), webp_quality (1-100 or "lossless",
    default 90), margin (empty space each side, fraction of the width, default 0.12)."""
    from derot.core.maps.globe import GlobeView, find_map, make_globe, webp_quality

    p = job.params
    try:
        tif = find_map(
            Path(str(p.get("map") or p.get("folder") or "")), bool(p.get("processed", True))
        )
        lat = p.get("lat", "de")
        turn = str(p.get("turn", "seen"))

        def progress(text: str) -> None:
            job.check()
            m = re.match(r"\[(\d+)/(\d+)\]", text)
            job.progress(text, int(m.group(1)) / int(m.group(2)) if m else None)

        run = make_globe(
            tif,
            GlobeView(
                size=int(p.get("size", 600)),
                shading=str(p.get("shading", "limb")),
                axis_deg=float(p.get("axis", 0.0) or 0.0),
                margin=float(p.get("margin", 0.12)),
            ),
            lat="de" if lat in (None, "", "de") else float(lat),
            cm=None if p.get("cm") in (None, "") else float(p["cm"]),
            turn=None if turn == "none" else turn,
            frames=int(p.get("frames", 72)),
            fps=float(p.get("fps", 24)),
            formats=tuple(x.strip() for x in str(p.get("formats", "webp")).split(",") if x.strip()),
            progress=progress,
            balance=bool(p.get("balance", True)),
            rings=_rings_param(p.get("rings", "auto")),
            processed_rings=bool(p.get("processed", True)),
            webp_quality=webp_quality(p.get("webp_quality", 90)),
        )
    except (ValueError, OSError) as exc:
        raise ApiError(409, str(exc)) from exc
    return {
        "still": str(run.still),
        "animations": [str(x) for x in run.animations],
        "map": str(tif),
    }


def _rings_param(v: Any) -> str:
    """The app sends a switch (true/false) or "auto"/"on"/"off"."""
    if isinstance(v, bool):
        return "on" if v else "off"
    return str(v or "auto")


def map_previews(tif: Path, processed: bool | None = None) -> dict[str, str]:
    """The PNGs of a map (original or processed): cylindrical, the polar views it has, and for
    Saturn the flat ring map (strip) and the rings' plan view: the newest processed ring map's
    when ``processed`` (default: when ``tif`` is a processed map), else the original's."""
    from derot.core.maps.ringmap import ring_files
    from derot.core.postprocess.mapmode import original_map
    from derot.core.postprocess.ringmode import newest_processed_rings, processed_ring_pictures

    stem = tif.name.removesuffix(".tif")
    out = {"cyl": tif.with_suffix(".png")}
    for pole in ("north", "south"):
        out[pole] = tif.with_name(f"{stem}_{pole}.png")
    rf = ring_files(tif)
    out["rings"] = rf["strip"]
    out["rings_plan"] = rf["plan"]
    proc = tif != original_map(tif) if processed is None else processed
    pr = newest_processed_rings(tif) if proc else None
    if pr is not None:
        pics = processed_ring_pictures(pr)
        if pics["strip"].exists():
            out["rings"] = pics["strip"]
        if pics["plan"].exists():
            out["rings_plan"] = pics["plan"]
    return {k: str(v) for k, v in out.items() if v.exists()}


def _rings_tif(tif: Path) -> str | None:
    """The original ring map TIFF of a map (to open in the Process tab), if it has one."""
    from derot.core.maps.ringmap import has_rings, ring_files

    return str(ring_files(tif)["filled"]) if has_rings(tif) else None


def globe_info(body: dict[str, Any]) -> dict[str, Any]:
    """The 3D view's inputs: texture (written beside the map), the night's tilt and CM, k.
    ``processed`` (default true): the map's newest processed version when there is one."""
    from derot.core.ephem.bodies import PLANETS
    from derot.core.maps.globe import context_for, find_map, load_map, ring_texture, texture
    from derot.core.maps.ringmap import R_INNER, R_OUTER, RING_EXTENT, load_rings
    from derot.core.postprocess.mapmode import newest_processed, original_map
    from derot.core.postprocess.ringmode import newest_processed_rings

    try:
        tif = find_map(
            Path(str(body.get("map") or body.get("folder") or "")),
            bool(body.get("processed", True)),
        )
        orig = original_map(tif)
        m = load_map(tif)
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    ctx = context_for(m)
    data = PLANETS[m.planet]
    balance = bool(body.get("balance", True))
    want = bool(body.get("processed", True))
    rings = None
    rtex = ring_texture(tif, balance=balance, processed=want)
    if rtex is not None:
        rt = load_rings(tif)
        rings = {
            "texture": str(rtex),
            "r_min": float(rt.log["r_min"]),
            "r_max": float(rt.log["r_max"]),
            "inner": R_INNER,
            "outer": R_OUTER,
            "extent": RING_EXTENT,
        }
    return {
        "rings": rings,
        "map": str(tif),
        "original": str(orig),
        "processed": tif != orig,
        "has_processed": (
            newest_processed(orig) is not None or newest_processed_rings(orig) is not None
        ),
        "previews": map_previews(tif, want),
        "rings_tif": _rings_tif(orig),
        "texture": str(texture(tif, balance=balance)),
        "planet": m.planet.value,
        "system": m.system,
        "lon_increasing": m.log.get("lon_increasing", "left"),
        "lat_top": float(m.lat[0] + (m.lat[0] - m.lat[1]) / 2),
        "east_positive": data.east_positive,
        "flattening": 1.0 - data.polar_radius_km / data.equatorial_radius_km,
        "de": ctx.de,
        "cm": ctx.cm,
        "pole_pa": ctx.pole_pa,
        "cm_rate": ctx.cm_rate,
    }


def map_versions(body: dict[str, Any]) -> dict[str, Any]:
    """Which map the Derotate tab shows: the original or its newest processed version (from the
    Process tab), and that map's PNGs. Cheap: nothing is rendered."""
    from derot.core.maps.globe import find_map
    from derot.core.postprocess.mapmode import newest_processed, original_map
    from derot.core.postprocess.ringmode import newest_processed_rings

    want = bool(body.get("processed", True))
    try:
        tif = find_map(Path(str(body.get("map") or body.get("folder") or "")), want)
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    orig = original_map(tif)
    return {
        "map": str(tif),
        "original": str(orig),
        "processed": tif != orig,
        "has_processed": (
            newest_processed(orig) is not None or newest_processed_rings(orig) is not None
        ),
        "previews": map_previews(tif, want),
        "rings_tif": _rings_tif(orig),
    }


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "POST" and path == "/api/globe/info":
        return globe_info(body)
    if method == "POST" and path == "/api/map/versions":
        return map_versions(body)
    return None
