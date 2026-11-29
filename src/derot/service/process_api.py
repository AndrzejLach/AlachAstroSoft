"""Process tab API: recipes, Auto, live rendering, saving (as ``ui/process_tab.py``).

The service keeps the opened image (float, its measurement and planet) per path, so a live
preview only sends the recipe. Rendering uses ``recipe.manual()`` - the numbers already
resolved by Auto - exactly like the Qt tab. While a slider is dragged the client may ask
for a downscaled render (``scale`` < 1): the image and measurement are shrunk and the
pixel-sized parameters scaled with them, so it is a close (not exact) preview; the render
on release is full size and exact.
"""

from __future__ import annotations

import copy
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
    ("dering", "width_px"),
    ("local_contrast", "radius_px"),
    ("moons", "protect_px"),
)


@dataclass
class ProcSession:
    path: Path
    img: Any
    meas: Any
    planet: Any
    small: dict[float, tuple[Any, Any]] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    last: Any = None  # the last rendered result (for its histogram)


SESSIONS: dict[str, ProcSession] = {}


def meta() -> dict[str, Any]:
    from derot.core.postprocess.controls import CONTROL_HINTS, CONTROLS, STEP_HINTS, TITLES
    from derot.core.postprocess.palette import builtin_palettes
    from derot.core.postprocess.recipe import BUILTINS, Recipe

    steps = [
        {
            "key": step,
            "title": TITLES[step],
            "hint": STEP_HINTS.get(step, ""),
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
        "builtins": list(BUILTINS),
        "palettes": palettes,
        "recipe": Recipe().to_dict(),
    }


def files(folder: str) -> dict[str, Any]:
    from derot.core.io.images import IMAGE_SUFFIXES
    from derot.core.postprocess.run import PROC_SUFFIX

    d = Path(folder).expanduser()
    if not d.is_absolute() or not d.is_dir():
        raise ApiError(404, f"not a folder: {folder}")
    return {
        "folder": str(d),
        "files": [
            str(f)
            for f in sorted(d.iterdir())
            if f.suffix.lower() in IMAGE_SUFFIXES and PROC_SUFFIX not in f.stem
        ],
    }


def open_image(path: str) -> dict[str, Any]:
    from derot.core.ephem.table import guess_planet
    from derot.core.io.images import IMAGE_SUFFIXES, read_image
    from derot.core.postprocess import ops
    from derot.core.postprocess.run import measurement_for

    p = Path(path).expanduser()
    if not p.is_absolute() or not p.is_file() or p.suffix.lower() not in IMAGE_SUFFIXES:
        raise ApiError(404, f"not an image: {path}")
    img, _ = ops.to_float(read_image(p).data)
    m = measurement_for(p)
    planet = m.target if m else guess_planet(p)
    SESSIONS[str(p)] = ProcSession(p, img, m, planet)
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
    from derot.core.postprocess.recipe import resolve

    r = _recipe(recipe)
    if not path:
        return {"recipe": r.to_dict(), "facts": None, "status": ""}
    s = _session(path)
    if not keep_manual:
        for step in CONTROLS:
            getattr(r, step).auto = True
    resolved, facts = resolve(r, s.img, s.meas, s.planet)
    autos = {step: getattr(r, step).auto for step in CONTROLS}
    for step, a in autos.items():
        getattr(resolved, step).auto = a
    status = (
        f"Auto: S/N {facts['snr']:.0f}, seeing {facts['seeing_sigma_px']:.1f} px"
        f"{', ' + str(facts['planet']) if facts['planet'] else ''}"
    )
    return {
        "recipe": resolved.to_dict(),
        "facts": {k: v if isinstance(v, (int, float, str)) or v is None else str(v)
                  for k, v in facts.items()},
        "status": status,
    }  # fmt: skip


def _scaled(s: ProcSession, scale: float) -> tuple[Any, Any]:
    with s.lock:
        if scale not in s.small:
            img = cv2.resize(s.img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            m = None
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


def render(path: str, recipe: dict[str, Any], scale: float = 1.0) -> bytes:
    from derot.core.postprocess.recipe import apply

    s = _session(path)
    manual = _recipe(recipe).manual()  # numbers are resolved; render exactly them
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
    result = apply(manual, img, m, s.planet)
    s.last = result  # for the histogram of what is on screen
    return _png(result)


def histogram(path: str, which: str = "result", bins: int = 256) -> dict[str, Any]:
    """R/G/B/luminance histogram of the last rendered result (or the original image)."""
    from derot.core.postprocess import ops

    s = _session(path)
    src = s.img if which == "original" or s.last is None else s.last
    return ops.histogram(src, max(16, min(int(bins), 1024)))


def original(path: str) -> bytes:
    """The untouched image, stretched for viewing (as the Qt "Show original")."""
    s = _session(path)
    a = np.clip(s.img, 0, 1)
    a = np.clip(a / max(float(np.percentile(a, 99.8)), 1e-6), 0, 1)
    return _png(a)


def save(path: str, recipe: dict[str, Any]) -> dict[str, Any]:
    from derot.core.postprocess.run import process_file

    s = _session(path)
    target, _, _ = process_file(s.path, _recipe(recipe).manual(), png=True, new_version=True)
    return {"target": str(target), "status": f"Saved {target.name} (+ PNG and settings)"}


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
    from derot.core.postprocess.run import process_files

    folder = Path(str(job.params.get("folder", ""))).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise ApiError(404, f"not a folder: {folder}")
    done = process_files(
        [folder], _recipe(job.params.get("recipe")), png=True, overwrite=True, progress=job.progress
    )
    return {
        "done": [str(p) for p in done],
        "status": f"Processed {len(done)} images in {folder.name}",
    }


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if not path.startswith("/api/process"):
        return None
    if method == "GET" and path == "/api/process/meta":
        return meta()
    if method == "GET" and path == "/api/process/files":
        return files(q["folder"])
    if method == "POST" and path == "/api/process/open":
        return open_image(str(body["path"]))
    if method == "GET" and path == "/api/process/builtin":
        return builtin_recipe(q["name"])
    if method == "POST" and path == "/api/process/auto":
        return auto(body.get("path"), body.get("recipe") or {}, bool(body.get("keep_manual")))
    if method == "POST" and path == "/api/process/render":
        return render(str(body["path"]), body.get("recipe") or {}, float(body.get("scale", 1)))
    if method == "GET" and path == "/api/process/histogram":
        return histogram(q.get("path", ""), q.get("which", "result"), int(q.get("bins", "256")))
    if method == "GET" and path == "/api/process/original":
        return original(q["path"])
    if method == "POST" and path == "/api/process/save":
        return save(str(body["path"]), body.get("recipe") or {})
    if method == "POST" and path == "/api/process/recipe/save":
        return save_recipe(str(body["file"]), body.get("recipe") or {})
    if method == "POST" and path == "/api/process/recipe/load":
        return load_recipe(str(body["file"]))
    return None
