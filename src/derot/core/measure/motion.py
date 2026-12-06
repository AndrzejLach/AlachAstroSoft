"""Session orientation from the planet's own rotation ("surface motion").

Two stacks taken minutes apart show the same surface turned by a known angle. With the right
orientation, the later stack reprojected to the earlier one's geometry (body-fixed coordinates,
the exact projection of derotation) lines up with it; with north 180 degrees off, the predicted
motion runs the wrong way and the match is worse. Mirroring flips the motion too, so motion alone
decides the half-turn for a given mirror state; a mirror state + half-turn pair that only flips
latitudes looks almost the same (the disc is nearly symmetric about its equator), so the mirror
state must come from elsewhere (derot.toml, the sunlit side) or is assumed unmirrored.
"""

from __future__ import annotations

import dataclasses
import math
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from derot.core.derotate.engine import default_derotation_system
from derot.core.derotate.project import body_to_pixels, frame_geometry, pixels_to_body
from derot.core.ephem.geometry import planet_geometry
from derot.core.measure.fit import rotation_from_axis
from derot.core.measure.model import Measurement

MIN_SHIFT_PX = 4.0  # surface motion at the disc centre needed for a pair to count
MAX_TURN_DEG = 60.0  # beyond this too little of the surface is seen in both stacks
MIN_MARGIN = 0.02  # correlation gain of the winning half-turn (median over pairs)


def _highpass(lum: NDArray[Any], r_px: float) -> NDArray[np.float32]:
    lum32 = np.asarray(lum, dtype=np.float32)
    blur = np.asarray(cv2.GaussianBlur(lum32, (0, 0), max(1.0, r_px / 12.0)), dtype=np.float32)
    out: NDArray[np.float32] = lum32 - blur
    return out


def _oriented(m: Measurement, mirrored: bool, half: float) -> Measurement:
    rot = rotation_from_axis(m.axis_angle_deg, mirrored, m.pole_pa_deg) + half
    return dataclasses.replace(m, mirrored=mirrored, rotation_deg=rot)


def pair_score(
    a: Measurement, la: NDArray[np.float32], b: Measurement, lb: NDArray[np.float32], system: Any
) -> float | None:
    """Correlation of stack a with stack b reprojected onto a (central disc, mu > 0.5 in both)."""
    fa, fb = frame_geometry(a, system), frame_geometry(b, system)
    h, w = la.shape
    r = a.eq_radius_px
    x0, x1 = max(0, int(a.center_x - r)), min(w, int(a.center_x + r) + 1)
    y0, y1 = max(0, int(a.center_y - r)), min(h, int(a.center_y + r) + 1)
    if x1 - x0 < 10 or y1 - y0 < 10:
        return None
    ys, xs = np.mgrid[y0:y1, x0:x1].astype(float)
    body, on, mua = pixels_to_body(fa, xs.ravel(), ys.ravel())
    px, py, mub = body_to_pixels(fb, body)
    ok = on & (mua > 0.5) & (mub > 0.5)
    if ok.sum() < 200:
        return None
    shape = xs.shape
    v = cv2.remap(
        lb,
        px.reshape(shape).astype(np.float32),
        py.reshape(shape).astype(np.float32),
        cv2.INTER_LINEAR,
    ).ravel()
    ref = la[y0:y1, x0:x1].ravel()
    c = np.corrcoef(ref[ok], v[ok])[0, 1]
    return float(c) if np.isfinite(c) else None


def _pairs(ms: list[Measurement]) -> list[tuple[int, int]]:
    """Up to five pairs, far enough apart for visible motion, close enough to overlap."""
    order = sorted(range(len(ms)), key=lambda i: ms[i].time.jd)
    planet = ms[0].target
    system = default_derotation_system(planet)
    cm = {i: planet_geometry(planet, ms[i].time).cm_deg[system.name] for i in order}
    out: list[tuple[int, int]] = []
    anchors = [
        order[k] for k in np.linspace(0, len(order) - 1, min(5, len(order))).round().astype(int)
    ]
    for i in dict.fromkeys(anchors):
        best: tuple[float, int] | None = None
        for j in order:
            turn = abs(math.remainder(cm[j] - cm[i], 360.0))
            shift = math.radians(turn) * ms[i].eq_radius_px
            if j == i or shift < MIN_SHIFT_PX or turn > MAX_TURN_DEG:
                continue
            if best is None or turn > best[0]:
                best = (turn, j)
        if best is not None and (best[1], i) not in out:
            out.append((i, best[1]))
    return out


def orientation_from_motion(
    ms: list[Measurement], lums: list[NDArray[Any]], mirrored: bool | None = None
) -> dict[str, Any] | None:
    """Half-turn (and, when ``mirrored`` is None, an assumed unmirrored state) that makes the
    surface move the way the planet turns. None when the stacks do not decide it."""
    good = [i for i, m in enumerate(ms) if (m.quality or 0) >= 0.3]
    if len(good) < 2:
        return None
    sub = [ms[i] for i in good]
    hps = [_highpass(lums[i], ms[i].eq_radius_px) for i in good]
    pairs = _pairs(sub)
    if not pairs:
        return None
    mir = bool(mirrored) if mirrored is not None else False
    system = default_derotation_system(sub[0].target)
    diffs: list[float] = []
    for i, j in pairs:
        s = []
        for half in (0.0, 180.0):
            s.append(
                pair_score(
                    _oriented(sub[i], mir, half),
                    hps[i],
                    _oriented(sub[j], mir, half),
                    hps[j],
                    system,
                )
            )
        if s[0] is not None and s[1] is not None:
            diffs.append(s[1] - s[0])
    if not diffs:
        return None
    med = float(np.median(diffs))
    agree = sum(1 for d in diffs if np.sign(d) == np.sign(med))
    if abs(med) < MIN_MARGIN or agree < 0.7 * len(diffs):
        return None
    half = 180.0 if med > 0 else 0.0
    rots = [_oriented(m, mir, half).rotation_deg for m in sub]
    ref = rots[0]
    rot = ref + float(np.median([math.remainder(r - ref, 360.0) for r in rots]))
    return {
        "mirrored": mir,
        "rotation_deg": rot,
        "source": "surface motion",
        "votes": f"{agree}/{len(diffs)} pairs",
        "margin": round(abs(med), 4),
        "mirror_assumed": mirrored is None,
    }


__all__ = ["orientation_from_motion", "pair_score"]
