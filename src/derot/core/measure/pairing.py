"""Measure raw + sharpened stack pairs: fit on the sharpened twin, apply to the raw stack.

The twins share the crop (same dimensions, checked when pairing), so the measurement carries
over pixel for pixel. The capture time comes from the raw file; when the twin's own time
disagrees by more than a second, both sidecars are flagged for review.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path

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
