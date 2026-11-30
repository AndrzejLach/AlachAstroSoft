"""Compare our stacks with AutoStakkert!3's stacks of the same captures (Phase 6 validation).

    uv run python scripts/compare_stacks.py <our stack.tif> <AS!3 stack.tif> \
        [--out out/compare/x.png]

Registers AS!3's stack onto ours (phase correlation on the brightness), reports the offset, the
app's sharpness score of both (core/analysis/metrics, quick disc) and the limb-profile width, and
writes a side-by-side crop (same stretch: each scaled to its planet's 99.9th percentile).
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np
import tifffile

from derot.core.analysis.metrics import quick_disc, sharpness_parts
from derot.core.ephem.table import guess_planet
from derot.core.stack.stack import luminance, phase_shift, planet_mask


def _norm(a: np.ndarray) -> np.ndarray:
    lum = luminance(a)
    m = planet_mask(lum)
    top = float(np.percentile(lum[m], 99.9)) if m.any() else float(lum.max())
    return np.clip(a.astype(np.float32) / max(top, 1e-9), 0, 1.2)


def compare(ours_p: Path, theirs_p: Path, out: Path | None = None) -> dict[str, float]:
    ours, theirs = tifffile.imread(ours_p), tifffile.imread(theirs_p)
    a, b = _norm(ours), _norm(theirs)
    h, w = a.shape[:2]
    # put both on the same canvas (centre crop / pad AS!3's to ours), then register
    hb, wb = b.shape[:2]
    y0, x0 = (hb - h) // 2, (wb - w) // 2
    if y0 >= 0 and x0 >= 0:
        b = b[y0 : y0 + h, x0 : x0 + w]
    else:
        pad = np.zeros_like(a)
        pad[-y0 : -y0 + hb, -x0 : -x0 + wb] = b
        b = pad
    win = np.asarray(cv2.createHanningWindow((w, h), cv2.CV_32F), np.float32)
    dx, dy, _ = phase_shift(luminance(a), luminance(b), win)
    m = np.float32([[1, 0, -dx], [0, 1, -dy]])
    b = cv2.warpAffine(b, m, (w, h), flags=cv2.INTER_CUBIC)
    planet = guess_planet(ours_p)
    res = {"offset_x": dx, "offset_y": dy}
    for name, img in (("ours", a), ("as3", b)):
        d = quick_disc(img, planet)
        det, limb = sharpness_parts(img, d)
        res[f"{name}_sharpness"] = float(np.sqrt(det * limb))
        res[f"{name}_detail"], res[f"{name}_limb"] = det, limb
    if out is not None:
        lum = luminance(a)
        ys, xs = np.nonzero(planet_mask(lum))
        cy, cx = int(ys.mean()), int(xs.mean())
        r = int(0.6 * max(xs.max() - xs.min(), ys.max() - ys.min()))
        tiles = []
        for name, img in (("ours", a), ("AS!3", b)):
            t = (np.clip(img, 0, 1) * 255).astype(np.uint8)[
                max(0, cy - r) : cy + r, max(0, cx - r) : cx + r
            ]
            t = t[..., ::-1] if t.ndim == 3 else t
            t = cv2.resize(t, None, fx=2, fy=2, interpolation=cv2.INTER_LANCZOS4).copy()
            cv2.putText(t, name, (8, 24), 0, 0.7, (255, 255, 255), 2)
            tiles.append(t)
        gap = np.zeros((tiles[0].shape[0], 6, *tiles[0].shape[2:]), np.uint8)
        out.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out), np.hstack([tiles[0], gap, tiles[1]]))
    return res


if __name__ == "__main__":
    args = sys.argv[1:]
    out = None
    if "--out" in args:
        i = args.index("--out")
        out = Path(args[i + 1])
        args = args[:i] + args[i + 2 :]
    r = compare(Path(args[0]), Path(args[1]), out)
    print({k: round(v, 4) for k, v in r.items()})
