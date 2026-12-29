"""Simulation tab service (docs/design/simulation.md, S3).

GET  /api/simulate/files?folder=<dir>     images the tab lists (as the CLI picks), measured?
GET  /api/simulate/sources?image=<path>   measurement found (or why not), maps near the image and
                                          what "auto" picks, ring map available, planet and time
POST /api/simulate        {image, ...SimOptions}   -> image + simulation PNGs (same display levels,
                                          in the cache), outlines, facts, match, warnings, cache_key
POST /api/simulate/save   {image, ...SimOptions, compare?, out_dir?, outlines_on?, layers?}
                          -> the CLI's files (at the image's size)
POST /api/simulate/fit-offset {image, ...SimOptions} -> {offset, score, score_at_zero, flat}
POST /api/simulate/moment {planet, time, size?, orientation? (axis|sky|camera), session?, ...}
                          -> the planet at a moment with no image (Ephemeris, Simulation "Moment"):
                          sim PNG (cached like the rest), outlines, facts, the maps it could take
job  simulate             {paths | folder, source?, compare?, out_dir?, options?}  (like the CLI)

Renders go to Application Support/AlachAstroSoft/cache/simulate/, never beside the image, so opening
the tab writes nothing into a session folder (or testdata/). Key: image path + size + mtime, the
measurement, the map chosen (and its ring files) and the options; oldest entries pruned past 500 MB.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from derot.core.ephem.bodies import Planet
from derot.service.api import ApiError

# 2: lon0 outline, colour, scale; 3: reference maps follow the catalogue; 4: features;
# 5: Jupiter maps from another date drift with the GRS; 6: zoomed renders supersampled
CACHE_VERSION = 7
CACHE_LIMIT_BYTES = 500 * 1024 * 1024
# body keys that are not SimOptions
_NOT_OPTIONS = {
    "image", "compare", "out_dir", "options", "paths", "folder", "source", "outlines_on",
    "layers", "planet", "time", "size", "zoom", "orientation", "session",
}  # fmt: skip


def cache_dir() -> Path:
    from derot.core.appdirs import support_dir

    return support_dir() / "cache" / "simulate"


def _options(body: dict[str, Any]) -> Any:
    from derot.core.simulate import sim_options

    raw = dict(body.get("options") or {})
    raw.update({k: v for k, v in body.items() if k not in _NOT_OPTIONS})
    try:
        return sim_options(raw)
    except (TypeError, ValueError) as exc:
        raise ApiError(400, str(exc)) from exc


def _image(body: dict[str, Any] | dict[str, str]) -> Path:
    p = Path(str(body.get("image") or ""))
    if not p.is_file():
        raise ApiError(400, "image: an image file")
    return p


def _stamp(p: Path) -> list[Any]:
    try:
        st = p.stat()
    except OSError:
        return [str(p), None]
    return [str(p), st.st_size, st.st_mtime_ns]


def cache_key(image: Path, meas: Any, texture: Path | None, opts: Any) -> str:
    """Changes when the image, its measurement, the map (or its ring maps) or an option does."""
    from derot import __version__

    tex: list[Any] = []
    if texture is not None:
        stem = texture.name.removesuffix(".tif")
        tex = [_stamp(f) for f in sorted(texture.parent.glob(stem + "*"))]
        from derot.core.simulate.refmaps import CATALOGUE

        tex.append(_stamp(CATALOGUE))  # reference maps follow the catalogue's limits and colour
    blob = json.dumps(
        [CACHE_VERSION, __version__, _stamp(image), meas.to_json(), tex, asdict(opts)],
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


def _prune(folder: Path, keep: str) -> None:
    files = [f for f in folder.iterdir() if f.is_file()]
    total = sum(f.stat().st_size for f in files)
    if total <= CACHE_LIMIT_BYTES:
        return
    for f in sorted(files, key=lambda f: f.stat().st_mtime):
        if f.name.startswith(keep):
            continue
        total -= f.stat().st_size
        f.unlink(missing_ok=True)
        if total <= CACHE_LIMIT_BYTES:
            break


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def simulate_one(body: dict[str, Any]) -> dict[str, Any]:
    """Render (or take from the cache) one image's simulation for the tab."""
    import cv2
    import numpy as np

    from derot.core.io.images import read_image
    from derot.core.simulate import find_texture, measurement_for_image, simulate_image
    from derot.core.simulate.sheet import _json_safe, display_levels, to8

    image = _image(body)
    opts = _options(body)
    try:
        meas = measurement_for_image(image)
        choice = find_texture(image, meas, opts)
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    key = cache_key(image, meas, choice.path, opts)
    folder = cache_dir()
    meta_path = folder / f"{key}.json"
    if meta_path.exists():
        try:
            out: dict[str, Any] = json.loads(meta_path.read_text())
            if Path(out["image_png"]).exists() and Path(out["sim_png"]).exists():
                now = time.time()
                for f in (meta_path, Path(out["image_png"]), Path(out["sim_png"])):
                    os.utime(f, (now, now))  # recently used: pruned last
                return {**out, "cached": True}
        except (OSError, ValueError, KeyError):
            pass
    try:
        data = np.asarray(read_image(image).data)
        res = simulate_image(image, opts, data)
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    folder.mkdir(parents=True, exist_ok=True)
    sim = res.image
    if data.ndim == 2:
        sim = sim.mean(axis=2)
    elif sim.shape[2] == 1:
        sim = np.repeat(sim, 3, 2)
    lo, hi = display_levels(data)
    pngs = {}
    for name, a in (("image", data), ("sim", sim)):
        rgb = to8(a, lo, hi)
        ok, buf = cv2.imencode(".png", rgb[..., ::-1])
        if not ok:
            raise ApiError(500, "could not encode the PNG")
        p = folder / f"{key}_{name}.png"
        _write_atomic(p, buf.tobytes())
        pngs[name] = str(p)
    h, w = data.shape[:2]
    out = _json_safe(
        {
            "cache_key": key,
            "image": str(image),
            "image_png": pngs["image"],
            "sim_png": pngs["sim"],
            "width": w,
            "height": h,
            "outlines": res.outlines,
            "facts": res.facts,
            "match": res.facts.get("match"),
            "warnings": res.facts.get("warnings", []),
            "options": asdict(opts),
        }
    )
    _write_atomic(meta_path, json.dumps(out).encode())
    _prune(folder, key)
    return {**out, "cached": False}


