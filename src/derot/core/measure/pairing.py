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


def twin_measurement(measured_m: Measurement, twin: Path, measured: Path) -> Measurement:
    """The measurement copied to the other file of a pair (it records where it was measured)."""
    m = copy.deepcopy(measured_m)
    m.image = twin.name
    m.measured_on = measured.name
    m.pair = measured.name
    return m


def raw_measurement(conv_m: Measurement, raw: Path, conv: Path) -> Measurement:
    return twin_measurement(conv_m, raw, conv)


def transfer_to_raw(res: SessionResult, pairs: list[StackPair]) -> list[str]:
    """Add a measurement for the twin of every measured file of a pair (in place): normally the
    raw stack gets its sharpened twin's; with [pairing] measure = "raw" the other way round.
    Returns notes about time mismatches."""
    notes = []
    for pr in pairs:
        twin = pr.twin
        if twin is None or pr.measure_path not in res.measurements:
            continue
        assert pr.raw is not None and pr.conv is not None
        cm = res.measurements[pr.measure_path]
        cm.pair = twin.name
        cm.measured_on = None
        dt = float((capture_time(pr.conv).time - capture_time(pr.raw).time).sec)
        if abs(dt) > TIME_TOLERANCE_S:
            cm.needs_review = True
            cm.fit["time_mismatch_s"] = round(dt, 2)
            notes.append(f"{pr.raw.name}: its sharpened twin's time differs by {dt:+.1f} s")
        res.measurements[twin] = twin_measurement(cm, twin, pr.measure_path)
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
    twin = pr.twin
    if twin is not None:
        m.pair = twin.name
        save_sidecar(m, pr.measure_path)
        save_sidecar(twin_measurement(m, twin, pr.measure_path), twin)
