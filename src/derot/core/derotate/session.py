"""Load measured frames of a session and choose which frames go into each derotated image."""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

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
    selected: bool = True
    why: str = ""  # reason a frame is left out (or "included by you")

    @property
    def tag(self) -> str:
        """Short frame name: the HHMM_T time code if present, else the file stem."""
        m = re.search(r"\d{4}-\d{2}-\d{2}-(\d{4}[_.]?\d)", self.path.name)
        return m.group(1).replace(".", "_") if m else self.path.stem


@dataclass
class FrameSelection:
    """Which frames go into derotation. Stored in the folder's derot.toml under [derotate]."""

    exclude: list[str] = field(default_factory=list)  # frame tags or name parts you left out
    include: list[str] = field(default_factory=list)  # frames you forced in (beat the auto rule)
    min_sharpness: float = 0.5  # auto: leave out frames below this share of the best frame
    drop_flagged: bool = True  # auto: leave out frames Measure flagged for review

    @classmethod
    def load(cls, folder: Path) -> FrameSelection:
        f = folder / "derot.toml"
        if not f.exists():
            return cls()
        with f.open("rb") as fh:
            raw = tomllib.load(fh).get("derotate", {})
        return cls(
            exclude=list(raw.get("exclude", [])),
            include=list(raw.get("include", [])),
            min_sharpness=float(raw.get("min_sharpness", 0.5)),
            drop_flagged=bool(raw.get("drop_flagged", True)),
        )

    def save(self, folder: Path) -> Path:
        """Write [derotate] into derot.toml, keeping everything else in the file."""
        f = folder / "derot.toml"
        data: dict[str, Any] = {}
        if f.exists():
            with f.open("rb") as fh:
                data = tomllib.load(fh)
        data["derotate"] = {
            "exclude": sorted(set(self.exclude)),
            "include": sorted(set(self.include)),
            "min_sharpness": self.min_sharpness,
            "drop_flagged": self.drop_flagged,
        }
        f.write_text(_dump_toml(data))
        return f


def _toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    return json.dumps(str(v))


def _dump_toml(data: dict[str, Any]) -> str:
    lines = [f"{k} = {_toml_value(v)}" for k, v in data.items() if not isinstance(v, dict)]
    for k, v in data.items():
        if isinstance(v, dict):
            lines += ["", f"[{k}]"] + [f"{kk} = {_toml_value(vv)}" for kk, vv in v.items()]
    return "\n".join(lines).lstrip() + "\n"


def _matches(mi: MeasuredImage, keys: list[str]) -> bool:
    return any(k and (k == mi.tag or k in mi.path.name) for k in keys)


def apply_selection(images: list[MeasuredImage], sel: FrameSelection) -> None:
    """Mark each frame selected or not (your include/exclude lists win over the auto rule).
    Frames without a sharpness score get one computed here."""
    missing = [mi for mi in images if "sharpness_raw" not in mi.meas.fit]
    if missing:
        from derot.core.measure.sharpness import sharpness

        for mi in missing:
            mi.meas.fit["sharpness_raw"] = sharpness(read_image(mi.path).data, mi.meas)
    best = max((float(mi.meas.fit["sharpness_raw"]) for mi in images), default=0.0)
    for mi in images:
        rel = float(mi.meas.fit["sharpness_raw"]) / best if best > 0 else 0.0
        mi.meas.fit["sharpness"] = round(rel, 3)
        q = mi.meas.quality if mi.meas.quality is not None else 0.7
        mi.meas.fit["weight"] = round(q * rel, 4)
        if _matches(mi, sel.include):
            mi.selected, mi.why = True, "included by you"
        elif _matches(mi, sel.exclude):
            mi.selected, mi.why = False, "left out by you"
        elif sel.drop_flagged and mi.meas.needs_review:
            mi.selected, mi.why = False, "flagged in Measure"
        elif rel < sel.min_sharpness:
            mi.selected, mi.why = False, f"sharpness {rel:.0%} of best"
        else:
            mi.selected, mi.why = True, ""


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
    images = [mi for mi in images if mi.selected]
    if not images:
        return []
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
