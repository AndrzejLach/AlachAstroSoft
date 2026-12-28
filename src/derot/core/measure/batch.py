"""Measure a whole session: free fits, session scale, refit with the radius fixed, orientation.

1. Free fit of every image (centre, radius, axis direction mod 180).
2. Session image scale = median of R_px / R_arcsec(t) over the good fits (the camera does not
   change during a night; the planet's apparent size does, slightly).
3. Refit every image with the radius fixed to scale x R_arcsec(t): only the centre is free,
   which makes centres robust even when part of the limb is poor.
4. Orientation (mirror and the 180 deg ambiguity of the axis) from moons: detected point sources
   are matched against predicted moon positions for each hypothesis. Settings in derot.toml
   override everything.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np
from astropy.time import Time
from numpy.typing import NDArray
from scipy import ndimage

from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.moons import moon_positions
from derot.core.io.images import read_image
from derot.core.io.timestamps import capture_time
from derot.core.measure.fit import (
    FitError,
    FitOptions,
    FitResult,
    fit_limb,
    luminance,
    rotation_from_axis,
)
from derot.core.measure.model import Measurement
from derot.core.measure.session import SessionSettings


@dataclass
class ImageJob:
    path: Path
    planet: Planet
    time: Time
    time_source: str
    data: NDArray[Any] | None = None


@dataclass
class SessionResult:
    measurements: dict[Path, Measurement] = field(default_factory=dict)
    failures: dict[Path, str] = field(default_factory=dict)
    px_per_arcsec: float | None = None
    orientation: dict[str, Any] = field(default_factory=dict)
    groups: list[dict[str, Any]] = field(default_factory=list)  # one per image size, if several


# --- moons ---------------------------------------------------------------------------------


def detect_point_sources(lum: Arr_like, m: Measurement, max_n: int = 30) -> NDArray[np.float64]:
    """Bright compact peaks outside the planet (and Saturn's rings)."""
    sm = ndimage.gaussian_filter(lum, 1.2)
    bg = ndimage.median_filter(sm, size=15)
    hp = sm - bg
    mad = float(np.median(np.abs(hp - np.median(hp)))) * 1.4826 + 1e-9
    peaks = (hp == ndimage.maximum_filter(hp, size=7)) & (hp > 8 * mad)
    ys, xs = np.nonzero(peaks)
    px, py = m.image_to_planet(xs.astype(float), ys.astype(float))
    if m.target is Planet.SATURN:
        outside = (px**2 + (py / 0.9) ** 2 > 1.25**2) & ~((np.abs(px) < 2.5) & (np.abs(py) < 0.6))
    else:
        # moons can sit right at the limb (about to be occulted): look down to 1.03 R
        outside = px**2 + (py / (1 - m.apparent_flattening)) ** 2 > 1.03**2
    xs, ys = xs[outside], ys[outside]
    order = np.argsort(-hp[ys, xs])[:max_n]
    out: NDArray[np.float64] = np.stack([xs[order], ys[order]], axis=1).astype(float)
    return out


Arr_like = NDArray[np.float64]


def orientation_from_moons(
    m: Measurement, lum: Arr_like, px_per_arcsec: float
) -> dict[str, Any] | None:
    """Try mirrored/unmirrored x axis up/down; return the hypothesis whose predicted moons
    land on detected point sources, or None if the moons do not decide it."""
    peaks = detect_point_sources(lum, m)
    if len(peaks) == 0:
        return None
    _, moons = moon_positions(m.target, m.time)
    h, w = lum.shape
    tol = max(3.0, 0.06 * m.eq_radius_px)
    scores = []
    for mirrored in (False, True):
        for flip in (0.0, 180.0):
            axis = m.axis_angle_deg + flip
            cand = Measurement(
                **{
                    **m.__dict__,
                    "mirrored": mirrored,
                    "rotation_deg": rotation_from_axis(axis, mirrored, m.pole_pa_deg),
                }
            )
            hits, total, dist, top_rank = 0, 0, 0.0, 99
            for moon in moons:
                if moon.occulted:
                    continue
                x, y = cand.sky_to_image(
                    moon.offset.east_arcsec, moon.offset.north_arcsec, px_per_arcsec
                )
                if not (5 <= x < w - 5 and 5 <= y < h - 5):
                    continue
                total += 1
                dists = np.hypot(peaks[:, 0] - x, peaks[:, 1] - y)
                j = int(np.argmin(dists))
                d = float(dists[j])
                if d < tol:
                    hits += 1
                    dist += d
                    top_rank = min(top_rank, j)  # peaks are sorted brightest first
            scores.append((hits, -dist, mirrored, flip, total, cand.rotation_deg, top_rank))
    scores.sort(reverse=True)
    best, second = scores[0], scores[1]
    # two or more agreeing moons decide; a single moon decides only when it lands tightly
    # (within ~2.5% of the radius) and no other hypothesis matches anything
    if best[0] <= second[0]:
        return None
    if best[0] == 1 and (-best[1] > max(3.0, 0.025 * m.eq_radius_px) or best[6] > 2):
        return None  # one moon decides only with a tight match on one of the 3 brightest spots
    return {
        "mirrored": best[2],
        "rotation_deg": best[5],
        "moons_matched": best[0],
        "moons_in_frame": best[4],
        "source": "moons",
    }


# --- parallel fits -------------------------------------------------------------------------


def _fit_task(args: tuple[Any, ...]) -> FitResult | str:
    data, planet, time, time_source, site, opts = args
    try:
        return fit_limb(data, planet, time, time_source, site, opts)
    except (FitError, ValueError, OSError) as exc:
        return str(exc)


def run_fits(
    tasks: list[tuple[Path, tuple[Any, ...]]],
    workers: int | None,
    progress: Callable[[str], None] | None,
    label: str,
    cancel: Any = None,
) -> dict[Path, FitResult | str]:
    """Fit many images, in parallel processes when worthwhile. Returns result or error text."""
    import os
    from concurrent.futures import ProcessPoolExecutor

    n = len(tasks)
    w = workers if workers is not None else max(1, (os.cpu_count() or 2) - 1)
    out: dict[Path, FitResult | str] = {}
    if w <= 1 or n < 4:
        for i, (path, args) in enumerate(tasks):
            if cancel is not None and cancel.is_set():
                break
            if progress:
                progress(f"[{i + 1}/{n}] {label} {path.name}")
            out[path] = _fit_task(args)
        return out
    with ProcessPoolExecutor(max_workers=min(w, n)) as ex:
        futures = {ex.submit(_fit_task, args): path for path, args in tasks}
        from concurrent.futures import as_completed

        for i, fut in enumerate(as_completed(futures)):
            path = futures[fut]
            out[path] = fut.result()
            if progress:
                progress(f"[{i + 1}/{n}] {label} {path.name}")
            if cancel is not None and cancel.is_set():
                for f in futures:
                    f.cancel()
                break
    return out


# --- session -------------------------------------------------------------------------------


def make_jobs(
    paths: list[Path], planet: Planet | None, guess: Callable[[Path], Planet | None]
) -> tuple[list[ImageJob], dict[Path, str]]:
    jobs, bad = [], {}
    for p in paths:
        pl = planet or guess(p)
        if pl is None:
            bad[p] = "cannot tell the planet (name it with --planet or in derot.toml)"
            continue
        ts = capture_time(p)
        jobs.append(
            ImageJob(
                p, pl, ts.time, f"{ts.source.value}" + (" (uncertain)" if ts.uncertain else "")
            )
        )
    return jobs, bad


def measure_session(
    jobs: list[ImageJob],
    settings: SessionSettings | None = None,
    fix_radius: bool = True,
    radius_px: float | None = None,
    progress: Callable[[str], None] | None = None,
    workers: int | None = None,
    cancel: Any = None,
) -> SessionResult:
    """Measure jobs; images of different sizes (other crops, derotated outputs, other optics)
    are measured as separate groups, each with its own scale and orientation."""
    groups: dict[tuple[int, ...], list[ImageJob]] = {}
    for job in jobs:
        if job.data is None:
            try:
                job.data = read_image(job.path).data
            except (ValueError, OSError):
                job.data = None
        shape = tuple(job.data.shape[:2]) if job.data is not None else (0, 0)
        groups.setdefault(shape, []).append(job)
    if len(groups) == 1:
        return _measure_group(jobs, settings, fix_radius, radius_px, progress, workers, cancel)
    out = SessionResult()
    main: tuple[dict[str, Any], float, float] | None = None  # orientation, first, last time (jd)
    for shape, gjobs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        r = _measure_group(gjobs, settings, fix_radius, radius_px, progress, workers, cancel)
        if main is None:
            jds = [j.time.jd for j in gjobs]
            main = (r.orientation, min(jds), max(jds))
        elif _adopt_orientation(r.orientation, main, gjobs):
            # a few stacks cropped differently in the same night (same camera, minutes apart)
            # turned upside down when their small group decided alone from surface motion
            # (Jupiter 2026-03-05: 10 wide stacks at -5 deg among 46 at 176 deg)
            o = main[0]
            s2 = replace(
                settings or SessionSettings(),
                mirrored=o["mirrored"],
                rotation_deg=o["rotation_deg"],
            )
            r = _measure_group(gjobs, s2, fix_radius, radius_px, progress, workers, cancel)
            r.orientation = {**o, "source": f"{o.get('source')} (night's main image size)"}
            for m in r.measurements.values():
                m.fit["orientation_source"] = r.orientation["source"]
        out.measurements.update(r.measurements)
        out.failures.update(r.failures)
        if out.px_per_arcsec is None:  # the largest group is the session's headline
            out.px_per_arcsec, out.orientation = r.px_per_arcsec, r.orientation
        out.groups.append(
            {
                "size": f"{shape[1]}x{shape[0]}",
                "images": len(gjobs),
                "px_per_arcsec": r.px_per_arcsec,
                "orientation": r.orientation,
            }
        )
    return out


STRONG_ORIENTATION = ("moons", "ring shadow", "derot.toml")
SAME_NIGHT_H = 6.0  # an extra image size within this many hours of the main group's stacks


def _adopt_orientation(
    own: dict[str, Any], main: tuple[dict[str, Any], float, float], jobs: list[ImageJob]
) -> bool:
    """Whether a smaller image-size group takes the main group's orientation: the main one is
    known, the group's own came from weaker evidence (surface motion, the sunlit side or
    nothing) and its stacks were taken during the same night."""
    o, first, last = main
    if o.get("source") in (None, "unknown") or o.get("mirrored") is None:
        return False
    if own.get("source") in STRONG_ORIENTATION:
        return False
    gap = SAME_NIGHT_H / 24
    return all(first - gap <= j.time.jd <= last + gap for j in jobs)


def _measure_group(
    jobs: list[ImageJob],
    settings: SessionSettings | None = None,
    fix_radius: bool = True,
    radius_px: float | None = None,
    progress: Callable[[str], None] | None = None,
    workers: int | None = None,
    cancel: Any = None,
) -> SessionResult:
    settings = settings or SessionSettings()
    res = SessionResult()
    site = settings.site
    free: dict[Path, FitResult] = {}
    lums: dict[Path, Arr_like] = {}

    base = FitOptions(
        mirrored=settings.mirrored, rotation_deg=settings.rotation_deg, radius_px=radius_px
    )
    datas: dict[Path, NDArray[Any]] = {}
    tasks = []
    for job in jobs:
        try:
            datas[job.path] = job.data if job.data is not None else read_image(job.path).data
        except (ValueError, OSError) as exc:
            res.failures[job.path] = str(exc)
            continue
        tasks.append(
            (job.path, (datas[job.path], job.planet, job.time, job.time_source, site, base))
        )
    for path, out in run_fits(tasks, workers, progress, "fit", cancel).items():
        if isinstance(out, str):
            res.failures[path] = out
            continue
        out.measurement.image = path.name
        free[path] = out
        lums[path] = luminance(datas[path])

    # session scale from good free fits
    scale = settings.px_per_arcsec
    if scale is None and free:
        ms = [r.measurement for r in free.values()]
        good = [m for m in ms if (m.quality or 0) >= 0.3]
        use = good if len(good) >= 3 else ms  # few good fits: the median of all is still robust
        vals = [m.eq_radius_px / (m.ephemeris["eq_diameter_arcsec"] / 2.0) for m in use]
        scale = float(np.median(vals))
    # the edge points sit inside the true limb by a seeing-dependent amount: keep that ratio
    edge_ratio = 1.0
    if free:
        ratios = [
            r.measurement.fit.get("edge_radius_px", r.measurement.eq_radius_px)
            / r.measurement.eq_radius_px
            for r in free.values()
        ]
        edge_ratio = float(np.median(ratios))
    res.px_per_arcsec = scale

    # orientation from moons: every frame that decides it votes (moons come and go during a
    # night, e.g. behind the planet), unless set in derot.toml
    orient: dict[str, Any] | None = None

    def majority(decided: list[dict[str, Any]], source: str) -> dict[str, Any] | None:
        def bucket(o: dict[str, Any]) -> tuple[bool, int]:
            return (bool(o["mirrored"]), round(math.remainder(o["rotation_deg"], 360) / 180))

        counts: dict[tuple[bool, int], list[dict[str, Any]]] = {}
        for o in decided:
            counts.setdefault(bucket(o), []).append(o)
        best = max(counts.values(), key=len)
        if len(best) < 0.7 * len(decided):
            return None
        out = dict(best[0])
        out["rotation_deg"] = float(np.median([o["rotation_deg"] for o in best]))
        out["votes"] = f"{len(best)}/{len(decided)} frames"
        out["source"] = source
        return out

    if settings.mirrored is None and scale:
        decided = []
        for p, r in free.items():
            o = orientation_from_moons(r.measurement, lums[p], scale)
            if o:
                o["image"] = p.name
                decided.append(o)
        if decided:
            orient = majority(decided, "moons")
    if orient is None and settings.mirrored is None and free:
        from derot.core.measure.ringshadow import orientation_from_ring_shadow

        shadow_votes = [
            o
            for p, r in free.items()
            if (o := orientation_from_ring_shadow(r.measurement, lums[p]))
        ]
        if len(shadow_votes) >= max(2, 0.3 * len(free)):
            orient = majority(shadow_votes, "ring shadow")

    if orient is None and settings.rotation_deg is None:
        # no moons: majority vote of the sunlit-side decisions (camera fixed during a night)
        sun_orient: dict[str, Any] | None = None
        raw_votes = [r.measurement.fit.get("sunlit_half_turn") for r in free.values()]
        votes: list[dict[str, Any]] = [v for v in raw_votes if v and v["margin"] > 0.01]
        if len(votes) >= 3:
            ref_rot = float(np.median([v["rotation_deg"] for v in votes]))
            agree = [v for v in votes if abs(math.remainder(v["rotation_deg"] - ref_rot, 360)) < 30]
            if len(agree) >= 0.7 * len(votes):
                sun_orient = {
                    "mirrored": agree[0]["mirrored"],
                    "rotation_deg": ref_rot,
                    "source": "sunlit side",
                    "votes": f"{len(agree)}/{len(votes)}",
                }
                if agree[0].get("mirror_assumed"):
                    sun_orient["mirror_assumed"] = True
        # the planet's own rotation between stacks decides the half-turn (Jupiter at small
        # phase has neither moons in every frame nor a usable sunlit side); the mirror state
        # comes from derot.toml or the sunlit side, else unmirrored is assumed
        from derot.core.measure.motion import orientation_from_motion

        paths = list(free)
        mir = (
            settings.mirrored
            if settings.mirrored is not None
            else (sun_orient or {}).get("mirrored")
        )
        motion = orientation_from_motion(
            [free[p].measurement for p in paths], [lums[p] for p in paths], mir
        )
        if motion is not None:
            if sun_orient is not None and motion["mirrored"] == sun_orient["mirrored"]:
                same = (
                    abs(math.remainder(motion["rotation_deg"] - sun_orient["rotation_deg"], 360))
                    < 90
                )
                motion["sunlit_side"] = "agrees" if same else "disagrees (surface motion wins)"
            orient = motion
        else:
            orient = sun_orient
    res.orientation = orient or (
        {
            "mirrored": settings.mirrored,
            "rotation_deg": settings.rotation_deg,
            "source": "derot.toml",
        }
        if settings.mirrored is not None
        else {"source": "unknown"}
    )

    # refit with the radius fixed (and orientation if known)
    plans: dict[Path, tuple[FitOptions, float | None, float | None]] = {}
    for p, r in free.items():
        m0 = r.measurement
        mirrored = (
            settings.mirrored
            if settings.mirrored is not None
            else (orient["mirrored"] if orient else None)
        )
        rotation = settings.rotation_deg
        if rotation is None and orient:
            # keep this image's own axis direction, choose the half-turn the moons chose
            ref = orient["rotation_deg"]
            if m0.fit.get("axis_source") == "assumed":
                rotation = ref  # no axis seen (round planet): the session's vote as it is
            else:
                rot = rotation_from_axis(m0.axis_angle_deg, bool(mirrored), m0.pole_pa_deg)
                rotation = rot if abs(math.remainder(rot - ref, 360)) < 90 else rot + 180.0
        epx: float | None = None
        if fix_radius and scale and radius_px is None:
            ra = m0.ephemeris["eq_diameter_arcsec"] / 2.0
            rpx: float | None = scale * ra
            # this image's own edge offset if it was a good fit, else the session's
            own = m0.fit.get("edge_radius_px")
            ratio = own / m0.eq_radius_px if own and (m0.quality or 0) >= 0.3 else edge_ratio
            epx = scale * ra * ratio
        else:
            rpx = radius_px
        plans[p] = (
            FitOptions(mirrored=mirrored, rotation_deg=rotation, radius_px=rpx, edge_radius_px=epx),
            rpx,
            epx,
        )
    by_path = {j.path: j for j in jobs}
    refits = run_fits(
        [
            (p, (datas[p], by_path[p].planet, by_path[p].time, by_path[p].time_source, site, o))
            for p, (o, _, _) in plans.items()
        ],
        workers,
        progress,
        "refit",
        cancel,
    )
    for p, r2 in refits.items():
        if isinstance(r2, str):
            res.failures[p] = r2
            continue
        m0 = free[p].measurement
        job = by_path[p]
        data = datas[p]
        _, rpx, epx = plans[p]
        m = r2.measurement
        m.image = p.name
        m.fit["free_radius_px"] = round(m0.eq_radius_px, 3)
        m.fit["session_px_per_arcsec"] = round(scale, 5) if scale else None
        m.fit["orientation_source"] = res.orientation.get("source")
        m.fit["orientation_known"] = res.orientation.get("source") in (
            "moons",
            "derot.toml",
            "sunlit side",
            "ring shadow",
            "surface motion",
        )
        if res.orientation.get("mirror_assumed"):
            m.fit["orientation_note"] = (
                "mirror state assumed (unmirrored): set mirrored in derot.toml if wrong"
            )
        # this image's own moons overrule the session orientation when they clearly disagree
        # (e.g. a derotated output or a frame from another camera setup in the same folder)
        if scale:
            own = orientation_from_moons(m, lums[p], scale)
            if (
                own
                and own["moons_matched"] >= 2
                and (
                    own["mirrored"] != m.mirrored
                    or abs(math.remainder(own["rotation_deg"] - m.rotation_deg, 360)) > 90
                )
            ):
                try:
                    r3 = fit_limb(
                        data,
                        job.planet,
                        job.time,
                        job.time_source,
                        site,
                        FitOptions(
                            mirrored=own["mirrored"],
                            rotation_deg=own["rotation_deg"],
                            radius_px=rpx,
                            edge_radius_px=epx,
                        ),
                    )
                    m3 = r3.measurement
                    m3.image = p.name
                    m3.fit.update({k: v for k, v in m.fit.items() if k not in m3.fit})
                    m3.fit["orientation_source"] = "moons (this image)"
                    m3.fit["orientation_note"] = "differs from the session orientation"
                    m3.needs_review = True
                    m = m3
                except (FitError, ValueError):
                    pass
        res.measurements[p] = m
    add_sharpness(res.measurements, datas)
    return res


def store_rgb_shift(m: Measurement, data: NDArray[Any]) -> None:
    """R/B shift relative to G (edge-based), kept for derotation's per-stack alignment."""
    if data.ndim != 3:
        return
    from derot.core.postprocess import ops

    img, _ = ops.to_float(data)
    sh = ops.rgb_shifts(img, ops.planet_mask(img, m))
    m.fit["rgb_shift"] = [[round(v, 3) for v in sh["r"]], [round(v, 3) for v in sh["b"]]]
    m.fit["rgb_agree"] = bool(sh["agree"])


def add_sharpness(meas: dict[Path, Measurement], datas: dict[Path, NDArray[Any]]) -> None:
    """Store raw and relative (best frame = 1) sharpness and the stacking weight
    (fit quality x relative sharpness) in each measurement's fit record."""
    from derot.core.measure.sharpness import METRIC_VERSION, relative, sharpness

    raw = {p: sharpness(datas[p], m) for p, m in meas.items() if p in datas}
    for p, rel in relative(raw).items():
        m = meas[p]
        m.fit["sharpness_raw"] = round(raw[p], 6)
        m.fit["sharpness_v"] = METRIC_VERSION
        store_rgb_shift(m, datas[p])
        m.fit["sharpness"] = round(rel, 3)
        m.fit["weight"] = round((m.quality if m.quality is not None else 0.7) * rel, 4)


def planet_size_arcsec(planet: Planet, time: Time) -> float:
    return planet_geometry(planet, time).eq_radius_arcsec