def _map_entries(cands: list[Any]) -> list[dict[str, Any]]:
    from derot.core.maps.ringmap import has_rings

    return [
        {
            "path": str(c.path),
            "kind": c.kind,
            "gap_days": c.gap_days,
            "system": c.system,
            "processed": str(c.processed) if c.processed else None,
            "ring_map": has_rings(c.path),
        }
        for c in cands
    ]


def simulate_moment_api(body: dict[str, Any]) -> dict[str, Any]:
    """The planet at a moment (no image): the Ephemeris disc and the Simulation tab's Moment."""
    import cv2
    import numpy as np
    from astropy.time import Time

    from derot.core.maps.ringmap import has_rings
    from derot.core.simulate.moment import (
        MomentSpec,
        camera_measurement,
        moment_candidates,
        moment_measurement,
        moment_texture,
        simulate_moment,
    )
    from derot.core.simulate.sheet import _json_safe, display_levels, to8

    try:
        planet = Planet.parse(str(body.get("planet") or ""))
        time_ = Time(str(body.get("time") or ""), scale="utc")
        size = int(body.get("size") or 600)
        zoom = float(body.get("zoom") or 1.0)
    except (ValueError, TypeError) as exc:
        raise ApiError(400, f"planet, time (ISO UTC), size, zoom: {exc}") from exc
    orientation = str(body.get("orientation") or "axis")
    session = Path(str(body["session"])) if body.get("session") else None
    if session is not None and not session.is_dir():
        session = None
    opts = _options(body)
    try:
        like = camera_measurement(planet, session) if orientation == "camera" and session else None
        spec = MomentSpec(planet, time_, size, orientation, like, zoom)
        meas = moment_measurement(spec)
        choice = moment_texture(meas, opts, session)
    except ValueError as exc:
        raise ApiError(409 if orientation == "camera" else 400, str(exc)) from exc
    except Exception as exc:  # outside the kernels' span
        raise ApiError(400, str(exc)) from exc
    from derot import __version__

    tex: list[Any] = []
    if choice.path is not None:
        stem = choice.path.name.removesuffix(".tif")
        tex = [_stamp(f) for f in sorted(choice.path.parent.glob(stem + "*"))]
        from derot.core.simulate.refmaps import CATALOGUE

        tex.append(_stamp(CATALOGUE))
    blob = json.dumps(
        [CACHE_VERSION, __version__, "moment", meas.to_json(), tex, asdict(opts)],
        sort_keys=True,
        default=str,
    )
    key = "m" + hashlib.sha256(blob.encode()).hexdigest()[:31]
    cands = moment_candidates(meas, session)
    extra = {
        "maps": _map_entries(cands),
        "auto": {
            "path": str(choice.path) if choice.path else None,
            "kind": choice.kind,
            "reason": choice.reason,
        },
        "ring_map": bool(choice.path is not None and has_rings(choice.path)),
        "refmaps": refmaps_list(planet.value)["maps"],
    }
    folder = cache_dir()
    meta_path = folder / f"{key}.json"
    if meta_path.exists():
        try:
            out: dict[str, Any] = json.loads(meta_path.read_text())
            if Path(out["sim_png"]).exists():
                now = time.time()
                for f in (meta_path, Path(out["sim_png"])):
                    os.utime(f, (now, now))
                live = _live(meas, choice.path, opts, folder, tex, out["facts"].get("system"))
                return {**out, **_json_safe(extra), **live, "cached": True}
        except (OSError, ValueError, KeyError):
            pass
    try:
        _m, _c, res = simulate_moment(spec, opts, session)
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    folder.mkdir(parents=True, exist_ok=True)
    sim = np.asarray(res.image)
    hi = display_levels(sim)[1]  # black stays the sky's 0
    ok, buf = cv2.imencode(".png", to8(sim, 0.0, max(hi, 1e-6))[..., ::-1])
    if not ok:
        raise ApiError(500, "could not encode the PNG")
    png = folder / f"{key}_sim.png"
    _write_atomic(png, buf.tobytes())
    out = _json_safe(
        {
            "cache_key": key,
            "planet": planet.value,
            "time": str(meas.time.utc.isot),
            "orientation": orientation,
            "sim_png": str(png),
            "width": size,
            "height": size,
            "outlines": res.outlines,
            "features": res.facts.get("features", []),
            "facts": res.facts,
            "warnings": res.facts.get("warnings", []),
            "measurement": meas.to_json(),
            "options": asdict(opts),
        }
    )
    _write_atomic(meta_path, json.dumps(out).encode())
    _prune(folder, key)
    live = _live(meas, choice.path, opts, folder, tex, res.facts.get("system"))
    return {**out, **_json_safe(extra), **live, "cached": False}


