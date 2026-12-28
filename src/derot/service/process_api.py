"""Process tab API: recipes, Auto, live rendering, saving.

The service keeps the opened image (float, its measurement and planet) per path, so a live
preview only sends the recipe. Rendering uses ``recipe.manual()`` - the numbers already
resolved by Auto. While a slider is dragged the client may ask
for a downscaled render (``scale`` < 1): the image and measurement are shrunk and the
pixel-sized parameters scaled with them, so it is a close (not exact) preview; the render
on release is full size and exact.
"""

from __future__ import annotations

import copy
import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from derot.service.api import ApiError

# recipe fields measured in pixels (scaled for downscaled previews)
PX_FIELDS = (
    ("background", "protect_px"),
    ("deconv", "sigma"),
    ("deconv", "psf_radius"),
    ("dering", "width_px"),
    ("local_contrast", "radius_px"),
    ("moons", "protect_px"),
    ("finish_detail", "texture_px"),
)


@dataclass
class ProcSession:
    path: Path
    img: Any
    meas: Any
    planet: Any
    small: dict[float, tuple[Any, Any]] = field(default_factory=dict)
    seen: Any = None  # a planet map: its seen pixels (the map is processed in map mode)
    radius: float | None = None  # Saturn's ring map: one Saturn radius in rows (else the map's)
    lock: threading.Lock = field(default_factory=threading.Lock)
    last: Any = None  # the last rendered result (for its histogram)
    base: Any = None  # (key, picture before the finish): finish sliders skip the rest


SESSIONS: dict[str, ProcSession] = {}


def meta() -> dict[str, Any]:
    from derot.core.postprocess.controls import (
        CHOICE_HINTS,
        CHOICES,
        CONTROL_HINTS,
        CONTROL_WHEN,
        CONTROLS,
        GROUPS,
        MACROS,
        STEP_GROUP,
        STEP_HINTS,
        TITLES,
    )
    from derot.core.postprocess.finish import FINISH_STEPS, list_presets
    from derot.core.postprocess.palette import builtin_palettes
    from derot.core.postprocess.recipe import BUILTINS, Recipe

    steps = [
        {
            "key": step,
            "title": TITLES[step],
            "hint": STEP_HINTS.get(step, ""),
            "auto": step not in FINISH_STEPS,  # the finish is set by hand only
            "group": STEP_GROUP.get(step, "Other"),
            "choices": [
                {
                    "field": f,
                    "hint": CHOICE_HINTS.get(f"{step}.{f}", ""),
                    "options": [{"value": v, "label": lab} for v, lab in opts],
                }
                for f, opts in CHOICES.get(step, {}).items()
            ],
            "controls": [
                {
                    "field": fld,
                    "index": idx,
                    "label": label,
                    "hint": CONTROL_HINTS.get(label, ""),
                    "min": lo,
                    "max": hi,
                    "step": stp,
                    "decimals": dec,
                    "parts": 2 if step == "align" else 1,
                    "when": {k: list(v) for k, v in CONTROL_WHEN.get((step, fld), {}).items()},
                }
                for fld, idx, label, lo, hi, stp, dec in ctrls
            ],
        }
        for step, ctrls in CONTROLS.items()
    ]
    palettes = [{"value": "planet", "label": "Planet's own"}, {"value": "none", "label": "None"}]
    palettes += [{"value": n, "label": f"{n.capitalize()} (NASA)"} for n in builtin_palettes()]
    palettes.append({"value": "file", "label": "Reference image…"})
    return {
        "steps": steps,
        "groups": list(GROUPS),
        "builtins": list(BUILTINS),
        "finish_steps": list(FINISH_STEPS),
        "finish_presets": list_presets(),
        "palettes": palettes,
        "recipe": Recipe().to_dict(),
        "neutral": Recipe.neutral().to_dict(),
        "macros": [
            {"key": k, "label": lab, "min": lo, "max": hi, "default": d, "hint": h}
            for k, lab, lo, hi, d, h in MACROS
        ],
    }


