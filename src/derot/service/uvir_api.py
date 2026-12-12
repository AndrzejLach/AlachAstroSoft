"""Venus UV + IR in the app (V3, docs/design/venus-uvir.md): filter table, ghost before/after,
colour (compose) and the UV + IR maps.

Routes: ``POST /api/uvir/status`` (what a folder holds), ``POST /api/uvir/filters/save``
(confirm the table: derot.toml ``[filters]`` + split), ``GET /api/uvir/ghost`` (PNG: a UV
stack before and after, 1x and 4x stretch). Jobs: ``filters-classify``, ``deghost``,
``compose``; ``map`` with ``uvir: true`` (map_api)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from derot.service.api import ApiError


def _folder(body: dict[str, Any], key: str = "folder") -> Path:
    f = Path(str(body.get(key) or ""))
    if not f.is_dir():
        raise ApiError(400, f"{key}: a folder of stacks")
    return f


def status(body: dict[str, Any]) -> dict[str, Any]:
    """What the folder holds for Venus UV + IR: ``layout`` none | untagged | tagged (UV and IR
    known), the UV / IR / root folders, the filter of each stack file, whether the UV stacks are
    cleaned, and the colour images and colour maps made so far."""
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.table import guess_planet
    from derot.core.venus import filters as fl
    from derot.core.venus.compose import COMPOSE_DIR, filter_dirs
    from derot.core.venus.ghost import DEGHOST_DIR, DEGHOST_LOG
    from derot.core.venus.uvir_maps import UVIR_SUFFIX

    folder = _folder(body)
    stacks = fl.stacks_in(folder)
    is_venus = any(guess_planet(pr.primary) is Planet.VENUS for pr in stacks[:3])
    out: dict[str, Any] = {"folder": str(folder), "venus": bool(is_venus), "layout": "none"}
    dirs: tuple[Path, Path, Path] | None
    try:
        dirs = filter_dirs(folder)
    except ValueError:
        dirs = None
    if dirs is not None:
        uv_dir, ir_dir, root = dirs
        uv_base = uv_dir.parent if uv_dir.name == DEGHOST_DIR else uv_dir
        out |= {
            "layout": "tagged",
            "root": str(root),
            "uv_dir": str(uv_dir),
            "ir_dir": str(ir_dir),
            "deghosted": (uv_base / DEGHOST_DIR / DEGHOST_LOG).exists(),
        }
        files: dict[str, str] = {}
        for flt, d in (("UV", uv_base), ("IR", ir_dir)):
            for pr in fl.stacks_in(d):
                for f in (pr.raw, pr.conv):
                    if f is not None:
                        files[f.name] = flt
        out["filters"] = files
        comp = root / COMPOSE_DIR
        out["colour"] = sorted(str(p) for p in comp.glob("*_UVIR*.png")) if comp.is_dir() else []
        maps = root / "maps"
        out["maps"] = (
            sorted(str(p) for p in maps.glob(f"*{UVIR_SUFFIX}.tif")) if maps.is_dir() else []
        )
        out["uv_maps"] = _maps_in(uv_dir / "maps")
        out["ir_maps"] = _maps_in(ir_dir / "maps")
    elif is_venus:
        out["layout"] = "untagged"
        # filters already known from names or derot.toml (no ghost scoring: that is a job)
        rows = fl.classify(folder, score=False) if stacks else []
        out["filters"] = {
            f.name: r.filter
            for r in rows
            if r.filter
            for f in (r.pair.raw, r.pair.conv)
            if f is not None
        }
    return out


def _maps_in(folder: Path) -> list[str]:
    """Cylindrical map TIFFs (not polar views, ring maps or processed versions)."""
    if not folder.is_dir():
        return []
    return sorted(
        str(p)
        for p in folder.glob("*_map_*.tif")
        if not re.search(r"_(north|south|rings.*|proc(_v\d+)?|globe.*)$", p.stem)
    )


def save_filters(body: dict[str, Any]) -> dict[str, Any]:
    """``assign``: frame tag -> UV | IR | null. Writes derot.toml [filters] and splits."""
    from derot.core.venus import filters as fl

    folder = _folder(body)
    raw = body.get("assign") or {}
    if not isinstance(raw, dict) or not raw:
        raise ApiError(400, "assign: frame tag -> UV | IR | null")
    assign: dict[str, str | None] = {}
    for tag, flt in raw.items():
        v = None if flt in (None, "", "-") else str(flt).upper()
        if v is not None and v not in fl.FILTERS:
            raise ApiError(400, f"{tag}: filter {flt!r} is not one of {', '.join(fl.FILTERS)}")
        assign[str(tag)] = v
    rows = fl.classify(folder, score=False)
    unknown = set(assign) - {r.tag for r in rows}
    if unknown:
        raise ApiError(400, f"unknown stacks: {', '.join(sorted(unknown))}")
    for r in rows:
        assign.setdefault(r.tag, r.filter)
    cfg = fl.save_config(folder, assign)
    dirs = fl.split_folder(folder, rows, assign)
    return {"config": str(cfg), "dirs": {k: str(v) for k, v in dirs.items()}}


def filter_table(body: dict[str, Any]) -> dict[str, Any]:
    """The table as it stands (tags from derot.toml and the names, no ghost scoring): quick."""
    from derot.core.venus.filters import classify

    folder = _folder(body)
    names = _names(folder)
    rows = [
        {
            "tag": r.tag,
            "time": r.time.isot,
            "score": None,
            "filter": r.filter,
            "suggestion": None,
            "source": r.source,
            "files": names.get(r.tag, []),
        }
        for r in classify(folder, score=False)
    ]
    return {"folder": str(folder), "rows": rows}


def classify_job(job: Any) -> dict[str, Any]:
    from derot.core.batch.uvir import suggestion_table

    folder = _folder(job.params)
    job.progress("scoring the ghost of every stack", None)
    rows = suggestion_table(folder)
    names = _names(folder)
    for r in rows:
        r["files"] = names.get(r["tag"], [])
    return {"folder": str(folder), "rows": rows}


def _names(folder: Path) -> dict[str, list[str]]:
    from derot.core.venus import filters as fl

    out: dict[str, list[str]] = {}
    for pr in fl.stacks_in(folder):
        tag = fl.frame_tag(pr.primary)
        if tag:
            out[tag] = [f.name for f in (pr.raw, pr.conv) if f is not None]
    return out


def deghost_job(job: Any) -> dict[str, Any]:
    from derot.core.venus.ghost import deghost_folder

    folder = _folder(job.params)

    def progress(text: str) -> None:
        job.check()
        m = re.match(r"(\d+)/(\d+)", text)
        job.progress(f"ghost: {text}", int(m.group(1)) / int(m.group(2)) if m else None)

    try:
        res = deghost_folder(folder, progress=progress)
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    return {
        "folder": str(res.folder),
        "cleaned": res.cleaned,
        "stacks": len(res.fits),
        "notes": res.notes,
        "fits": {
            name: {
                "ok": f.ok,
                "amp": f.amp,
                "dx": f.dx,
                "dy": f.dy,
                "before": f.before,
                "after": f.after,
                "note": f.note,
            }
            for name, f in res.fits.items()
        },
    }


def compose_job(job: Any) -> dict[str, Any]:
    from derot.core.ephem.table import parse_step
    from derot.core.venus.compose import ComposeOptions, run_compose

    p = job.params
    folder = _folder(p)
    window, every = p.get("window"), p.get("every")
    opts = ComposeOptions(
        g_ir=float(p.get("g_ir", 0.5)),
        lum="uv" if p.get("lum_uv", True) else "none",
        source=str(p.get("source") or "proc"),
        ref=str(p.get("ref") or "mid"),
        window_min=parse_step(str(window)).sec / 60.0 if window else None,
        every_min=parse_step(str(every)).sec / 60.0 if every else None,
        rederotate=bool(p.get("rederotate", False)),
        halo_grey=not bool(p.get("colour_glow", False)),
    )

    def progress(text: str) -> None:
        job.check()
        job.progress(text, None)

    try:
        res = run_compose(folder, opts, progress)
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    pngs = [str(x.with_suffix(".png")) for x in res.outputs]
    return {
        "folder": str(res.folder),
        "outputs": [str(x) for x in res.outputs],
        "previews": [x for x in pngs if Path(x).exists()],
        "notes": res.notes,
    }


def uvir_map_job(job: Any) -> dict[str, Any]:
    from derot.core.ephem.bodies import Planet
    from derot.core.maps.build import MapOptions
    from derot.core.maps.session import parse_projections, system_for
    from derot.core.venus.uvir_maps import run_uvir_maps

    p = job.params
    folder = _folder(p)

    def progress(text: str) -> None:
        job.check()
        job.progress(text, None)

    try:
        opts = MapOptions(
            system=system_for(Planet.VENUS, str(p.get("system") or "")),
            res_deg=float(p.get("res", 0.25) or 0.25),
        )
        res = run_uvir_maps(
            folder,
            opts,
            projections=parse_projections(str(p.get("proj") or "")),
            source=str(p.get("source", "conv")),
            grid=bool(p.get("grid", True)),
            all_frames=bool(p.get("all", False)),
            annotate=bool(p.get("annotate", True)),
            progress=progress,
        )
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    run = res.colour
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
        "warnings": res.uv.warnings + res.ir.warnings,
        "uvir": log.get("uvir"),
        "filter_maps": {
            "UV": {k: str(v) for k, v in res.uv.previews.items()},
            "IR": {k: str(v) for k, v in res.ir.previews.items()},
        },
        "filter_tifs": {
            "UV": next((str(x) for x in res.uv.paths if x.suffix == ".tif"), None),
            "IR": next((str(x) for x in res.ir.paths if x.suffix == ".tif"), None),
        },
    }


def ghost_png(q: dict[str, str]) -> bytes:
    """A UV stack and its cleaned copy side by side (top 1x, bottom 4x stretch). ``path``: the
    stack (original or the deghost/ copy); the fit's numbers come from /api/uvir/ghost/table."""
    from derot.core.io.images import read_image
    from derot.core.venus.ghost import DEGHOST_DIR

    path = Path(q.get("path", ""))
    if not path.exists():
        raise ApiError(404, f"{path}: no such stack")
    if path.parent.name == DEGHOST_DIR:
        clean, orig = path, path.parent.parent / path.name
    else:
        clean, orig = path.parent / DEGHOST_DIR / path.name, path
    if not clean.exists() or not orig.exists():
        raise ApiError(409, f"{path.name}: not cleaned yet (run the ghost removal)")

    def grey(p: Path) -> np.ndarray:
        a = read_image(p).data.astype(np.float32)
        return a.mean(axis=2) if a.ndim == 3 else a

    a, b = grey(orig), grey(clean)
    sky = float(np.median(a))
    white = float(np.percentile(a, 99.9)) - sky or 1.0
    tiles = []
    for gain in (1.0, 4.0):
        row = [np.clip((x - sky) / white * gain, 0, 1) for x in (a, b)]
        tiles.append(np.hstack(row))
    img: np.ndarray = (np.vstack(tiles) * 255).astype(np.uint8)  # linear, like the stacks
    size = int(q.get("max", 0) or 0)
    if size and max(img.shape) > size:
        k = size / max(img.shape)
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    elif max(img.shape) < 600:
        k = 600 // max(img.shape) or 1
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_NEAREST)
    bgr = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    h, w = bgr.shape[:2]
    labels = ["before", "after", "before x4", "after x4"]
    for i, t in enumerate(labels):
        x, y = (i % 2) * w // 2 + 8, (i // 2) * h // 2 + 20
        cv2.putText(bgr, t, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1, cv2.LINE_AA)
    ok, png = cv2.imencode(".png", bgr)
    if not ok:
        raise ApiError(500, "could not encode the picture")
    return bytes(png)


def ghost_table(body: dict[str, Any]) -> dict[str, Any]:
    """The cleaned UV stacks of a folder with their fitted ghost (deghost.json)."""
    from derot.core.venus.compose import filter_dirs
    from derot.core.venus.ghost import DEGHOST_DIR, DEGHOST_LOG

    folder = _folder(body)
    try:
        uv = filter_dirs(folder)[0]
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    uv = uv / DEGHOST_DIR if uv.name != DEGHOST_DIR else uv
    log = uv / DEGHOST_LOG
    if not log.exists():
        return {"folder": str(uv), "stacks": []}
    data = json.loads(log.read_text()).get("stacks", {})
    rows = [{"name": k, "path": str(uv / k), **v} for k, v in sorted(data.items())]
    return {"folder": str(uv), "stacks": rows}


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "POST" and path == "/api/uvir/status":
        return status(body)
    if method == "POST" and path == "/api/uvir/filters/table":
        return filter_table(body)
    if method == "POST" and path == "/api/uvir/filters/save":
        return save_filters(body)
    if method == "POST" and path == "/api/uvir/ghost/table":
        return ghost_table(body)
    if method == "GET" and path == "/api/uvir/ghost":
        return ghost_png(q)
    return None
