"""Measure raw + sharpened stack pairs: fit on the sharpened twin, apply to the raw stack.

The twins share the crop (same dimensions, checked when pairing), so the measurement carries
over pixel for pixel. The capture time comes from the raw file; when the twin's own time
disagrees by more than a second, both sidecars are flagged for review.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

from derot.core.ephem.bodies import Planet
from derot.core.io.pairs import StackPair
from derot.core.io.timestamps import capture_time
from derot.core.measure.batch import ImageJob, SessionResult
from derot.core.measure.model import Measurement

TIME_TOLERANCE_S = 1.0


def pair_jobs(
    pairs: list[StackPair], planet: Planet | None, guess: Callable[[Path], Planet | None]
) -> tuple[list[ImageJob], dict[Path, str]]:
    """One job per pair: the sharpened twin (if any) is measured, at the raw file's time."""
    jobs, bad = [], {}
    for pr in pairs:
        pl = planet or guess(pr.primary) or guess(pr.measure_path)
        if pl is None:
            bad[pr.measure_path] = "cannot tell the planet (name it with --planet or in derot.toml)"
            continue
        ts = capture_time(pr.primary)
        src = ts.source.value + (" (uncertain)" if ts.uncertain else "")
        jobs.append(ImageJob(pr.measure_path, pl, ts.time, src))
    return jobs, bad


def raw_measurement(conv_m: Measurement, raw: Path, conv: Path) -> Measurement:
    m = copy.deepcopy(conv_m)
    m.image = raw.name
    m.measured_on = conv.name
    m.pair = conv.name
    return m


def transfer_to_raw(res: SessionResult, pairs: list[StackPair]) -> list[str]:
    """Add a measurement for every raw stack whose sharpened twin was measured (in place).
    Returns notes about time mismatches."""
    notes = []
    for pr in pairs:
        if not pr.paired or pr.conv not in res.measurements:
            continue
        assert pr.raw is not None and pr.conv is not None
        cm = res.measurements[pr.conv]
        cm.pair = pr.raw.name
        cm.measured_on = None
        dt = float((capture_time(pr.conv).time - capture_time(pr.raw).time).sec)
        if abs(dt) > TIME_TOLERANCE_S:
            cm.needs_review = True
            cm.fit["time_mismatch_s"] = round(dt, 2)
            notes.append(f"{pr.raw.name}: its sharpened twin's time differs by {dt:+.1f} s")
        res.measurements[pr.raw] = raw_measurement(cm, pr.raw, pr.conv)
    return notes


def measure_pairs(
    pairs: list[StackPair],
    progress: Callable[[str], None] | None = None,
    cancel: Any = None,
) -> SessionResult:
    """Measure on the sharpened twin of each pair; the raw twin gets the same measurement.
    ``cancel`` is a ``threading.Event`` (checked between fits)."""
    from derot.core.ephem.table import guess_planet
    from derot.core.measure.batch import measure_session
    from derot.core.measure.session import SessionSettings

    settings = SessionSettings.load(pairs[0].primary.parent)
    jobs, _bad = pair_jobs(pairs, settings.planet, guess_planet)
    res = measure_session(jobs, settings, progress=progress, cancel=cancel)
    res.groups.append({"time_notes": transfer_to_raw(res, pairs)})
    return res


def save_pair(m: Measurement, pr: StackPair) -> None:
    """Sidecars for both files of a pair (the raw one records where it was measured)."""
    from derot.core.measure.model import save_sidecar

    save_sidecar(m, pr.measure_path)
    if pr.paired:
        assert pr.raw is not None and pr.conv is not None
        m.pair = pr.raw.name
        save_sidecar(m, pr.conv)
        save_sidecar(raw_measurement(m, pr.raw, pr.conv), pr.raw)
