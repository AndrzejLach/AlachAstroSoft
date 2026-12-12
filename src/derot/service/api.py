"""Service API: pure functions returning JSON-ready dicts (no HTTP here).

Coordinates follow the project convention (0-based, origin at the centre of the top-left
pixel). Overlay polylines are in *image* pixels; a front end scales them with the preview.

Editing model: the client keeps the full sidecar dict it got (``sidecar``) as ``base`` and
sends only the outline values it changed (``edits``); the server rebuilds the
:class:`Measurement`, so all geometry stays in Python.
"""

from __future__ import annotations

import copy
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from derot import __version__
from derot.core.ephem.bodies import Planet
from derot.core.io.images import IMAGE_SUFFIXES, image_info, read_image
from derot.core.io.pairs import StackPair, conv_suffix, pair_stacks
from derot.core.measure.model import Measurement, load_sidecar, sidecar_path
from derot.core.measure.review import to_display, to_display_edges, to_display_moons
from derot.service.cache import LRU, dir_sig, file_sig

EDITABLE = ("center_x", "center_y", "eq_radius_px", "rotation_deg", "mirrored")


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def health() -> dict[str, Any]:
    return {"ok": True, "software": f"derot {__version__}", "api": 2}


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


# folder -> (signature of what the pairing read, raw-twin folders used, pairs)
PAIRS_CACHE: LRU[tuple[Any, tuple[tuple[Path, Any], ...], list[StackPair]]] = LRU(32)


def _pairs_sig(d: Path) -> Any:
    """What the pairing of ``d`` depends on: its files (stacks, derot.toml, .ims.xml) with their
    mtimes and sizes, the sibling folders (twin folders are found among them) and an explicit
    ``[pairing] raw_dir``."""
    from derot.core.io.pairs import _raw_dir_setting

    parent = d.parent
    siblings: tuple[tuple[str, int], ...] = ()
    if parent != d:
        try:
            with os.scandir(parent) as it:
                siblings = tuple(sorted((e.name, e.stat().st_mtime_ns) for e in it if e.is_dir()))
        except OSError:
            pass
    rd = _raw_dir_setting(d)
    return dir_sig(d), siblings, (str(rd), dir_sig(rd)) if rd is not None else None


def _pairs_uncached(d: Path) -> list[StackPair]:
    from derot.core.measure.session import is_winjupos_derotated

    found = sorted(
        f
        for f in d.iterdir()
        if f.suffix.lower() in IMAGE_SUFFIXES and not is_winjupos_derotated(f)
    )
    return pair_stacks(found, conv_suffix(d)).pairs


def folder_pairs(d: Path) -> list[StackPair]:
    """Stacks of a folder, paired raw + sharpened, as the Measure tab lists them. Cached until
    a file of the folder, a sibling folder or a raw-twin folder it used changes."""
    sig = _pairs_sig(d)
    hit = PAIRS_CACHE.get(str(d))
    if hit is not None:
        old_sig, twins, pairs = hit
        if old_sig == sig and all(dir_sig(t) == ts for t, ts in twins):
            return [copy.copy(p) for p in pairs]
    pairs = _pairs_uncached(d)
    twin_dirs = sorted({p.raw.parent for p in pairs if p.raw is not None and p.raw.parent != d})
    PAIRS_CACHE.put(str(d), (sig, tuple((t, dir_sig(t)) for t in twin_dirs), pairs))
    return [copy.copy(p) for p in pairs]


def pair_of(p: Path) -> StackPair:
    """The pair a file belongs to (either twin), or a single-file pair."""
    return next((q for q in folder_pairs(p.parent) if p in (q.raw, q.conv)), StackPair(raw=p))


def pair_measurement(pr: StackPair) -> Measurement | None:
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


