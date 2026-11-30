"""ASICap capture logs (``<capture>.AVI.txt`` / ``.SER.txt``) and the UTC time of every frame.

The log is ``key = value`` lines after a ``[camera]`` header. Its ``StartCapture`` and
``EndCapture`` carry a ``Z`` but are, in the owner's logs, the **local** time: on 2026-11-27
``StartCapture = 21:08:37.430Z`` with ``TimeZone = +1`` belongs to a file named
``2026-11-27-2008_6`` (20:08.6 UT); on 2025-08-05 ``TimeZone = +2`` shows the same offset in
summer. So the UT start is decided like this:

1. if the file name has a UT stamp (``YYYY-MM-DD-HHMM_T``), take whichever reading of the log
   (as written, or minus TimeZone) agrees with it to the minute;
2. without a stamp, assume the known ASICap behaviour (local time) and say so.

Frame *i* of *n* is timed at the middle of its slot: start + (i + 0.5) x (end - start) / n.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import astropy.units as u
import numpy as np
from astropy.time import Time

from derot.core.io.timestamps import time_from_filename

_TZ = re.compile(r"^([+-])?(\d{1,2})(?::?(\d{2}))?$")


@dataclass
class CaptureLog:
    path: Path
    camera: str = ""
    fields: dict[str, str] = field(default_factory=dict)
    start_written: datetime | None = None  # as written in the log (labelled UTC)
    end_written: datetime | None = None
    tz_hours: float = 0.0

    @property
    def bayer(self) -> str | None:
        """RGGB / GRBG / GBRG / BGGR when the data is raw Bayer (Debayer Type in the log)."""
        b = self.fields.get("Debayer Type", "").upper()
        return b if b in ("RGGB", "GRBG", "GBRG", "BGGR") else None

    @property
    def colour_format(self) -> str:
        return self.fields.get("Colour Format", "")

    @property
    def frame_count(self) -> int | None:
        v = self.fields.get("FrameCount")
        return int(v) if v and v.isdigit() else None

    @property
    def exposure_ms(self) -> float | None:
        m = re.match(r"([\d.]+)\s*ms", self.fields.get("Exposure", ""))
        return float(m.group(1)) if m else None

    @property
    def gain(self) -> float | None:
        v = self.fields.get("Gain")
        try:
            return float(v) if v is not None else None
        except ValueError:
            return None


def _parse_time(text: str) -> datetime | None:
    t = text.strip().rstrip("Z")
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(t, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def read_capture_log(path: str | Path) -> CaptureLog:
    p = Path(path)
    log = CaptureLog(p)
    for line in p.read_text(errors="replace").splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            log.camera = line[1:-1]
            continue
        if "=" not in line:
            continue
        k, v = (s.strip() for s in line.split("=", 1))
        log.fields[k] = v
    log.start_written = _parse_time(log.fields.get("StartCapture", ""))
    log.end_written = _parse_time(log.fields.get("EndCapture", ""))
    m = _TZ.match(log.fields.get("TimeZone", "").strip())
    if m:
        sign = -1.0 if m.group(1) == "-" else 1.0
        log.tz_hours = sign * (int(m.group(2)) + int(m.group(3) or 0) / 60.0)
    return log


def log_for(capture: str | Path) -> CaptureLog | None:
    """The ASICap log next to a capture (``<name>.txt``), if any."""
    p = Path(capture)
    txt = p.with_name(p.name + ".txt")
    return read_capture_log(txt) if txt.exists() else None


@dataclass
class CaptureTimes:
    start: Time  # UTC
    end: Time
    note: str  # how the log was read

    def frame_times(self, n: int) -> Time:
        """UTC of each of n frames (middle of its slot)."""
        dt = (self.end - self.start).sec / max(n, 1)
        return self.start + (np.arange(n) + 0.5) * dt * u.s


def capture_times(log: CaptureLog, capture: str | Path | None = None) -> CaptureTimes | None:
    """UT start/end of a capture from its log, checked against the file name's UT stamp."""
    if log.start_written is None or log.end_written is None:
        return None
    shift = timedelta(hours=log.tz_hours)
    written = (log.start_written, log.end_written)
    local = (log.start_written - shift, log.end_written - shift)
    stamp = time_from_filename(capture) if capture is not None else None
    if stamp is not None and stamp.source.value == "filename":
        ref = stamp.time.to_datetime(timezone=UTC)
        cands = [(written, "log time is UTC (matches the file name)")]
        if log.tz_hours:
            cands.append(
                (local, f"log time is local, TimeZone {log.tz_hours:+g} h (matches the file name)")
            )
        best = min(cands, key=lambda c: abs((c[0][0] - ref).total_seconds()))
        if abs((best[0][0] - ref).total_seconds()) <= 90:
            (s, e), note = best
            return CaptureTimes(Time(s, scale="utc"), Time(e, scale="utc"), note)
        # the name disagrees with both readings: trust the name for the start, keep the duration
        dur = log.end_written - log.start_written
        return CaptureTimes(
            Time(ref, scale="utc"),
            Time(ref + dur, scale="utc"),
            "file-name UT; the log's start time disagrees with it",
        )
    s, e = local if log.tz_hours else written
    note = (
        f"assumed local time, TimeZone {log.tz_hours:+g} h (ASICap writes local time with Z)"
        if log.tz_hours
        else "log time (TimeZone 0)"
    )
    return CaptureTimes(Time(s, scale="utc"), Time(e, scale="utc"), note)


def ut_stamp(log: CaptureLog, capture: str | Path | None = None) -> str:
    """YYYY-MM-DD-HHMM_T of the UT start (T = tenths of a minute), as ASICap names files."""
    times = capture_times(log, capture)
    if times is None:
        raise ValueError(f"{log.path.name}: no start time")
    d = times.start.to_datetime(timezone=UTC)
    return f"{d:%Y-%m-%d-%H%M}_{int(d.second // 6)}"