def files(folder: str) -> dict[str, Any]:
    from derot.core.postprocess.run import list_images

    d = Path(folder).expanduser()
    if not d.is_absolute() or not d.is_dir():
        raise ApiError(404, f"not a folder: {folder}")
    return {"folder": str(d), "files": [str(f) for f in list_images(d)]}


def open_image(path: str) -> dict[str, Any]:
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.table import guess_planet
    from derot.core.io.images import IMAGE_SUFFIXES, read_image
    from derot.core.postprocess import mapmode, ops, ringmode
    from derot.core.postprocess.recipe import DISC_ONLY_STEPS
    from derot.core.postprocess.run import _map_planet, measurement_for

    p = Path(path).expanduser()
    if not p.is_absolute() or not p.is_file() or p.suffix.lower() not in IMAGE_SUFFIXES:
        raise ApiError(404, f"not an image: {path}")
    data = read_image(p).data
    img, _ = ops.to_float(data)
    is_rings = ringmode.is_ring_map(p)
    is_map = mapmode.is_map(p)
    m = None if is_map or is_rings else measurement_for(p)
    planet = m.target if m else (_map_planet(p) if is_map else guess_planet(p))
    if is_rings:  # Saturn's ring map: map mode, every cell seen, radius in ring rows
        planet = Planet.SATURN
        SESSIONS[str(p)] = ProcSession(
            p, img, None, planet, seen=ringmode.ring_seen(data),
            radius=ringmode.ring_radius_px(p, img.shape[0]),
        )  # fmt: skip
        is_map = True
    else:
        SESSIONS[str(p)] = ProcSession(
            p, img, m, planet, seen=mapmode.seen_mask(data) if is_map else None
        )
    rect = None
    if m is not None:
        r = m.eq_radius_px * (2.5 if m.target.value == "saturn" else 1.25)
        rect = {"cx": float(m.center_x), "cy": float(m.center_y), "r": float(r)}
    return {
        "path": str(p),
        "width": int(img.shape[1]),
        "height": int(img.shape[0]),
        "planet": planet.value if planet else None,
        "measured": m is not None,
        "planet_rect": rect,
        "map": is_map,
        "rings": is_rings,
        "skip_steps": list(DISC_ONLY_STEPS) if is_map else [],
    }


def _session(path: str) -> ProcSession:
    s = SESSIONS.get(str(Path(path).expanduser()))
    if s is None:
        raise ApiError(409, f"open the image first: {path}")
    return s


def _recipe(d: Any) -> Any:
    from derot.core.postprocess.recipe import Recipe

    if not isinstance(d, dict):
        raise ApiError(400, "'recipe' must be an object")
    try:
        return Recipe.from_dict(d)
    except (TypeError, ValueError) as e:
        raise ApiError(400, f"bad recipe: {e}") from e


def builtin_recipe(name: str) -> dict[str, Any]:
    from derot.core.postprocess.recipe import builtin

    try:
        return {"recipe": builtin(name).to_dict()}
    except ValueError as e:
        raise ApiError(400, str(e)) from e


