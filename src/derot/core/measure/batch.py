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
from dataclasses import dataclass, field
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
            hits, total, dist = 0, 0, 0.0
            for moon in moons:
                if moon.occulted:
                    continue
                x, y = cand.sky_to_image(
                    moon.offset.east_arcsec, moon.offset.north_arcsec, px_per_arcsec
                )
                if not (5 <= x < w - 5 and 5 <= y < h - 5):
                    continue
                total += 1
                d = float(np.min(np.hypot(peaks[:, 0] - x, peaks[:, 1] - y)))
                if d < tol:
                    hits += 1
                    dist += d
            scores.append((hits, -dist, mirrored, flip, total, cand.rotation_deg))
    scores.sort(reverse=True)
    best, second = scores[0], scores[1]
    # two or more agreeing moons decide; a single moon decides only when it lands tightly
    # (within ~2.5% of the radius) and no other hypothesis matches anything
    if best[0] <= second[0]:
        return None
    if best[0] == 1 and -best[1] > max(3.0, 0.025 * m.eq_radius_px):
        return None
    return {
        "mirrored": best[2],
        "rotation_deg": best[5],
        "moons_matched": best[0],
        "moons_in_frame": best[4],
        "source": "moons",
    }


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
        return _measure_group(jobs, settings, fix_radius, radius_px, progress)
    out = SessionResult()
    for shape, gjobs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        r = _measure_group(gjobs, settings, fix_radius, radius_px, progress)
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


def _measure_group(
    jobs: list[ImageJob],
    settings: SessionSettings | None = None,
    fix_radius: bool = True,
    radius_px: float | None = None,
    progress: Callable[[str], None] | None = None,
) -> SessionResult:
    settings = settings or SessionSettings()
    res = SessionResult()
    site = settings.site
    free: dict[Path, FitResult] = {}
    lums: dict[Path, Arr_like] = {}

    base = FitOptions(
        mirrored=settings.mirrored, rotation_deg=settings.rotation_deg, radius_px=radius_px
    )
    for i, job in enumerate(jobs):
        if progress:
            progress(f"[{i + 1}/{len(jobs)}] fit {job.path.name}")
        try:
            data = job.data if job.data is not None else read_image(job.path).data
            r = fit_limb(data, job.planet, job.time, job.time_source, site, base)
            r.measurement.image = job.path.name
            free[job.path] = r
            lums[job.path] = luminance(data)
        except (FitError, ValueError, OSError) as exc:
            res.failures[job.path] = str(exc)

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
    if settings.mirrored is None and scale:
        decided = []
        for p, r in free.items():
            o = orientation_from_moons(r.measurement, lums[p], scale)
            if o:
                o["image"] = p.name
                decided.append(o)
        if decided:

            def bucket(o: dict[str, Any]) -> tuple[bool, int]:
                return (bool(o["mirrored"]), round(math.remainder(o["rotation_deg"], 360) / 180))

            counts: dict[tuple[bool, int], list[dict[str, Any]]] = {}
            for o in decided:
                counts.setdefault(bucket(o), []).append(o)
            best = max(counts.values(), key=len)
            if len(best) >= 0.7 * len(decided):
                orient = dict(best[0])
                orient["rotation_deg"] = float(np.median([o["rotation_deg"] for o in best]))
                orient["votes"] = f"{len(best)}/{len(decided)} frames"

    if orient is None and settings.rotation_deg is None:
        # no moons: majority vote of the sunlit-side decisions (camera fixed during a night)
        raw_votes = [r.measurement.fit.get("sunlit_half_turn") for r in free.values()]
        votes: list[dict[str, Any]] = [v for v in raw_votes if v and v["margin"] > 0.01]
        if len(votes) >= 3:
            ref_rot = float(np.median([v["rotation_deg"] for v in votes]))
            agree = [v for v in votes if abs(math.remainder(v["rotation_deg"] - ref_rot, 360)) < 30]
            if len(agree) >= 0.7 * len(votes):
                orient = {
                    "mirrored": agree[0]["mirrored"],
                    "rotation_deg": ref_rot,
                    "source": "sunlit side",
                    "votes": f"{len(agree)}/{len(votes)}",
                }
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
    for i, (p, r) in enumerate(free.items()):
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
        if progress:
            progress(f"[{i + 1}/{len(free)}] refit {p.name}")
        job = next(j for j in jobs if j.path == p)
        try:
            data = job.data if job.data is not None else read_image(p).data
            r2 = fit_limb(
                data,
                job.planet,
                job.time,
                job.time_source,
                site,
                FitOptions(
                    mirrored=mirrored, rotation_deg=rotation, radius_px=rpx, edge_radius_px=epx
                ),
            )
        except (FitError, ValueError, OSError) as exc:
            res.failures[p] = str(exc)
            continue
        m = r2.measurement
        m.image = p.name
        m.fit["free_radius_px"] = round(m0.eq_radius_px, 3)
        m.fit["session_px_per_arcsec"] = round(scale, 5) if scale else None
        m.fit["orientation_source"] = res.orientation.get("source")
        m.fit["orientation_known"] = res.orientation.get("source") in (
            "moons",
            "derot.toml",
            "sunlit side",
        )
        # this image's own moons overrule the session orientation when they clearly disagree
        # (e.g. a derotated output or a frame from another camera setup in the same folder)
        if scale:
            own = orientation_from_moons(m, lums[p], scale)
            if own and (
                own["mirrored"] != m.mirrored
                or abs(math.remainder(own["rotation_deg"] - m.rotation_deg, 360)) > 90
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
    return res


def planet_size_arcsec(planet: Planet, time: Time) -> float:
    return planet_geometry(planet, time).eq_radius_arcsec
