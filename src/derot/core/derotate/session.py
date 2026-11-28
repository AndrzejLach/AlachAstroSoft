"""Load measured frames of a session and choose which frames go into each derotated image."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
from astropy.time import Time, TimeDelta

from derot.core.derotate.engine import DerotateOptions, DerotateResult, Frame, derotate, to_uint16
from derot.core.io.images import IMAGE_SUFFIXES, read_image
from derot.core.measure.model import Measurement, load_sidecar, save_sidecar, sidecar_path
from derot.core.measure.session import is_winjupos_derotated


@dataclass
class MeasuredImage:
    path: Path
    meas: Measurement


def find_measured(
    paths: list[Path], sidecar_dir: Path | None = None
) -> tuple[list[MeasuredImage], list[Path]]:
    """Images with a .derot.json sidecar (next to them or in sidecar_dir); returns (found, missing).
    WinJUPOS derotated outputs are ignored."""
    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.suffix.lower() in IMAGE_SUFFIXES)
        else:
            files.append(p)
    found, missing = [], []
    for f in files:
        if is_winjupos_derotated(f):
            continue
        sc = (sidecar_dir / sidecar_path(f).name) if sidecar_dir else sidecar_path(f)
        if sc.exists():
            m = load_sidecar(sc)
            if m.method != "derotated":
                found.append(MeasuredImage(f, m))
        else:
            missing.append(f)
    found.sort(key=lambda mi: mi.meas.time.jd)
    return found, missing


_HHMM = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?$")


def parse_reference(text: str, images: list[MeasuredImage]) -> Time:
    """'mid' (default), an ISO time, 'HH:MM[:SS]' on the session's date, or an image name."""
    times = [mi.meas.time for mi in images]
    if text in ("", "mid"):
        return times[0] + (times[-1] - times[0]) / 2
    m = _HHMM.match(text)
    if m:
        day = times[len(times) // 2].to_datetime(timezone=UTC).date()
        sec = float(m.group(3) or 0)
        dt = datetime(
            day.year, day.month, day.day, int(m.group(1)), int(m.group(2)), tzinfo=UTC
        ) + timedelta(seconds=sec)
        return Time(dt, scale="utc")
    for mi in images:
        if text in mi.path.name:
            return mi.meas.time
    return Time(text, scale="utc")


def choose_frames(
    images: list[MeasuredImage],
    epoch: Time,
    window_min: float | None = None,
    count: int | None = None,
) -> list[MeasuredImage]:
    dts = np.array([abs((mi.meas.time - epoch).sec) / 60.0 for mi in images])
    order = np.argsort(dts)
    chosen = [images[i] for i in order]
    if window_min is not None:
        chosen = [mi for mi, d in zip(chosen, dts[order], strict=True) if d <= window_min / 2]
    if count is not None:
        chosen = chosen[:count]
    return sorted(chosen, key=lambda mi: mi.meas.time.jd)


def series_epochs(images: list[MeasuredImage], window_min: float, every_min: float) -> list[Time]:
    t0, t1 = images[0].meas.time, images[-1].meas.time
    span = (t1 - t0).sec / 60.0
    if span <= window_min:
        return [t0 + (t1 - t0) / 2]
    n = int((span - window_min) // every_min) + 1
    return [t0 + TimeDelta((window_min / 2 + i * every_min) * 60.0, format="sec") for i in range(n)]


def output_name(planet: str, epoch: Time) -> str:
    """WinJUPOS-style name, so the time parses back: 2026-11-08-2045_8-Saturn_derot.tif"""
    dt = epoch.to_datetime(timezone=UTC)
    tenth = round((dt.second + dt.microsecond / 1e6) / 6.0)
    if tenth == 10:  # round up into the next minute
        dt = dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
        tenth = 0
    return f"{dt:%Y-%m-%d-%H%M}_{tenth}-{planet.capitalize()}_derot.tif"


def run_derotation(
    chosen: list[MeasuredImage],
    epoch: Time,
    opts: DerotateOptions,
    out_dir: Path,
    progress: Callable[[str], None] | None = None,
) -> tuple[Path, DerotateResult]:
    import tifffile

    frames = [Frame(read_image(mi.path).data, mi.meas, mi.path.name) for mi in chosen]
    res = derotate(frames, epoch, opts, progress)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / output_name(chosen[0].meas.target.value, epoch)
    data = to_uint16(res.image, frames[0].data)
    tifffile.imwrite(path, data, photometric="rgb" if data.ndim == 3 else "minisblack")
    res.measurement.image = path.name
    save_sidecar(res.measurement, path)
    path.with_name(path.name + ".derot-log.json").write_text(json.dumps(res.log, indent=1))
    return path, res