def auto(path: str | None, recipe: dict[str, Any], keep_manual: bool) -> dict[str, Any]:
    """``auto_all``: fill every auto step from the image; manual steps keep their numbers.
    Without ``keep_manual`` every step is switched to auto first (the reset defaults)."""
    from derot.core.postprocess.controls import CONTROLS
    from derot.core.postprocess.finish import FINISH_STEPS
    from derot.core.postprocess.recipe import resolve

    steps = [k for k in CONTROLS if k not in FINISH_STEPS]

    r = _recipe(recipe)
    if not path:
        return {"recipe": r.to_dict(), "facts": None, "status": ""}
    s = _session(path)
    if not keep_manual:
        for step in steps:
            getattr(r, step).auto = True
    if s.seen is not None:
        from derot.core.postprocess.mapmode import resolve_map

        resolved, facts = resolve_map(r, s.img, s.planet, s.seen, s.radius)
    else:
        resolved, facts = resolve(r, s.img, s.meas, s.planet, s.path)
    autos = {step: getattr(r, step).auto for step in steps}
    for step, a in autos.items():
        getattr(resolved, step).auto = a
    status = (
        f"Auto: S/N {facts['snr']:.0f}"
        + (f", seeing {facts['seeing_sigma_px']:.1f} px" if "seeing_sigma_px" in facts else "")
        + f"{', ' + str(facts['planet']) if facts['planet'] else ''}"
    )
    return {
        "recipe": resolved.to_dict(),
        "facts": {k: v if isinstance(v, (int, float, str)) or v is None else str(v)
                  for k, v in facts.items()},
        "status": status,
    }  # fmt: skip


