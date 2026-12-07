"""Phase 6b - frame quality grading (what AutoStakkert!3's analysis does) and frame selection.

Frame score - the same family as the app's stack sharpness (core/analysis/metrics.py), measured
on each frame's own planet region (frames have no fitted disc):

- detail = sqrt(var(L[inner]) - var(L[sky])) / brightness, where L is the Laplacian of the
  brightness smoothed with sigma = noise_robust / 4 px (``lapl<k>``; AS!3 names its "Laplace,
  noise robust k" setting the same way), inner = the planet region shrunk by 3 px (no limb),
  sky = 8+ px outside it (the noise floor is removed, so noise does not count as detail);
- edge = the 90th percentile of the gradient magnitude in a 2-px band along the planet's edge,
  divided by the brightness (seeing blurs the edge as much as the detail);
- score = sqrt(detail x edge). Within a capture both are divided by the capture's typical
  brightness, not each frame's own: the exposure is fixed, so a dimmer frame (thin cloud) has
  less signal and is worse - per-frame normalisation ranked faint frames' noise as detail;
- the capture's quality curve is the scores sorted, best = 100.

Selection: an explicit ``keep_pct`` / ``keep_frames`` (any percentage or count, ``parse_keep``:
"25%", "12.5%", "800"), else the rules (recommend_rules.yaml, ``stack:``): a fixed ``keep_frames``
when set, else 25 %, fewer when the curve falls fast (median frame < poor_median_pct of the best),
more when it is flat, within min/max frames. Every choice has a reason string. Stacks go to
``AS_P<pct>`` (percent asked or from the rules) or ``AS_F<n>`` (frame count), like AS!3.
Mid-time = quality-weighted mean time of the kept frames.
"""

from __future__ import annotations

import json
import math
import time as _time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.stack.ingest import IngestResult, map_crops


def frame_quality(
    crop: NDArray[Any], noise_robust: int = 6, level: float | None = None
) -> tuple[float, float, float, float]:
    """(score, detail, edge, brightness) of one centred crop (RGB or mono, any dtype).

    ``level``: the brightness to divide by - the capture's typical one when grading frames of one
    capture (the exposure is fixed, so a dimmer frame - thin cloud - really is worse; dividing
    by each frame's own brightness made faint frames' noise look like detail). None: this
    frame's own brightness."""
    lum: NDArray[Any] = crop.astype(np.float32)
    if lum.ndim == 3:
        lum = np.asarray(cv2.transform(lum, np.full((1, 3), 1.0 / 3.0, np.float32)))
    sample = lum[::3, ::3]
    bg = float(np.median(sample))
    noise = 1.4826 * float(np.median(np.abs(sample - bg))) + 1e-6
    top = float(np.percentile(sample, 99.8))
    if top - bg < 3 * noise:
        return 0.0, 0.0, 0.0, 0.0
    mask = (cv2.blur(lum, (3, 3)) > bg + max(6 * noise, 0.15 * (top - bg))).astype(np.uint8)
    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    inner = cv2.erode(mask, k3).astype(bool)
    if inner.sum() < 30:
        return 0.0, 0.0, 0.0, 0.0
    band = (cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=2) > 0) & ~(
        cv2.erode(mask, np.ones((3, 3), np.uint8), iterations=2) > 0
    )
    sky = ~(cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=8) > 0)
    own = float(np.median(lum[inner]) - bg)
    if own <= 0:
        return 0.0, 0.0, 0.0, 0.0
    level = level if level and level > 0 else own
    sm = cv2.GaussianBlur(lum, (0, 0), max(noise_robust, 1) / 4.0)
    lap = cv2.Laplacian(sm, cv2.CV_32F, ksize=3)
    det_var = float(np.var(lap[inner]))
    noise_var = float(np.var(lap[sky])) if sky.sum() > 200 else 0.0
    detail = math.sqrt(max(det_var - noise_var, 0.0)) / level
    gx = cv2.Sobel(sm, cv2.CV_32F, 1, 0, ksize=3) / 8.0
    gy = cv2.Sobel(sm, cv2.CV_32F, 0, 1, ksize=3) / 8.0
    edge = float(np.percentile(np.hypot(gx, gy)[band], 90)) / level if band.any() else 0.0
    return math.sqrt(max(detail, 0.0) * max(edge, 0.0)), detail, edge, own