def _live(
    meas: Any, tif: Path | None, opts: Any, folder: Path, tex: list[Any], system: str | None = None
) -> dict[str, Any]:
    """The app's live stand-in for the picture while zooming or dragging the time: the 3D globe
    (None without a map) and the moons' track (None for a planet without moons); with the lines
    drawn over it (axis, grid labels, orbits)."""
    from derot.core.simulate.live import live_globe, moon_track
    from derot.core.simulate.overlays import overlays

    key = (
        "h"
        + hashlib.sha256(json.dumps([CACHE_VERSION, tex], default=str).encode()).hexdigest()[:23]
    )
    try:
        globe = live_globe(meas, tif, opts, folder, key)
    except (ValueError, OSError, KeyError):
        globe = None
    try:
        track = moon_track(meas)
    except (ValueError, KeyError):
        track = None
    try:
        lines: dict[str, Any] | None = overlays(meas, system)
    except (ValueError, KeyError):
        lines = None
    return {"globe": globe, "moon_track": track, "overlays": lines}


def sources(q: dict[str, str]) -> dict[str, Any]:
    """What the tab can show for an image: nothing is rendered or written."""
    from derot.core.io.pairs import image_dims
    from derot.core.maps.ringmap import has_rings
    from derot.core.simulate import SimOptions, find_texture, map_candidates, measurement_for_image
    from derot.core.simulate.sheet import _json_safe

    image = _image(q)
    dims = image_dims(image)
    out: dict[str, Any] = {
        "image": str(image),
        "size": list(dims) if dims is not None else None,
        "measured": False,
        "error": None,
        "planet": None,
        "time": None,
        "maps": [],
        "auto": None,
        "ring_map": False,
    }
    try:
        meas = measurement_for_image(image)
    except ValueError as exc:
        out["error"] = str(exc)
        return out
    out.update(
        measured=True,
        planet=meas.target.value,
        time=str(meas.time.utc.isot),
        measurement=meas.to_json(),
    )
    cands = map_candidates(image, meas)
    out["maps"] = [
        {
            "path": str(c.path),
            "kind": c.kind,
            "gap_days": c.gap_days,
            "system": c.system,
            "processed": str(c.processed) if c.processed else None,
            "ring_map": has_rings(c.path),
        }
        for c in cands
    ]
    out["refmaps"] = refmaps_list(meas.target.value)["maps"]
    choice = find_texture(image, meas, SimOptions())
    if choice.path is not None:
        out["auto"] = {"path": str(choice.path), "kind": choice.kind, "reason": choice.reason}
        out["ring_map"] = has_rings(choice.path)
    else:
        out["auto"] = {"path": None, "kind": "none", "reason": choice.reason}
    return dict(_json_safe(out))