def _scaled(s: ProcSession, scale: float) -> tuple[Any, Any]:
    """The image shrunk for a live preview, with its measurement (or a map's seen mask)."""
    with s.lock:
        if scale not in s.small:
            img = cv2.resize(s.img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            m: Any = None
            if s.seen is not None:
                from derot.core.postprocess.mapmode import scale_seen

                m = scale_seen(s.seen, img.shape[:2])
            if s.meas is not None:
                m = copy.deepcopy(s.meas)
                m.center_x = (m.center_x + 0.5) * scale - 0.5
                m.center_y = (m.center_y + 0.5) * scale - 0.5
                m.eq_radius_px *= scale
                m.image_size = (img.shape[1], img.shape[0])
            s.small = {scale: (np.ascontiguousarray(img, dtype=np.float32), m)}
        return s.small[scale]


def _png(a: Any) -> bytes:
    rgb8 = (np.clip(a, 0, 1) * 255).astype(np.uint8)
    bgr = rgb8[..., ::-1] if rgb8.ndim == 3 else rgb8
    ok, buf = cv2.imencode(".png", bgr, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    if not ok:
        raise ApiError(500, "PNG encoding failed")
    return bytes(buf)


def render(
    path: str,
    recipe: dict[str, Any],
    scale: float = 1.0,
    finish: bool = True,
    framed: bool = False,
) -> bytes:
    """The picture as PNG. ``finish`` False: as it was before the Finish tab's tone, detail and
    colours. ``framed``: with the finish's frame applied (else the stage draws its outline)."""
    from derot.core.postprocess.finish import FINISH_STEPS, apply_finish, apply_frame
    from derot.core.postprocess.recipe import render_base

    s = _session(path)
    manual = _recipe(recipe).manual()  # numbers are resolved; render exactly them
    frame = manual.frame
    if not finish:
        manual = manual.without_finish()
        manual.frame = frame
    img, m = s.img, s.meas
    if 0 < scale < 1:
        img, m = _scaled(s, round(scale, 3))
        for step, fld in PX_FIELDS:
            st = getattr(manual, step)
            v = getattr(st, fld)
            if v:  # 0 = "auto from the radius": keep
                setattr(st, fld, max(0.3 if fld == "sigma" else 0.5, v * scale))
        manual.align.shifts = [[v * scale for v in xy] for xy in manual.align.shifts]
    elif scale != 1:
        raise ApiError(400, "scale is in (0, 1]")
    if s.seen is not None:  # a map: m is its (scaled) seen mask
        from derot.core.postprocess.mapmode import apply_map

        rad = None if s.radius is None else s.radius * (scale if 0 < scale < 1 else 1.0)
        result = apply_map(manual, img, s.planet, s.seen if m is None else m, rad)
    else:
        rest = {k: v for k, v in manual.to_dict().items() if k not in FINISH_STEPS}
        key = json.dumps([scale, rest], sort_keys=True)
        cached = s.base
        if cached is not None and cached[0] == key:
            before = cached[1]
        else:
            before = render_base(manual, img, m, s.planet, s.path)
            s.base = (key, before)
        result = apply_finish(manual, before, m)
        if framed and frame.enabled:
            result, _, _ = apply_frame(frame, result, m, img)
    s.last = result  # for the histogram of what is on screen
    return _png(result)


def psf_preview(path: str, recipe: dict[str, Any]) -> dict[str, Any]:
    """The deconvolution PSF this recipe uses on this image (measured on the image as it is
    just before deconvolution): where it came from, its size, and a PNG of it (base64)."""
    import base64

    from derot.core.postprocess.psf import kernel_png
    from derot.core.postprocess.recipe import STEP_ORDER, _render, build_psf

    s = _session(path)
    if s.seen is not None:  # maps use the Gaussian / Moffat / file PSF only
        from derot.core.postprocess.recipe import disc_only

        dr = _recipe(recipe)
        disc_only(dr)
        k, info = build_psf(dr.deconv, s.img, None, None)
        return {"info": info.to_dict(), "png": base64.b64encode(kernel_png(k, 160)).decode()}
    r = _recipe(recipe).manual()
    for step in STEP_ORDER[STEP_ORDER.index("deconv") :]:  # the image as deconvolution sees it
        getattr(r, step).enabled = False
    before = _render(r, s.img, s.meas, s.planet, s.path)
    k, info = build_psf(_recipe(recipe).deconv, before, s.meas, s.path)
    return {"info": info.to_dict(), "png": base64.b64encode(kernel_png(k, 160)).decode()}


def frame_info(path: str, recipe: dict[str, Any]) -> dict[str, Any]:
    """The frame's outline on the source image (corners in its pixels) and the output size."""
    from derot.core.postprocess.finish import frame_geometry

    s = _session(path)
    f = _recipe(recipe).frame
    if not f.enabled or s.seen is not None:
        return {"enabled": False, "outline": [], "width": 0, "height": 0, "oriented": False}
    try:
        g = frame_geometry(f, s.img, s.meas)
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    return {
        "enabled": True,
        "outline": g.outline(),
        "width": g.width,
        "height": g.height,
        "oriented": s.meas is not None,
    }


def finish_presets(action: str, name: str, recipe: dict[str, Any]) -> dict[str, Any]:
    """Finish presets (Application Support/AlachAstroSoft/FinishPresets): ``save`` the finish
    steps of ``recipe``, ``load`` one into it, or ``remove`` one."""
    from derot.core.postprocess import finish as F

    try:
        if action == "save":
            F.save_preset(name, _recipe(recipe).to_dict())
        elif action == "remove":
            F.remove_preset(name)
        elif action == "load":
            recipe = _recipe({**recipe, **F.load_preset(name)}).to_dict()
        else:
            raise ApiError(404, f"no such action: {action}")
    except (OSError, ValueError, TypeError) as e:
        raise ApiError(400, str(e)) from e
    return {"presets": F.list_presets(), "recipe": recipe}


def histogram(path: str, which: str = "result", bins: int = 256) -> dict[str, Any]:
    """R/G/B/luminance histogram of the last rendered result, of the original image, or of the
    picture ``before`` the finish (behind the tone curve)."""
    from derot.core.postprocess import ops

    s = _session(path)
    src = s.img if which == "original" or s.last is None else s.last
    if which == "before" and s.base is not None:
        src = s.base[1]
    return ops.histogram(src, max(16, min(int(bins), 1024)))


def original(path: str) -> bytes:
    """The untouched image, stretched for viewing (the app's "Show original")."""
    s = _session(path)
    a = np.clip(s.img, 0, 1)
    a = np.clip(a / max(float(np.percentile(a, 99.8)), 1e-6), 0, 1)
    return _png(a)


def _destination(source: Path, params: dict[str, Any]) -> tuple[tuple[str, ...], Path | None]:
    """``formats`` ("tif,png" by default) and ``folder`` of a save; None = beside the image."""
    from derot.core.postprocess.run import parse_formats

    try:
        fmts = parse_formats(str(params.get("formats") or "tif,png"))
    except ValueError as e:
        raise ApiError(400, str(e)) from e
    if not params.get("save_to"):
        return fmts, None
    d = Path(str(params["save_to"])).expanduser()
    if not d.is_absolute() or not d.is_dir():
        raise ApiError(400, f"the folder to save in is not there: {d}")
    return fmts, None if d.samefile(source) else d


def save(path: str, recipe: dict[str, Any], params: dict[str, Any] | None = None) -> dict[str, Any]:
    """A new _proc version in ``params``' formats, beside the image (with its settings) or in
    the folder ``save_to`` (pictures only). Maps stay TIFFs in their maps folder."""
    from derot.core.postprocess.run import SAVE_FORMATS, process_file

    s = _session(path)
    fmts, out = _destination(s.path.parent, params or {})
    if s.seen is not None:
        out = None
    try:
        target, _, _ = process_file(
            s.path,
            _recipe(recipe).manual(),
            out,
            new_version=True,
            formats=fmts,
            pictures_only=out is not None,
        )
    except OSError as e:
        raise ApiError(400, f"could not save: {e}") from e
    more = [f.upper() for f in SAVE_FORMATS if f in fmts and f != target.suffix[1:]]
    where = f" in {out.name}" if out else ""
    status = f"Saved {target.name}{' + ' + ' + '.join(more) if more and s.seen is None else ''}"
    return {"target": str(target), "status": status + where, "beside": out is None}


def export(path: str, recipe: dict[str, Any], target: str) -> dict[str, Any]:
    """Export…: the full-size picture at ``target`` (.tif 16 bit, .png 16 bit, .jpg quality 95)."""
    from derot.core.postprocess.run import export_file

    s = _session(path)
    t = Path(target).expanduser()
    if not t.is_absolute() or not t.parent.is_dir():
        raise ApiError(400, f"not a folder: {t.parent}")
    try:
        export_file(s.path, _recipe(recipe).manual(), t)
    except (OSError, ValueError) as e:
        raise ApiError(400, str(e)) from e
    return {"target": str(t), "status": f"Exported {t.name}"}


def save_recipe(file: str, recipe: dict[str, Any]) -> dict[str, Any]:
    p = Path(file).expanduser()
    if not p.is_absolute():
        raise ApiError(400, "absolute path required")
    r = _recipe(recipe)
    r.name = p.stem
    r.save(p)
    return {"path": str(p), "recipe": r.to_dict()}


def load_recipe(file: str) -> dict[str, Any]:
    from derot.core.postprocess.recipe import Recipe

    p = Path(file).expanduser()
    if not p.is_absolute() or not p.is_file():
        raise ApiError(404, f"no recipe file {file}")
    try:
        return {"recipe": Recipe.load(p).to_dict()}
    except (ValueError, TypeError, KeyError) as e:
        raise ApiError(400, f"bad recipe file: {e}") from e


def folder_job(job: Any) -> dict[str, Any]:
    """Apply to folder: auto steps re-measure every image; manual ones use these numbers."""
    from derot.core.postprocess import mapmode, ringmode
    from derot.core.postprocess.run import list_images, process_files

    folder = Path(str(job.params.get("folder", ""))).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise ApiError(404, f"not a folder: {folder}")
    fmts, out = _destination(folder, job.params)
    if out and any(mapmode.is_map(f) or ringmode.is_ring_map(f) for f in list_images(folder)):
        out = None  # processed maps belong beside their maps (globe, simulation)
    done = process_files(
        [folder],
        _recipe(job.params.get("recipe")),
        out,
        formats=fmts,
        pictures_only=out is not None,
        overwrite=True,
        progress=job.progress,
        cancel=job.cancel,
    )
    return {
        "done": [str(p) for p in done],
        "status": f"Processed {len(done)} images in {(out or folder).name}",
    }


def animation_info(folder: str) -> dict[str, Any]:
    """How many processed images ``folder`` holds (an animation needs 2) and the
    animations made so far."""
    from derot.core.postprocess.animate import ANIMATION_DIR, ANIMATION_FORMATS, processed_frames

    d = Path(folder).expanduser()
    if not d.is_absolute() or not d.is_dir():
        raise ApiError(404, f"not a folder: {folder}")
    adir = d / ANIMATION_DIR
    anims = (
        sorted(str(f) for f in adir.iterdir() if f.suffix.lstrip(".") in ANIMATION_FORMATS)
        if adir.is_dir()
        else []
    )
    return {"folder": str(d), "frames": len(processed_frames(d)), "animations": anims}


def animate_job(job: Any) -> dict[str, Any]:
    """Animation of the processed images of a folder: formats, fps, reverse."""
    from derot.core.postprocess.animate import animate_folder

    p = job.params
    folder = Path(str(p.get("folder", ""))).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise ApiError(404, f"not a folder: {folder}")
    formats = tuple(str(f) for f in (p.get("formats") or ("gif",)))
    fps, reverse = float(p.get("fps", 8.0)), bool(p.get("reverse", False))
    try:
        frames, anims = animate_folder(folder, formats, fps, reverse, progress=job.progress)
    except ValueError as exc:
        raise ApiError(400, str(exc)) from exc
    return {
        "animations": [str(a) for a in anims],
        "frames": len(frames),
        "status": f"Animation of {len(frames)} images at {fps:g} fps"
        + (" + reversed" if reverse else "")
        + f": {', '.join(a.name for a in anims)}",
    }


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if not path.startswith("/api/process"):
        return None
    if method == "GET" and path == "/api/process/meta":
        return meta()
    if method == "GET" and path == "/api/process/files":
        return files(q["folder"])
    if method == "GET" and path == "/api/process/animation":
        return animation_info(q["folder"])
    if method == "POST" and path == "/api/process/open":
        return open_image(str(body["path"]))
    if method == "GET" and path == "/api/process/builtin":
        return builtin_recipe(q["name"])
    if method == "POST" and path == "/api/process/auto":
        return auto(body.get("path"), body.get("recipe") or {}, bool(body.get("keep_manual")))
    if method == "POST" and path == "/api/process/macros":
        from derot.core.postprocess.controls import apply_macros

        return {"recipe": apply_macros(body.get("recipe") or {}, body.get("macros") or {})}
    if method == "POST" and path == "/api/process/render":
        return render(
            str(body["path"]),
            body.get("recipe") or {},
            float(body.get("scale", 1)),
            bool(body.get("finish", True)),
            bool(body.get("framed", False)),
        )
    if method == "POST" and path == "/api/process/frame":
        return frame_info(str(body["path"]), body.get("recipe") or {})
    if method == "POST" and path.startswith("/api/process/finish/"):
        action = path.rsplit("/", 1)[1]
        return finish_presets(action, str(body.get("name") or ""), body.get("recipe") or {})
    if method == "POST" and path == "/api/process/psf":
        return psf_preview(str(body["path"]), body.get("recipe") or {})
    if method == "GET" and path == "/api/process/histogram":
        return histogram(q.get("path", ""), q.get("which", "result"), int(q.get("bins", "256")))
    if method == "GET" and path == "/api/process/original":
        return original(q["path"])
    if method == "POST" and path == "/api/process/save":
        return save(str(body["path"]), body.get("recipe") or {}, body)
    if method == "POST" and path == "/api/process/export":
        return export(str(body["path"]), body.get("recipe") or {}, str(body.get("target") or ""))
    if method == "POST" and path == "/api/process/recipe/save":
        return save_recipe(str(body["file"]), body.get("recipe") or {})
    if method == "POST" and path == "/api/process/recipe/load":
        return load_recipe(str(body["file"]))
    return None
