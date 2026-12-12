"""Combine nights into one map (Derotate tab -> Map -> Combine nights) and sessions tables."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from derot.service.api import ApiError


def _roots(p: dict[str, Any]) -> list[Path]:
    roots = [Path(str(r)).expanduser() for r in (p.get("roots") or []) if str(r)]
    if not roots or not all(r.exists() for r in roots):
        raise ApiError(400, "roots: folders to search for nights")
    return roots


def _planet(p: dict[str, Any]) -> Any:
    from derot.core.ephem.bodies import Planet

    name = str(p.get("planet") or "").strip().lower()
    if not name or name == "auto":
        return None
    try:
        return Planet(name)
    except ValueError as exc:
        raise ApiError(400, f"unknown planet {name}") from exc


def _progress(job: Any) -> Any:
    def progress(text: str) -> None:
        job.check()
        m = re.match(r"\[(\d+)/(\d+)\]", text)
        job.progress(text, int(m.group(1)) / int(m.group(2)) if m else None)

    return progress


def scan_job(job: Any) -> dict[str, Any]:
    """params: roots, planet ("" = the only one found), system, measure, coverage (target %),
    max_days. Returns every night with its coverage and the suggested run of nights."""
    from derot.core.maps.combine import default_folder, scan_nights, suggest

    p = job.params
    roots = _roots(p)
    try:
        scan = scan_nights(
            roots,
            _planet(p),
            str(p.get("system") or "") or None,
            bool(p.get("measure", False)),
            _progress(job),
        )
        if not scan.nights:
            raise ValueError("no measured nights found (turn on Measure missing nights)")
        max_days = p.get("max_days")
        w = suggest(
            scan.nights, float(p.get("coverage", 99.0) or 99.0), int(max_days) if max_days else None
        )
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    chosen = {n.id for n in w.nights}
    return {
        "planet": scan.planet.value,
        "system": scan.system.name,
        "nights": [
            {**n.to_dict(), "suggested": n.id in chosen, "measured_stacks": len(n.images)}
            for n in scan.nights
        ],
        "suggestion": {
            "ids": [n.id for n in w.nights],
            "coverage_pct": w.coverage_pct,
            "span_days": w.span_days,
            "stacks": w.stacks,
            "reached": w.reached,
        },
        "default_out": str(default_folder(roots, w.nights)),
        "notes": scan.notes,
    }


def combine_job(job: Any) -> dict[str, Any]:
    """params: roots, planet, system, ids (chosen nights), out, coverage, proj, res, measure.
    Builds the combined folder and its map; returns what the map job returns + the folder."""
    from derot.core.maps.combine import run_combine
    from derot.core.maps.session import parse_projections

    p = job.params
    ids = [str(i) for i in (p.get("ids") or [])]
    if not ids:
        raise ApiError(400, "ids: choose at least one night")
    out = str(p.get("out") or "")
    try:
        run = run_combine(
            _roots(p),
            _planet(p),
            str(p.get("system") or "") or None,
            float(p.get("coverage", 99.0) or 99.0),
            None,
            ids,
            Path(out).expanduser() if out else None,
            bool(p.get("measure", False)),
            projections=parse_projections(str(p.get("proj") or "")),
            res_deg=float(p.get("res", 0.25) or 0.25),
            progress=_progress(job),
            annotate=bool(p.get("annotate", True)),
        )
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    files = run.map_paths
    js = next((f for f in files if f.name.endswith(".map.json")), None)
    log = json.loads(js.read_text()) if js else {}
    return {
        "folder": str(run.folder),
        "out_dir": str(js.parent) if js else None,
        "files": [str(f) for f in files],
        "map": str(js).removesuffix(".map.json") + ".tif" if js else None,
        "planet": log.get("planet"),
        "system": log.get("system"),
        "covered_pct": log.get("longitude_covered_pct"),
        "frames": len(log.get("frames", [])),
        "nights": len(run.window.nights),
        "warnings": run.warnings,
    }


def _map_log(body: dict[str, Any]) -> Path:
    from derot.core.maps.globe import find_map

    raw = Path(str(body.get("map") or body.get("folder") or "")).expanduser()
    if raw.name.endswith(".map.json") and raw.exists():
        return raw
    try:
        tif = find_map(raw, False)
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    js = tif.with_name(tif.name.removesuffix(".tif") + ".map.json")
    if not js.exists():
        raise ApiError(409, f"no map log beside {tif.name}")
    return js


def sessions(body: dict[str, Any]) -> dict[str, Any]:
    """Sessions table of a map (body: map = .tif/.map.json/folder, link = pattern or None for
    the saved one). Writes <map>_sessions.* and returns every format for the clipboard."""
    from derot.core.config import photo_link
    from derot.core.maps.sessions_table import (
        table_from_log,
        to_csv,
        to_html,
        to_markdown,
        to_text,
        write_sessions,
    )

    js = _map_log(body)
    link = body.get("link")
    pattern = photo_link() if link is None else str(link)
    files = write_sessions(js, pattern)
    t = table_from_log(json.loads(js.read_text()), pattern)
    return {
        "title": t.title,
        "text": to_text(t),
        "markdown": to_markdown(t),
        "html": to_html(t),
        "csv": to_csv(t),
        "nights": len(t.rows),
        "stacks": t.stacks,
        "files": [str(f) for f in files],
    }


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "POST" and path == "/api/map/sessions":
        return sessions(body)
    if path == "/api/gallery":
        from derot.core.config import photo_link, save_photo_link

        if method == "POST":
            try:
                save_photo_link(str(body.get("link") or ""))
            except ValueError as exc:
                raise ApiError(400, str(exc)) from exc
        if method in ("GET", "POST"):
            return {"link": photo_link()}
    return None