def files(q: dict[str, str]) -> dict[str, Any]:
    """The images of a folder the tab lists: the CLI's choice (sharpened twin of a pair,
    derotated outputs), each with whether a measurement describes it."""
    from derot.core.simulate import measurement_for_image
    from derot.core.simulate.sheet import images_to_simulate

    folder = Path(str(q.get("folder") or ""))
    if not folder.is_dir():
        raise ApiError(400, "folder: a folder of images")
    out = []
    for img in images_to_simulate([folder], str(q.get("source", "conv"))):
        try:
            measurement_for_image(img)
            measured, why = True, None
        except ValueError as exc:
            measured, why = False, str(exc)
        out.append({"path": str(img), "name": img.name, "measured": measured, "reason": why})
    return {"folder": str(folder), "files": out}


def _compare(v: Any) -> tuple[str, ...]:
    from derot.core.simulate.sheet import COMPARES

    if v in (None, ""):
        return COMPARES
    items = v.split(",") if isinstance(v, str) else list(v)
    kinds = tuple(str(x).strip().lower() for x in items if str(x).strip())
    bad = [k for k in kinds if k not in COMPARES]
    if bad:
        raise ApiError(400, f"compare is any of {', '.join(COMPARES)}, not {', '.join(bad)}")
    return kinds


def save(body: dict[str, Any]) -> dict[str, Any]:
    """Write the CLI's files for one image (`<folder>/simulated/` or ``out_dir``)."""
    from derot.core.io.images import read_image
    from derot.core.simulate import simulate_image
    from derot.core.simulate.sheet import write_simulation

    image = _image(body)
    opts = _options(body)
    kinds = _compare(body.get("compare"))
    out_dir = Path(str(body["out_dir"])) if body.get("out_dir") else None
    on, layers = _outline_choice(body)
    opts.scale = 1  # files at the image's size
    try:
        data = read_image(image).data
        res = simulate_image(image, opts, data)
        files = write_simulation(
            res, image, data, out_dir, kinds, opts, outlines_on=on, layers=layers
        )
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc
    return {"out_dir": str(files[0].parent), "files": [str(f) for f in files]}


def _outline_choice(body: dict[str, Any]) -> tuple[str, tuple[str, ...] | None]:
    on = str(body.get("outlines_on") or "none")
    raw = body.get("layers")
    if raw is not None and not isinstance(raw, list):
        raise ApiError(400, "layers: a list of outline names")
    return on, (tuple(str(x) for x in raw) if raw is not None else None)


def fit_offset(body: dict[str, Any]) -> dict[str, Any]:
    """The map longitude offset that matches the image best (a few seconds)."""
    from derot.core.simulate import fit_lon_offset

    image = _image(body)
    opts = _options(body)
    try:
        return fit_lon_offset(image, opts)
    except ValueError as exc:
        raise ApiError(409, str(exc)) from exc