def parse_keep(text: str | None) -> tuple[float | None, int | None]:
    """(percent, frames) from "25%", "12.5 %", "800"; None / "" / "rules" = the rules (None, None).

    Any percentage in (0, 100] and any frame count >= 1; anything else raises ValueError with a
    message for the user. The one parser behind the CLI, the service, night presets and the app."""
    t = (text or "").strip().lower().replace(",", ".")
    if t in ("", "rules", "auto"):
        return None, None
    if t.endswith("%"):
        try:
            pct = float(t[:-1].strip())
        except ValueError:
            raise ValueError(f"keep {text!r}: a percentage like '25%' or a frame count") from None
        if not (0 < pct <= 100) or not math.isfinite(pct):
            raise ValueError(f"keep {text!r}: the percentage must be above 0 and at most 100")
        return pct, None
    try:
        f = float(t)
    except ValueError:
        raise ValueError(f"keep {text!r}: a percentage like '25%' or a frame count") from None
    if f != int(f) or f < 1:
        raise ValueError(f"keep {text!r}: a frame count is a whole number, at least 1")
    return None, int(f)


def keep_text(pct: float | None, frames: int | None) -> str:
    """The inverse of ``parse_keep`` ("" = the rules)."""
    if frames:
        return str(int(frames))
    if pct:
        return f"{round(pct, 2):g}%"
    return ""


@dataclass
class GradeOptions:
    noise_robust: int | None = None  # None: from the rules (6)
    keep_pct: float | None = None  # explicit selection (else the rules)
    keep_frames: int | None = None

    @classmethod
    def from_keep(cls, keep: str | None, noise_robust: int | None = None) -> GradeOptions:
        """Options from a keep text ("25%", "800", None = the rules); ValueError when invalid."""
        pct, frames = parse_keep(keep)
        return cls(noise_robust, pct, frames)


@dataclass
class GradeResult:
    path: str
    noise_robust: int
    indices: list[int]  # graded (used) frames, in time order
    scores: list[float]  # their scores
    keep: list[int]  # kept frame indices, in time order
    keep_pct: float
    reason: str
    mid_utc: str | None
    seconds: float
    curve: list[float] = field(default_factory=list)  # sorted scores, best = 100 (<= 500 points)
    keep_frames: int | None = None  # a frame count was asked (option or rule): folder AS_F<n>

    @property
    def folder_name(self) -> str:
        """``AS_F<n>`` for a frame count, else ``AS_P<pct>`` (the percent asked or from the rules:
        whole numbers as before, otherwise up to two decimals, e.g. AS_P12.5; never AS_P0)."""
        if self.keep_frames:
            return f"AS_F{int(self.keep_frames)}"
        p = float(self.keep_pct)
        txt = f"{round(p)}" if abs(p - round(p)) < 0.05 and round(p) >= 1 else f"{round(p, 2):g}"
        return f"AS_P{txt}"

    @property
    def frames_per_s(self) -> float:
        return len(self.indices) / self.seconds if self.seconds > 0 else 0.0

    def score_of(self) -> dict[int, float]:
        return dict(zip(self.indices, self.scores, strict=True))

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        d = asdict(self)
        d["summary"] = {
            "graded": len(self.indices),
            "kept": len(self.keep),
            "keep_pct": round(self.keep_pct, 1),
            "frames_per_s": round(self.frames_per_s, 1),
        }
        path.write_text(json.dumps(d, indent=1))
        return path

    @classmethod
    def load(cls, path: Path) -> GradeResult:
        d = json.loads(path.read_text())
        d.pop("summary", None)
        return cls(**d)


def stack_rules(capture: str | Path) -> dict[str, Any]:
    """The ``stack`` rules for a capture (planet from its name; derot.toml next to it)."""
    from derot.core.ephem.table import guess_planet
    from derot.core.recommend.rules import resolve_rules

    p = Path(capture)
    planet = guess_planet(p)
    rules = resolve_rules(planet.value if planet else "jupiter", folder=p.parent)
    return dict(rules.get("stack", {}))