def row(pr: StackPair, m: Measurement | None) -> dict[str, Any]:
    return {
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


def session(folder: str) -> dict[str, Any]:
    """Frames of a session folder (one row per stack pair)."""
    d = _folder(folder)
    return {"folder": str(d), "frames": [row(pr, pair_measurement(pr)) for pr in folder_pairs(d)]}


# --- overlay ----------------------------------------------------------------------------------


def _xy(xs: Any, ys: Any) -> list[list[float]]:
    return [[round(float(x), 3), round(float(y), 3)] for x, y in zip(xs, ys, strict=True)]


@lru_cache(maxsize=256)
def _epoch_geometry(target: str, isot: str) -> tuple[Any, ...]:
    """Per-epoch ephemeris bits of the overlay (cached: edits only move the outline)."""
    from astropy.time import Time

    from derot.core.ephem.geometry import planet_geometry
    from derot.core.ephem.rings import saturn_rings

    pl = Planet.parse(target)
    t = Time(isot, scale="utc")
    geo = planet_geometry(pl, t)
    rings: list[tuple[str, float, float]] = []
    if pl is Planet.SATURN:
        rg = saturn_rings(geo)
        sb = abs(math.sin(math.radians(rg.b_earth_deg)))
        rings = [
            (e.name, e.semi_major_radii, sb)
            for e in rg.edges
            if e.name in ("A outer", "B inner", "B outer")
        ]
    moons: list[tuple[str, float, float]] = []
    try:
        from derot.core.ephem.moons import moon_positions

        _, ms = moon_positions(pl, t)
        moons = [(mo.name, mo.offset.east_arcsec, mo.offset.north_arcsec) for mo in ms]
    except (KeyError, OSError, ValueError):  # no satellite kernel for this body/epoch
        pass
    return geo.eq_radius_arcsec, tuple(rings), tuple(moons)


def overlay(m: Measurement) -> dict[str, Any]:
    """Outline frame as polylines in image pixels: limb, equator, central meridian, rings,
    plus moon positions (scale derived from the measured radius and the ephemeris)."""
    limb = m.limb_polygon(360)
    t = np.linspace(-1, 1, 61)
    eq = m.planet_to_image(t, np.zeros_like(t))
    lat = np.linspace(-math.pi / 2, math.pi / 2, 61)
    cm = m.planet_to_image(np.zeros_like(lat), np.sin(lat) * (1 - m.apparent_flattening))
    eq_r_arcsec, ring_defs, moon_defs = _epoch_geometry(m.target.value, str(m.time.utc.isot))
    a = np.linspace(0, 2 * math.pi, 241)
    rings = []
    for name, semi, sb in ring_defs:
        xs, ys = m.planet_to_image(semi * np.cos(a), semi * sb * np.sin(a))
        rings.append({"name": name, "points": _xy(xs, ys)})
    px_per_arcsec = m.eq_radius_px / eq_r_arcsec
    moons = []
    for name, east, north in moon_defs:
        x, y = m.sky_to_image(east, north, px_per_arcsec)
        moons.append({"name": name, "x": round(float(x), 2), "y": round(float(y), 2)})
    return {
        "limb": _xy(limb[:, 0], limb[:, 1]),
        "equator": _xy(*eq),
        "meridian": _xy(*cm),
        "rings": rings,
        "moons": moons,
        # the outline values these polylines were computed for (lets clients transform them)
        "for": {k: getattr(m, k) for k in EDITABLE},
    }


def summary(m: Measurement) -> dict[str, Any]:
    return {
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


def measurement_payload(m: Measurement | None) -> dict[str, Any]:
    """``measurement`` (display summary), ``sidecar`` (full, to send back as ``base``) and
    ``overlay``."""
    if m is None:
        return {"measurement": None, "sidecar": None, "overlay": None}
    return {"measurement": summary(m), "sidecar": m.to_json(), "overlay": overlay(m)}


def frame(path: str) -> dict[str, Any]:
    """Measurement + overlay geometry + key ephemeris for one frame (either twin of a pair)."""
    p = _image(path)
    m = pair_measurement(pair_of(p))
    w, h, dtype = image_info(p)  # from the header: the pixels are not needed here
    return {
        "path": str(p),
        "name": p.name,
        "width": int(w),
        "height": int(h),
        "dtype": dtype,
        **measurement_payload(m),
    }


def apply_edits(base: dict[str, Any], edits: dict[str, Any] | None) -> Measurement:
    """Rebuild a measurement from its sidecar dict and apply outline edits. Any real change
    makes it a manual measurement that no longer needs review (as in the Qt editor)."""
    try:
        m = Measurement.from_json(copy.deepcopy(base))
    except (KeyError, TypeError, ValueError) as e:
        raise ApiError(400, f"bad measurement: {e}") from e
    changed = False
    for k, v in (edits or {}).items():
        if k not in EDITABLE:
            raise ApiError(400, f"not editable: {k}")
        new: Any = bool(v) if k == "mirrored" else float(v)
        if k != "mirrored" and not math.isfinite(new):
            raise ApiError(400, f"not finite: {k}")
        if k == "eq_radius_px" and new <= 0:
            raise ApiError(400, "radius must be positive")
        if new != getattr(m, k):
            setattr(m, k, new)
            changed = True
    if changed:
        m.method = "manual"
        m.needs_review = False
    return m


def outline(base: dict[str, Any], edits: dict[str, Any] | None) -> dict[str, Any]:
    """Overlay for an edited (unsaved) outline."""
    return measurement_payload(apply_edits(base, edits))


def save_measurement(
    path: str, base: dict[str, Any], edits: dict[str, Any] | None
) -> dict[str, Any]:
    """Save the (edited) measurement for the pair ``path`` belongs to: both sidecars, exactly
    like the Qt tab's Accept (``save_pair``). Returns the updated row + payload."""
    from derot.core.measure.pairing import save_pair

    p = _image(path)
    pr = pair_of(p)
    m = apply_edits(base, edits)
    m.image = pr.measure_path.name
    save_pair(m, pr)
    return {"row": row(pr, m), **measurement_payload(m)}


def autofit(path: str, hint: dict[str, Any] | None = None) -> dict[str, Any]:
    """Fit the limb of one frame (not saved), like the Qt tab's "Auto-fit this frame".
    ``hint`` may carry ``mirrored``/``rotation_deg`` from the current outline."""
    from derot.core.ephem.table import guess_planet
    from derot.core.io.timestamps import capture_time
    from derot.core.measure.fit import FitError, FitOptions, fit_limb
    from derot.core.measure.session import SessionSettings

    p = _image(path)
    pr = pair_of(p)
    f = pr.measure_path
    when = pr.primary  # time from the raw file
    pl = guess_planet(when) or guess_planet(f) or SessionSettings.load(f.parent).planet
    if pl is None:
        raise ApiError(422, "Cannot tell the planet from the file name.")
    hint = hint or {}
    opts = FitOptions(
        mirrored=bool(hint["mirrored"]) if "mirrored" in hint else None,
        rotation_deg=float(hint["rotation_deg"]) if "rotation_deg" in hint else None,
    )
    try:
        ts = capture_time(when)
        m = fit_limb(read_image(f).data, pl, ts.time, ts.source.value, opts=opts).measurement
    except FitError as e:
        raise ApiError(422, str(e)) from e
    m.image = f.name
    return measurement_payload(m)


# (path, file sig, max_size, mode, sidecar sigs) -> PNG bytes; 96 MB at most
PREVIEW_CACHE: LRU[bytes] = LRU(64, max_bytes=96 << 20, sizeof=len)


def preview_png(path: str, max_size: int = 0, moons: bool = False, edges: bool = False) -> bytes:
    """8-bit display rendering (same stretch as the Qt UI), optionally downscaled. With
    ``moons`` the faint moons are lifted off the planet (needs the pair's measurement);
    ``edges`` shows each colour channel's edges (RGB alignment check; wins over moons).
    Cached by the image's mtime and size (and, with moons, the pair's sidecars')."""
    p = _image(path)
    mode = "edges" if edges else "moons" if moons else "plain"
    pr = pair_of(p) if mode == "moons" else None
    sidecars = (
        tuple(
            (str(sp), file_sig(sp))
            for sp in (sidecar_path(c) for c in (pr.measure_path, pr.raw) if c is not None)
        )
        if pr is not None
        else ()
    )
    key = (str(p), file_sig(p), int(max_size), mode, sidecars)
    hit = PREVIEW_CACHE.get(key)
    if hit is not None:
        return hit
    png = _preview_png(p, max_size, pr, edges)
    if file_sig(p) == key[1]:  # unchanged while it was read
        PREVIEW_CACHE.drop_where(
            lambda k: isinstance(k, tuple) and k[0] == str(p) and k[1] != key[1]
        )
        PREVIEW_CACHE.put(key, png)
    return png


def _preview_png(p: Path, max_size: int, pr: StackPair | None, edges: bool) -> bytes:
    data = read_image(p).data
    m = pair_measurement(pr) if pr is not None else None
    if edges:
        disp = to_display_edges(data)
    else:
        disp = to_display_moons(data, m) if m is not None else to_display(data)  # BGR uint8
    if max_size and max(disp.shape[:2]) > max_size:
        s = max_size / max(disp.shape[:2])
        disp = np.asarray(
            cv2.resize(disp, None, fx=s, fy=s, interpolation=cv2.INTER_AREA), dtype=np.uint8
        )
    ok, buf = cv2.imencode(".png", disp, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    if not ok:
        raise ApiError(500, "PNG encoding failed")
    return bytes(buf)
