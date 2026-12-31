r"""Compare the denoise methods (wavelet, non-local means) on real nights, without a known truth.

Each night's stacks nearest the middle are split into two independent halves (A B B A ...) and
both are derotated to the same moment and scale. The planet is the same in both, the noise is
not, so half B judges what a method did to half A (and the other way round):

- noise:  scatter between the two denoised halves (fine detail, < ~2 px), 1 = not denoised
- detail: share of the real 2-8 px structure kept = cov(D(A), B) / cov(A, B)
- error:  squared error against the noise-free image, in units of the undenoised one
          (E|D(A)-B|^2 minus B's own noise); below 1 = better than not denoising

Differences between the halves that are not noise (seeing, residual alignment) count as noise for
every method alike. Measured right after the denoise step and after the complete Auto recipe
(resolved once per night; only the denoise method and strength change).

    uv run python scripts/compare_denoise.py out/denoise/pictures \
        name=stacks:sidecars[:raw|conv] ...
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from derot.core.derotate.engine import DerotateOptions
from derot.core.derotate.session import (
    FrameSelection,
    apply_selection,
    choose_frames,
    derotate_outputs,
    find_measured,
    one_size,
)
from derot.core.postprocess import ops
from derot.core.postprocess.recipe import Recipe, apply, resolve

STRENGTHS = (0.4, 0.7, 1.0, 1.5, 2.0, 3.0)


def blur(a: Any, s: float) -> Any:
    return cv2.GaussianBlur(a, (0, 0), s)


def halves(stacks: Path, sidecars: Path, kind: str, per_half: int) -> dict[str, Any]:
    imgs, _ = find_measured([stacks], sidecars)
    sel = FrameSelection.load(stacks)
    apply_selection(imgs, sel)
    if sum(i.selected for i in imgs) < 2 * per_half:  # mostly flagged night: sharpness only
        sel.drop_flagged = False
        apply_selection(imgs, sel)
    ok = [i for i in imgs if i.selected]
    size = max(
        {i.meas.image_size for i in ok}, key=lambda s: sum(i.meas.image_size == s for i in ok)
    )
    ok = [i for i in ok if i.meas.image_size == size]
    mid = ok[len(ok) // 2].meas.time
    n = min(per_half, len(ok) // 2)
    chosen = choose_frames(ok, mid, count=2 * n)
    epoch = chosen[0].meas.time + (chosen[-1].meas.time - chosen[0].meas.time) / 2
    sides: tuple[list[Any], list[Any]] = ([], [])
    for k, mi in enumerate(chosen):
        sides[(0, 1, 1, 0)[k % 4]].append(mi)
    if len(sides[0]) != len(sides[1]):  # 2 or 6 frames: A B B A A B
        sides = ([c for c in chosen[::2]], [c for c in chosen[1::2]])
    ref = sides[0][0].meas
    scale = 2 * ref.eq_radius_px / ref.ephemeris["eq_diameter_arcsec"]
    out = []
    for side in sides:
        opts = one_size(DerotateOptions(scale_px_per_arcsec=scale), imgs)
        key = "raw" if kind == "raw" else "preview"
        d = derotate_outputs(side, epoch, opts, (key,))
        res = d.results.get(key) or next(iter(d.results.values()))
        out.append((np.clip(res.image / 65535.0, 0, 1).astype(np.float32), res.measurement))
    span = (chosen[-1].meas.time - chosen[0].meas.time).sec / 60
    return {"a": out[0][0], "b": out[1][0], "m": out[0][1], "n": n, "span": span}


def fourier_shift(img: Any, dx: float, dy: float) -> Any:
    """Move the image by (dx, dy) px without softening it (its noise stays as it was)."""
    h, w = img.shape[:2]
    ky, kx = np.fft.fftfreq(h)[:, None], np.fft.rfftfreq(w)[None, :]
    phase = np.exp(-2j * np.pi * (kx * dx + ky * dy))
    planes = img if img.ndim == 3 else img[..., None]
    out = [
        np.fft.irfft2(np.fft.rfft2(planes[..., c]) * phase, s=(h, w))
        for c in range(planes.shape[2])
    ]
    res = np.clip(np.stack(out, axis=-1), 0, 1).astype(np.float32)
    return res if img.ndim == 3 else res[..., 0]


def scores(da: Any, db: Any, a: Any, b: Any, sel: Any) -> dict[str, float]:
    """See the module docstring; all inputs are brightness images."""

    def cov(x: Any, y: Any) -> float:
        x, y = x[sel], y[sel]
        return float(np.mean((x - x.mean()) * (y - y.mean())))

    def fine(x: Any) -> Any:
        return x - blur(x, 1.0)

    def mid(x: Any) -> Any:
        return blur(x, 1.0) - blur(x, 4.0)

    def sharp(x: Any) -> Any:  # everything but the slow brightness differences of the halves
        return x - blur(x, 8.0)

    noise = np.sqrt(cov(fine(da - db), fine(da - db)) / cov(fine(a - b), fine(a - b)))
    detail = (cov(mid(da), mid(b)) + cov(mid(db), mid(a))) / (2 * cov(mid(a), mid(b)))
    base = cov(sharp(a - b), sharp(a - b)) / 2
    mse = (cov(sharp(da - b), sharp(da - b)) + cov(sharp(db - a), sharp(db - a))) / 2
    return {"noise": float(noise), "detail": float(detail), "error": float((mse - base) / base)}


def variant(auto: Recipe, method: str, strength: float) -> Recipe:
    r = Recipe.from_dict(auto.to_dict())
    r.denoise.method, r.denoise.strength = method, strength
    r.denoise.enabled = method != "none"
    return r


def crop(img: Any, m: Any, half: int) -> Any:
    x, y = round(m.center_x), round(m.center_y)
    return img[max(0, y - half) : y + half, max(0, x - half) : x + half]


def sheet(tiles: list[tuple[str, Any]], out: Path, zoom: int) -> None:
    cells = []
    for name, img in tiles:
        big = cv2.resize(img, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_NEAREST)
        cell = np.asarray(np.clip(big, 0, 1) * 255, np.uint8)
        if cell.ndim == 2:
            cell = np.dstack([cell] * 3)
        cell = cv2.copyMakeBorder(cell, 30, 0, 0, 6, cv2.BORDER_CONSTANT, value=(24, 21, 18))
        cv2.putText(cell, name, (6, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (236, 234, 231), 1,
                    cv2.LINE_AA)  # fmt: skip
        cells.append(cell)
    out.parent.mkdir(parents=True, exist_ok=True)
    row = np.hstack(cells)
    cv2.imwrite(str(out), row[..., ::-1])


def night(job: tuple[str, Path, Path, str, int, Path]) -> dict[str, Any]:
    cv2.setNumThreads(2)
    name, stacks, sidecars, kind, per_half, out = job
    h = halves(stacks, sidecars, kind, per_half)
    a, b, m = h["a"], h["b"], h["m"]
    auto, facts = resolve(Recipe(), a, m, m.target)
    auto = auto.manual()
    sel = ops.planet_mask(a, m, inner=True, fade_px=6) > 0.95
    pm = ops.planet_mask(a, m)
    shift = ops.ls_shift(ops.luminance(a), ops.luminance(b), pm)
    if shift is not None:  # else a misplaced half would count as noise and reward blurring
        b = fourier_shift(b, -shift[0], -shift[1])
    left = ops.ls_shift(ops.luminance(a), ops.luminance(b), pm)

    def only(r: Recipe) -> Recipe:  # the denoise step alone
        n = Recipe.neutral()
        n.denoise = r.denoise
        return n

    def lum(x: Any) -> Any:
        return ops.luminance_of(x) if x.ndim == 3 else x

    def run(r: Recipe, x: Any) -> Any:
        return apply(r, x, m, m.target)

    raw = variant(auto, "none", 0)
    pa, pb = run(raw, a), run(raw, b)
    rows = []
    pictures: dict[tuple[str, float], Any] = {}
    autos = {}  # what Auto picks for each method
    for method in ("wavelet", "nlm"):
        rec = Recipe()
        rec.denoise.method = method
        autos[method] = round(resolve(rec, a, m, m.target)[0].denoise.strength, 2)
    for method in ("wavelet", "nlm"):
        for s in sorted({*STRENGTHS, autos[method]}):
            r = variant(auto, method, s)
            da, db = run(only(r), a), run(only(r), b)
            fa, fb = run(r, a), run(r, b)
            pictures[method, s] = fa
            rows.append({
                "night": name, "method": method, "strength": s, "auto": s == autos[method],
                "step": scores(lum(da), lum(db), lum(a), lum(b), sel),
                "final": scores(lum(fa), lum(fb), lum(pa), lum(pb), sel),
            })  # fmt: skip
    half = int(min(m.eq_radius_px * (1.0 if m.target.value != "saturn" else 1.15), 130))
    zoom = max(2, round(480 / (2 * half)))
    tiles = [
        ("No denoise", pa),
        (f"Wavelet {autos['wavelet']:g}", pictures["wavelet", autos["wavelet"]]),
        (f"Non-local means {autos['nlm']:g} (Auto)", pictures["nlm", autos["nlm"]]),
        ("Non-local means 1.5", pictures["nlm", 1.5]),
    ]
    sheet([(t, crop(x, m, half)) for t, x in tiles], out / f"{name}.png", zoom)
    return {"night": name, "per_half": h["n"], "span_min": round(h["span"], 1), "kind": kind,
            "snr": facts.get("snr"), "auto": autos, "chroma": auto.denoise.chroma,
            "radius_px": round(m.eq_radius_px, 1), "shift": shift, "left": left,
            "rows": rows}  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("nights", nargs="+", help="name=stacks:sidecars[:raw]")
    ap.add_argument("--per-half", type=int, default=4)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    jobs = []
    for text in args.nights:
        name, rest = text.split("=", 1)
        parts = rest.split(":")
        kind = parts[2] if len(parts) > 2 else "conv"
        jobs.append((name, Path(parts[0]), Path(parts[1]), kind, args.per_half, args.out))
    args.out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(args.workers) as pool:
        results = list(pool.map(night, jobs))
    (args.out / "results.json").write_text(json.dumps(results, indent=1))
    for r in results:
        sh = "-" if r["shift"] is None else f"{np.hypot(*r['shift']):.2f}"
        print(f"\n{r['night']} ({r['kind']}): 2 x {r['per_half']} stacks, {r['span_min']} min, "
              f"R {r['radius_px']} px, halves {sh} px apart, S/N {r['snr']:.0f}, "
              f"Auto {r['auto']}, colour {r['chroma']}")  # fmt: skip
        for row in r["rows"]:
            a, b = row["step"], row["final"]
            print(f"  {row['method']:8}{row['strength']:5g}{'*' if row['auto'] else ' '}"
                  f"  step noise {a['noise']:.2f} detail {a['detail']:.3f} error {a['error']:.3f}"
                  f"  final noise {b['noise']:.2f} detail {b['detail']:.3f}"
                  f" error {b['error']:.3f}")  # fmt: skip


if __name__ == "__main__":
    main()