def choose_keep(
    scores: list[float], rules: dict[str, Any], opts: GradeOptions | None = None
) -> tuple[int, float, str]:
    """(frames to keep, percent, reason)."""
    o = opts or GradeOptions()
    n = len(scores)
    if n == 0:
        return 0, 0.0, "no frames"
    if o.keep_frames:
        k = min(n, o.keep_frames)
        why = f"{o.keep_frames} frames as asked" + (
            f" (only {n} usable)" if k < o.keep_frames else ""
        )
        return k, 100.0 * k / n, why
    if o.keep_pct:
        k = min(n, max(1, round(n * o.keep_pct / 100)))
        return k, o.keep_pct, f"{o.keep_pct:g} % as asked"
    if rules.get("keep_frames"):
        want = int(rules["keep_frames"])
        k = min(n, max(1, want))
        return (
            k,
            100.0 * k / n,
            f"{want} frames (rules)" + (f", only {n} usable" if k < want else ""),
        )
    best = max(scores) or 1.0
    median_pct = 100.0 * float(np.median(scores)) / best
    pct = float(rules.get("keep_pct", 25))
    why = f"default {pct:g} %"
    if median_pct < float(rules.get("poor_median_pct", 55)):
        pct = float(rules.get("poor_keep_pct", 15))
        why = f"{pct:g} %: quality falls fast (median frame {median_pct:.0f} % of the best)"
    elif median_pct >= float(rules.get("good_median_pct", 80)):
        pct = float(rules.get("good_keep_pct", 35))
        why = f"{pct:g} %: flat quality curve (median frame {median_pct:.0f} % of the best)"
    else:
        why += f" (median frame {median_pct:.0f} % of the best)"
    k = round(n * pct / 100)
    lo, hi = int(rules.get("min_frames", 200)), int(rules.get("max_frames", 3000))
    if k < lo:
        k = min(n, lo)
        why += f"; raised to the minimum {k} frames"
    elif k > hi:
        k = hi
        why += f"; capped at {k} frames"
    return k, 100.0 * k / n, why


def grade(
    ingested: IngestResult,
    opts: GradeOptions | None = None,
    rules: dict[str, Any] | None = None,
    progress: Callable[[str], None] | None = None,
    cancel: Any = None,
) -> GradeResult:
    """Score every used frame of an ingested capture (pass 2) and choose the frames to stack."""
    o = opts or GradeOptions()
    r = rules if rules is not None else stack_rules(ingested.path)
    k = int(o.noise_robust or r.get("noise_robust", 6))
    t0 = _time.perf_counter()
    idx: list[int] = []
    raw: list[tuple[float, float, float]] = []  # detail, edge, brightness - each frame's own
    n = len(ingested.used)
    scored = map_crops(ingested, lambda _r, crop: frame_quality(crop, k), cancel=cancel)
    for i, (rec, (_s, d, e, lvl)) in enumerate(scored):
        idx.append(rec.index)
        raw.append((d * lvl, e * lvl, lvl))  # back to absolute units
        if progress and (i + 1) % 500 == 0:
            progress(f"{Path(ingested.path).name}: graded {i + 1}/{n}")
    typical = float(np.median([b for _, _, b in raw if b > 0])) if raw else 1.0
    sc = [math.sqrt(max(d, 0) * max(e, 0)) / typical for d, e, _ in raw]
    nkeep, pct, why = choose_keep(sc, r, o)
    order = np.argsort(sc)[::-1][:nkeep]
    keep = sorted(idx[j] for j in order)
    mid = None
    times = {f.index: f.mjd for f in ingested.frames}
    if keep and all(times.get(i) is not None for i in keep):
        w = np.array([sc[idx.index(i)] for i in keep]) if len(keep) < 5000 else None
        if w is None:
            pos = {i: j for j, i in enumerate(idx)}
            w = np.array([sc[pos[i]] for i in keep])
        t = np.array([times[i] for i in keep], float)
        mid = str(Time(float(np.average(t, weights=np.maximum(w, 1e-9))), format="mjd").utc.isot)
    best = max(sc) if sc else 1.0
    curve = sorted((100 * s / best for s in sc), reverse=True) if best > 0 else []
    if len(curve) > 500:
        curve = [curve[int(i)] for i in np.linspace(0, len(curve) - 1, 500)]
    return GradeResult(
        ingested.path, k, idx, [round(s, 6) for s in sc], keep, pct, why, mid,
        _time.perf_counter() - t0, [round(c, 2) for c in curve],
        o.keep_frames or (None if o.keep_pct else _rule_frames(r)),
    )  # fmt: skip


def _rule_frames(rules: dict[str, Any]) -> int | None:
    v = rules.get("keep_frames")
    return int(v) if v else None
