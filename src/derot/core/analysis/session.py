"""Analyse a session folder: metrics of every stack + the session's summary.

Saved as ``session.analysis.json`` (schema ``derot.session-analysis``, versioned). Sharpness
comes from the sharpened ``_conv`` twin, signal/noise from the raw stack, where pairs exist.
Positions come from the measurement sidecars; unmeasured stacks get a quick disc estimate.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from astropy.time import Time

from derot import __version__
from derot.core.analysis.context import SkyContext, find_site, sky_context
from derot.core.analysis.metrics import (
    ImageMetrics,
    disc_from_measurement,
    image_metrics,
    quick_disc,
)
from derot.core.analysis.rgb import dispersion_check, running_median_shifts
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import Site, planet_geometry
from derot.core.ephem.table import guess_planet
from derot.core.io.images import IMAGE_SUFFIXES, read_image
from derot.core.io.pairs import StackPair, conv_suffix, pair_stacks
from derot.core.io.timestamps import capture_time
from derot.core.measure.model import Measurement, load_sidecar, sidecar_path
from derot.core.measure.session import SessionSettings, is_winjupos_derotated

SCHEMA = "derot.session-analysis"
VERSION = 1
FILE_NAME = "session.analysis.json"


@dataclass
class StackAnalysis:
    file: str  # primary file (raw if present)
    conv: str | None
    tag: str  # HHMM_T
    time_utc: str
    time_source: str
    time_uncertain: bool
    score: float  # 0-100 within the session (best = 100)
    sharpness_abs: float
    detail: float
    limb_contrast: float
    snr: float
    mean_brightness: float
    clipped_pct: float
    disc_px: float
    arcsec_per_px: float | None
    position_source: str  # measurement | quick
    sky: SkyContext
    rgb_shift: list[list[float]] | None = None  # R and B vs G (dx, dy), px, session-smoothed
    rgb_shift_measured: list[list[float]] | None = None  # this frame alone (can be noisy)
    rgb_spread_px: float | None = None  # |B - R|
    rgb_along_vertical: bool | None = None  # spread toward the zenith, as dispersion must be

    @property
    def time(self) -> Time:
        return Time(self.time_utc, scale="utc")


@dataclass
class SessionSummary:
    stacks: int
    start_utc: str
    end_utc: str
    span_min: float
    gaps: list[dict[str, Any]]  # {after, before, minutes}
    best: float
    median: float
    worst: float
    trend: str  # improving | worsening | stable
    trend_per_hour: float  # score points per hour (Theil-Sen slope)
    disc_px_median: float
    altitude_range_deg: list[float] | None


@dataclass
class SessionAnalysis:
    folder: str
    planet: str
    site: dict[str, float] | None
    site_source: str
    stacks: list[StackAnalysis]
    summary: SessionSummary
    warnings: list[str] = field(default_factory=list)
    pairing_notes: list[str] = field(default_factory=list)
    # setup, its expected and the measured image scale, measured barlow, ADC / dispersion check
    equipment: dict[str, Any] | None = None
    software: str = f"derot {__version__}"
    created: str = ""

    @property
    def target(self) -> Planet:
        return Planet.parse(self.planet)

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        return {"schema": SCHEMA, "version": VERSION, **d}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> SessionAnalysis:
        from derot.core.analysis.context import MoonState

        if d.get("schema") != SCHEMA:
            raise ValueError("not a derot session analysis")
        stacks = []
        for s in d["stacks"]:
            sky = dict(s["sky"])
            sky["moons"] = [MoonState(**m) for m in sky.get("moons", [])]
            stacks.append(StackAnalysis(**{**s, "sky": SkyContext(**sky)}))
        return cls(
            folder=d["folder"],
            planet=d["planet"],
            site=d.get("site"),
            site_source=d.get("site_source", ""),
            stacks=stacks,
            summary=SessionSummary(**d["summary"]),
            warnings=list(d.get("warnings", [])),
            pairing_notes=list(d.get("pairing_notes", [])),
            equipment=d.get("equipment"),
            software=d.get("software", ""),
            created=d.get("created", ""),
        )

    def save(self, folder: Path | None = None) -> Path:
        p = Path(folder or self.folder) / FILE_NAME
        p.write_text(json.dumps(self.to_json(), indent=1))
        return p

    @classmethod
    def load(cls, folder: Path) -> SessionAnalysis:
        return cls.from_json(json.loads((folder / FILE_NAME).read_text()))


def _tag(name: str) -> str:
    import re

    m = re.search(r"\d{4}-\d{2}-\d{2}-(\d{4}[_.]?\d)", name)
    return m.group(1).replace(".", "_") if m else Path(name).stem


def _measurement(pr: StackPair) -> Measurement | None:
    for f in (pr.conv, pr.raw):
        if f is not None and sidecar_path(f).exists():
            try:
                return load_sidecar(sidecar_path(f))
            except (ValueError, KeyError):
                pass
    return None


def session_pairs(folder: Path, suffix: str | None = None) -> tuple[list[StackPair], list[str]]:
    files = sorted(
        f
        for f in folder.iterdir()
        if f.is_file() and f.suffix.lower() in IMAGE_SUFFIXES and not is_winjupos_derotated(f)
    )
    # the same stack saved twice in different formats counts once (TIFF > FITS > PNG)
    rank = {".tif": 0, ".tiff": 0, ".fits": 1, ".fit": 1, ".fts": 1, ".png": 2}
    by_stem: dict[str, list[Path]] = {}
    for f in files:
        by_stem.setdefault(f.stem, []).append(f)
    notes: list[str] = []
    keep = []
    for stem, fs in by_stem.items():
        fs.sort(key=lambda f: rank.get(f.suffix.lower(), 3))
        keep.append(fs[0])
        if len(fs) > 1:
            notes.append(
                f"{stem}: using {fs[0].suffix}, ignoring {', '.join(f.suffix for f in fs[1:])}"
            )
    res = pair_stacks(sorted(keep), conv_suffix(folder, suffix))
    return res.pairs, notes + res.notes


def family_key(pr: StackPair, suffix: str) -> str:
    """Processing family of a stack (name without time and digits, twin suffix removed)."""
    from derot.core.batch.night import family_of

    stem = pr.raw.stem if pr.raw else pr.measure_path.stem.removesuffix(suffix)
    return family_of(stem + ".tif")


def pick_group(
    pairs: list[StackPair],
    suffix: str,
    family: str | None = None,
    night: str | None = None,
    break_h: float = 4.0,
) -> tuple[list[StackPair], list[str]]:
    """One session = one processing family at one image size, in one continuous run (a break
    longer than ``break_h`` starts a new night). Plain and drizzled stacks, or two nights in one
    folder, are separate sessions. Default: the largest; ``family`` (a substring of its name,
    e.g. 'drizzle') and ``night`` (its date, YYYY-MM-DD) pick another."""
    by_fs: dict[tuple[str, tuple[int, int] | None], list[StackPair]] = {}
    for pr in pairs:
        by_fs.setdefault((family_key(pr, suffix), pr.size), []).append(pr)
    groups: dict[tuple[str, tuple[int, int] | None, str], list[StackPair]] = {}
    for (fam, size), prs in by_fs.items():
        timed = sorted(((capture_time(pr.primary).time, pr) for pr in prs), key=lambda x: x[0].jd)
        run: list[StackPair] = []
        start = timed[0][0]
        last = start
        for t, pr in timed:
            if run and float((t - last).sec) > break_h * 3600:
                groups[(fam, size, str(start.utc.isot)[:10])] = run
                run, start = [], t
            run.append(pr)
            last = t
        groups[(fam, size, str(start.utc.isot)[:10])] = run
    if len(groups) == 1:
        return pairs, []
    keys = sorted(groups, key=lambda k: -len(groups[k]))
    if family or night:
        match = [
            k
            for k in keys
            if (not family or family.lower() in k[0]) and (not night or k[2] == night)
        ]
        if not match:
            names = ", ".join(f"{k[0]} {k[2]}" for k in keys)
            raise ValueError(f"no session matches family={family!r} night={night!r} ({names})")
        keys = match + [k for k in keys if k not in match]
    chosen = keys[0]

    def label(k: tuple[str, tuple[int, int] | None, str]) -> str:
        size = f"{k[1][0]}x{k[1][1]}" if k[1] else "?"
        return f"{len(groups[k])} '{k[0]}' stacks ({size}) of {k[2]}"

    notes = [f"analysed {label(chosen)}"] + [
        f"also here, analyse separately with --family/--night: {label(k)}" for k in keys[1:]
    ]
    return groups[chosen], notes


def trend_of(
    times_h: list[float], scores: list[float], stable_per_hour: float
) -> tuple[str, float]:
    """Theil-Sen slope of score vs time (robust to single bad stacks)."""
    if len(times_h) < 3:
        return "stable", 0.0
    from scipy.stats import theilslopes

    slope = float(theilslopes(scores, times_h)[0])
    if slope > stable_per_hour:
        return "improving", slope
    if slope < -stable_per_hour:
        return "worsening", slope
    return "stable", slope


def analyse_session(
    folder: Path,
    planet: Planet | None = None,
    suffix: str | None = None,
    progress: Callable[[str], None] | None = None,
    workers: int | None = None,
    family: str | None = None,
    night: str | None = None,
    break_h: float = 4.0,
    gap_factor: float = 3.0,
    stable_per_hour: float = 10.0,
) -> SessionAnalysis:
    """Measure every stack of a session folder. ``gap_factor`` and ``stable_per_hour`` come from
    the rules file (analysis section)."""
    pairs, notes = session_pairs(folder, suffix)
    settings = SessionSettings.load(folder)
    pl = planet or settings.planet
    if pl is None:
        for pr in pairs:
            pl = guess_planet(pr.primary)
            if pl:
                break
    if pl is None:
        raise ValueError(f"{folder}: cannot tell the planet (name it in derot.toml)")
    pairs = [pr for pr in pairs if (guess_planet(pr.primary) or pl) is pl]
    if not pairs:
        raise ValueError(f"{folder}: no stacks")
    pairs, group_notes = pick_group(pairs, conv_suffix(folder, suffix), family, night, break_h)
    notes = notes + group_notes
    site, site_src = find_site(folder)
    warnings: list[str] = []
    if site is None:
        warnings.append(
            "no observer location (derot.toml [site] or notes.md): altitude rules skipped"
        )

    def work(pr: StackPair) -> tuple[StackPair, Measurement | None, Any, ImageMetrics, Any, Any]:
        m = _measurement(pr)
        sharp = read_image(pr.measure_path).data
        raw = read_image(pr.raw).data if pr.raw is not None and pr.conv is not None else sharp
        ts = capture_time(pr.primary)
        if m is not None:
            d = disc_from_measurement(m)
        else:
            g = planet_geometry(pl, ts.time) if pl is not None else None
            d = quick_disc(sharp, pl, g.apparent_flattening if g else 0.0)
        shifts = None
        if sharp.ndim == 3:
            from derot.core.postprocess import ops

            img, _ = ops.to_float(sharp)
            sh = ops.rgb_shifts(img, ops.planet_mask(img, m))
            shifts = [[round(v, 3) for v in sh["r"]], [round(v, 3) for v in sh["b"]]]
        return pr, m, ts, image_metrics(sharp, raw, d), d, shifts

    rows = []
    with ThreadPoolExecutor(max_workers=workers or 8) as ex:
        for i, out in enumerate(ex.map(work, pairs)):
            rows.append(out)
            if progress:
                progress(f"[{i + 1}/{len(pairs)}] {out[0].primary.name}")
    rows.sort(key=lambda r: r[2].time.jd)
    best = max((r[3].sharpness_abs for r in rows), default=0.0)
    stacks: list[StackAnalysis] = []
    t_first = rows[0][2].time
    smoothed = running_median_shifts(
        [float((r[2].time - t_first).sec) for r in rows], [r[5] for r in rows]
    )
    for (pr, m, ts, im, d, measured), shifts in zip(rows, smoothed, strict=True):
        sky = sky_context(pl, ts.time, site)
        disp = dispersion_check(shifts, m, sky.parallactic_deg) if shifts is not None else None
        stacks.append(
            StackAnalysis(
                file=pr.primary.name,
                conv=pr.conv.name if pr.conv else None,
                tag=_tag(pr.primary.name),
                time_utc=str(ts.time.utc.isot),
                time_source=ts.source.value,
                time_uncertain=bool(ts.uncertain),
                score=round(100.0 * im.sharpness_abs / best, 1) if best > 0 else 0.0,
                sharpness_abs=round(im.sharpness_abs, 6),
                detail=round(im.detail, 6),
                limb_contrast=round(im.limb_contrast, 6),
                snr=round(im.snr, 1),
                mean_brightness=round(im.mean_brightness, 4),
                clipped_pct=round(im.clipped_pct, 3),
                disc_px=round(im.disc_px, 2),
                arcsec_per_px=round(sky.eq_diameter_arcsec / im.disc_px, 5)
                if im.disc_px > 0
                else None,
                position_source=d.source,
                sky=sky,
                rgb_shift=shifts,
                rgb_shift_measured=measured,
                rgb_spread_px=disp["spread_px"] if disp else None,
                rgb_along_vertical=disp["along_vertical"] if disp else None,
            )
        )
    t0 = stacks[0].time
    hours = [float((s.time - t0).sec) / 3600 for s in stacks]
    steps = np.diff([h * 60 for h in hours])
    med_step = float(np.median(steps)) if steps.size else 0.0
    gaps = [
        {"after": stacks[i].tag, "before": stacks[i + 1].tag, "minutes": round(float(st), 1)}
        for i, st in enumerate(steps)
        if med_step > 0 and st > gap_factor * med_step
    ]
    scores = [s.score for s in stacks]
    trend, slope = trend_of(hours, scores, stable_per_hour)
    alts = [s.sky.altitude_deg for s in stacks if s.sky.altitude_deg is not None]
    summary = SessionSummary(
        stacks=len(stacks),
        start_utc=stacks[0].time_utc,
        end_utc=stacks[-1].time_utc,
        span_min=round(hours[-1] * 60, 1),
        gaps=gaps,
        best=max(scores),
        median=float(np.median(scores)),
        worst=min(scores),
        trend=trend,
        trend_per_hour=round(slope, 2),
        disc_px_median=float(np.median([s.disc_px for s in stacks])),
        altitude_range_deg=[round(min(alts), 1), round(max(alts), 1)] if alts else None,
    )
    equipment = _equipment_check(folder, stacks, site, warnings)
    return SessionAnalysis(
        folder=str(folder),
        planet=pl.value,
        site={"lat": site.lat_deg, "lon": site.lon_deg} if site else None,
        site_source=site_src,
        stacks=stacks,
        summary=summary,
        warnings=warnings,
        pairing_notes=notes,
        equipment=equipment,
        created=datetime.now(UTC).isoformat(timespec="seconds"),
    )


def _equipment_check(
    folder: Path, stacks: list[StackAnalysis], site: Site | None, warnings: list[str]
) -> dict[str, Any] | None:
    """The session against its setup (Settings -> Equipment, or derot.toml [equipment]): image
    scale (and the barlow factor it implies, remembered per setup), and the measured colour
    spread against the atmosphere's dispersion with or without the ADC."""
    from derot.core.capture.equipment import (
        dispersion_check as adc_check,
    )
    from derot.core.capture.equipment import (
        measured_barlow,
        record_scale,
        scale_check,
        session_optics,
    )

    o = session_optics(folder)
    if o is None:
        return None
    out: dict[str, Any] = {
        "setup": o.setup, "barlow_nominal": o.barlow, "adc": o.adc,
        "expected_arcsec_per_px": round(o.arcsec_per_px, 5), "notes": [],
    }  # fmt: skip
    scales = [s.arcsec_per_px for s in stacks if s.arcsec_per_px]
    if scales:
        sc = float(np.median(scales))
        out["measured_arcsec_per_px"] = round(sc, 5)
        out["barlow_measured"] = round(measured_barlow(o, sc), 3)
        w = scale_check(o, sc)
        if w:
            warnings.append(w)
        else:  # only a scale that fits the setup teaches its barlow
            record_scale(o, sc, str(folder))
    spreads = [s.rgb_spread_px for s in stacks if s.rgb_spread_px is not None]
    alts = [s.sky.altitude_deg for s in stacks if s.sky.altitude_deg is not None]
    elev = site.elevation_m if site else 0.0
    info, msg = adc_check(o, spreads, alts, elev)
    if info:
        out["dispersion"] = info
    if msg:
        (warnings if o.adc else out["notes"]).append(msg)
    return out


def finite(x: float) -> bool:
    return math.isfinite(x)