def simulate_job(job: Any) -> dict[str, Any]:
    """params: paths (images and/or folders) or folder, source (conv/raw/both), compare,
    out_dir, options (SimOptions fields). Like `derot simulate`."""
    from derot.core.io.images import read_image
    from derot.core.simulate import simulate_image
    from derot.core.simulate.sheet import images_to_simulate, write_simulation

    p = job.params
    raw_paths = p.get("paths") or ([p["folder"]] if p.get("folder") else [])
    paths = [Path(str(x)) for x in raw_paths]
    missing = [str(x) for x in paths if not x.exists()]
    if not paths or missing:
        raise ApiError(
            400, "paths: images or folders" + (f" ({', '.join(missing)})" if missing else "")
        )
    source = str(p.get("source", "conv"))
    if source not in ("conv", "raw", "both"):
        raise ApiError(400, "source: conv, raw or both")
    opts = _options({"options": p.get("options") or {}})
    kinds = _compare(p.get("compare"))
    on, layers = _outline_choice(p)
    opts.scale = 1
    out_dir = Path(str(p["out_dir"])) if p.get("out_dir") else None
    images = images_to_simulate(paths, source)
    if not images:
        raise ApiError(409, "no images found")
    done: list[dict[str, Any]] = []
    skipped: list[str] = []
    for i, img in enumerate(images):
        job.check()
        job.progress(f"[{i + 1}/{len(images)}] {img.name}", i / len(images))
        try:
            data = read_image(img).data
            res = simulate_image(img, opts, data)
            files = write_simulation(
                res, img, data, out_dir, kinds, opts, outlines_on=on, layers=layers
            )
        except ValueError as exc:
            skipped.append(f"{img.name}: {exc}")
            continue
        m = res.facts.get("match")
        done.append(
            {
                "image": str(img),
                "match": m if isinstance(m, float) else None,
                "files": [str(f) for f in files],
            }
        )
    job.progress(f"{len(done)} simulated, {len(skipped)} skipped", 1.0)
    return {"done": done, "skipped": skipped, "simulated": len(done)}


def refmaps_list(planet: str | None = None) -> dict[str, Any]:
    """The reference-map catalogue (for one planet) with what is on disk."""
    from derot.core.simulate import refmaps

    want = Planet.parse(planet) if planet else None
    have = {it.log.get("refmap_id"): it for it in refmaps.installed(want)}
    out = []
    for e in refmaps.catalogue():
        if want is not None and e.planet is not want:
            continue
        it = have.pop(e.id, None)
        bad = e.problems()
        out.append(
            {
                "id": e.id,
                "planet": e.planet.value,
                "title": e.title,
                "source": e.source,
                "page": e.page,
                "credit": e.credit,
                "licence": e.licence,
                "size": e.size,
                "epoch": e.epoch,
                "available": not bad,
                "reason": "; ".join(bad),
                "installed": it is not None,
                "ok": bool(it and it.ok),
                "path": str(it.tif) if it else None,
            }
        )
    for rid, it in have.items():  # the user's own maps
        out.append(
            {
                "id": rid,
                "planet": str(it.log.get("planet", "")),
                "title": str(it.log.get("title", rid)),
                "source": str(it.log.get("source", "")),
                "page": "",
                "credit": str(it.log.get("credit", "")),
                "licence": str(it.log.get("licence", "")),
                "size": None,
                "epoch": it.log.get("mid_time"),
                "available": False,
                "reason": "added by the user",
                "installed": True,
                "ok": it.ok,
                "path": str(it.tif),
            }
        )
    return {"folder": str(refmaps.store_dir()), "maps": out}


def refmaps_fetch_job(job: Any) -> dict[str, Any]:
    """Job ``refmaps-fetch`` {id}: download, check and convert one catalogue map."""
    from derot.core.simulate import refmaps

    rid = str(job.params.get("id", ""))
    match = [e for e in refmaps.catalogue() if e.id == rid]
    if not match:
        raise ValueError(f"no reference map {rid!r} in the catalogue")
    tif = refmaps.fetch(match[0], progress=job.progress)
    job.progress("done", 1.0)
    return {"id": rid, "path": str(tif)}


def refmaps_remove(body: dict[str, Any]) -> dict[str, Any]:
    from derot.core.simulate import refmaps

    rid = str(body.get("id", ""))
    if not rid or rid == "all":
        raise ValueError("give the id of one map")
    return {"removed": [str(p) for p in refmaps.remove(rid)]}


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "GET" and path == "/api/refmaps":
        return refmaps_list(q.get("planet") or None)
    if method == "POST" and path == "/api/refmaps/remove":
        return refmaps_remove(body)
    if method == "GET" and path == "/api/simulate/files":
        return files(q)
    if method == "GET" and path == "/api/simulate/sources":
        return sources(q)
    if method == "POST" and path == "/api/simulate":
        return simulate_one(body)
    if method == "POST" and path == "/api/simulate/save":
        return save(body)
    if method == "POST" and path == "/api/simulate/fit-offset":
        return fit_offset(body)
    if method == "POST" and path == "/api/simulate/moment":
        return simulate_moment_api(body)
    return None
