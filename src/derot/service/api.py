"""Read-only service API: pure functions returning JSON-ready dicts (no HTTP here).

Coordinates follow the project convention (0-based, origin at the centre of the top-left
pixel). Overlay polylines are returned in *image* pixels, so a front end only has to scale
them with the preview: ``x_preview = (x + 0.5) * preview_w / image_w - 0.5``.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from derot import __version__
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.rings import saturn_rings
from derot.core.io.images import IMAGE_SUFFIXES, read_image
from derot.core.io.pairs import StackPair, conv_suffix, pair_stacks
from derot.core.measure.model import Measurement, load_sidecar, sidecar_path
from derot.core.measure.review import to_display


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def health() -> dict[str, Any]:
    return {"ok": True, "software": f"derot {__version__}", "api": 1}


def _folder(folder: str) -> Path:
    d = Path(folder).expanduser()
    if not d.is_absolute() or not d.is_dir():
        raise ApiError(404, f"not a folder: {folder}")
    return d


def _image(path: str) -> Path:
    p = Path(path).expanduser()
    if not p.is_absolute() or not p.is_file() or p.suffix.lower() not in IMAGE_SUFFIXES:
        raise ApiError(404, f"not an image: {path}")
    return p


def _pairs(d: Path) -> list[StackPair]:
    from derot.core.measure.session import is_winjupos_derotated

    found = sorted(
        f
        for f in d.iterdir()
        if f.suffix.lower() in IMAGE_SUFFIXES and not is_winjupos_derotated(f)
    )
    return pair_stacks(found, conv_suffix(d)).pairs


def _measurement(pr: StackPair) -> Measurement | None:
    for cand in (pr.measure_path, pr.raw):
        if cand is not None and sidecar_path(cand).exists():
            try:
                return load_sidecar(sidecar_path(cand))
            except (ValueError, KeyError):
                pass
    return None


def _status(m: Measurement | None) -> str:
    if m is None:
        return "unmeasured"
    if m.needs_review:
        return "review"
    return "manual" if m.method == "manual" else m.method


def session(folder: str) -> dict[str, Any]:
    """Frames of a session folder, as the Measure tab lists them (one row per stack pair)."""
    d = _folder(folder)
    frames = []
    for pr in _pairs(d):
        m = _measurement(pr)
        frames.append(
            {
                "name": pr.measure_path.name,
                "path": str(pr.measure_path),
                "raw": str(pr.raw) if pr.raw else None,
                "conv": str(pr.conv) if pr.conv else None,
                "paired": pr.paired,
                "status": _status(m),
                "quality": None if m is None else m.quality,
                "target": None if m is None else m.target.value,
                "time": None if m is None else str(m.time.utc.isot)[:19],
            }
        )
    return {"folder": str(d), "frames": frames}


def _xy(xs: Any, ys: Any) -> list[list[float]]:
    return [[round(float(x), 3), round(float(y), 3)] for x, y in zip(xs, ys, strict=True)]


def overlay(m: Measurement) -> dict[str, Any]:
    """Outline frame as polylines in image pixels: limb, equator, central meridian, rings,
    plus moon positions (scale derived from the measured radius and the ephemeris)."""
    limb = m.limb_polygon(360)
    t = np.linspace(-1, 1, 61)
    eq = m.planet_to_image(t, np.zeros_like(t))
    lat = np.linspace(-math.pi / 2, math.pi / 2, 61)
    cm = m.planet_to_image(np.zeros_like(lat), np.sin(lat) * (1 - m.apparent_flattening))
    geo = planet_geometry(m.target, m.time)
    rings = []
    if m.target is Planet.SATURN:
        rg = saturn_rings(geo)
        sb = abs(math.sin(math.radians(rg.b_earth_deg)))
        a = np.linspace(0, 2 * math.pi, 241)
        for e in rg.edges:
            if e.name in ("A outer", "B inner", "B outer"):
                xs, ys = m.planet_to_image(
                    e.semi_major_radii * np.cos(a), e.semi_major_radii * sb * np.sin(a)
                )
                rings.append({"name": e.name, "points": _xy(xs, ys)})
    moons = []
    px_per_arcsec = m.eq_radius_px / geo.eq_radius_arcsec
    try:
        from derot.core.ephem.moons import moon_positions

        _, ms = moon_positions(m.target, m.time)
        for mo in ms:
            x, y = m.sky_to_image(mo.offset.east_arcsec, mo.offset.north_arcsec, px_per_arcsec)
            moons.append({"name": mo.name, "x": round(float(x), 2), "y": round(float(y), 2)})
    except (KeyError, OSError, ValueError):  # no satellite kernel for this body/epoch
        pass
    return {
        "limb": _xy(limb[:, 0], limb[:, 1]),
        "equator": _xy(*eq),
        "meridian": _xy(*cm),
        "rings": rings,
        "moons": moons,
    }


def frame(path: str) -> dict[str, Any]:
    """Measurement + overlay geometry + key ephemeris for one frame."""
    p = _image(path)
    pr = next((q for q in _pairs(p.parent) if p in (q.raw, q.conv)), StackPair(raw=p))
    m = _measurement(pr)
    img = read_image(p)
    h, w = img.data.shape[:2]
    out: dict[str, Any] = {
        "path": str(p),
        "name": p.name,
        "width": int(w),
        "height": int(h),
        "dtype": str(img.data.dtype),
        "measurement": None,
        "overlay": None,
    }
    if m is not None:
        out["measurement"] = {
            "target": m.target.value,
            "time": str(m.time.utc.isot)[:19],
            "time_source": m.time_source,
            "center_x": m.center_x,
            "center_y": m.center_y,
            "eq_radius_px": m.eq_radius_px,
            "rotation_deg": m.rotation_deg,
            "mirrored": m.mirrored,
            "method": m.method,
            "quality": m.quality,
            "needs_review": m.needs_review,
            "ephemeris": m.ephemeris,
        }
        out["overlay"] = overlay(m)
    return out


def preview_png(path: str, max_size: int = 0) -> bytes:
    """8-bit display rendering (same stretch as the Qt UI), optionally downscaled."""
    p = _image(path)
    disp = to_display(read_image(p).data)  # BGR uint8
    if max_size and max(disp.shape[:2]) > max_size:
        s = max_size / max(disp.shape[:2])
        disp = np.asarray(
            cv2.resize(disp, None, fx=s, fy=s, interpolation=cv2.INTER_AREA), dtype=np.uint8
        )
    ok, buf = cv2.imencode(".png", disp, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    if not ok:
        raise ApiError(500, "PNG encoding failed")
    return bytes(buf)
