"""Find the UTC time of an image or video.

Sources, in priority order (CLAUDE.md):
  1. SER per-frame timestamps (mid-point of first and last frame)
  2. SER header DateTime_UTC (capture start)
  3. FITS DATE-OBS (used as-is: whether it marks start or mid varies between programs)
  4. File-name patterns (FireCapture / WinJUPOS style, SharpCap)
  5. File modification time -> flagged uncertain

File-name times are assumed to be UT. Whether a name marks the start or the middle of a capture
depends on the capture software settings, so it is recorded as ``Instant.UNKNOWN``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from pathlib import Path

from astropy.time import Time

from derot.core.io.images import FITS_SUFFIXES


class TimeSource(Enum):
    SER_FRAMES = "ser_frame_timestamps"
    SER_HEADER = "ser_header"
    FITS_DATE_OBS = "fits_date_obs"
    FILENAME = "filename"
    MTIME = "file_mtime"


class Instant(Enum):
    """Which moment of the capture the time refers to."""

    START = "start"
    MID = "mid"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class TimeStamp:
    time: Time  # UTC
    source: TimeSource
    instant: Instant
    uncertain: bool = False
    detail: str = ""  # e.g. which file-name pattern matched

    @property
    def iso(self) -> str:
        return str(self.time.utc.isot)


# --- file-name patterns ---------------------------------------------------------------------

_Parser = Callable[[re.Match[str], Path], datetime | None]


def _winjupos(m: re.Match[str], _path: Path) -> datetime:
    # YYYY-MM-DD-HHMM_T or YYYY-MM-DD-HHMM.T, T = tenths of a minute
    y, mo, d, h, mi, t = (int(g) for g in m.groups())
    return datetime(y, mo, d, h, mi, tzinfo=UTC) + timedelta(seconds=6 * t)


def _yymmdd_hhmmss(m: re.Match[str], _path: Path) -> datetime:
    yy, mo, d, h, mi, s = (int(g) for g in m.groups())
    return datetime(2000 + yy, mo, d, h, mi, s, tzinfo=UTC)


def _iso_compact(m: re.Match[str], _path: Path) -> datetime:
    y, mo, d, h, mi, s = (int(g) for g in m.groups())
    return datetime(y, mo, d, h, mi, s, tzinfo=UTC)


_DATE_IN_PATH = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")


def _sharpcap(m: re.Match[str], path: Path) -> datetime | None:
    # SharpCap: <date folder>/<target>/HH_MM_SS(.ser|...) or HH_MM_SS_<suffix>
    h, mi, s = (int(g) for g in m.groups())
    for part in reversed(path.parent.parts):
        dm = _DATE_IN_PATH.search(part)
        if dm:
            y, mo, d = (int(g) for g in dm.groups())
            return datetime(y, mo, d, h, mi, s, tzinfo=UTC)
    return None


# Ordered: most specific first. Each regex is matched against the file name only.
FILENAME_PATTERNS: list[tuple[str, re.Pattern[str], _Parser]] = [
    (
        "winjupos",
        re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})[_.](\d)(?!\d)"),
        _winjupos,
    ),
    (
        "iso_compact",  # 20261108-204512 or 20261108_204512
        re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})[-_T](\d{2})(\d{2})(\d{2})(?!\d)"),
        _iso_compact,
    ),
    (
        "firecapture",  # YYMMDD_HHMMSS
        re.compile(r"(?<!\d)(\d{2})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?!\d)"),
        _yymmdd_hhmmss,
    ),
    (
        "sharpcap",  # HH_MM_SS with the date taken from a parent folder
        re.compile(r"^(\d{2})_(\d{2})_(\d{2})(?!\d)"),
        _sharpcap,
    ),
]


def time_from_filename(path: str | Path) -> TimeStamp | None:
    path = Path(path)
    name = path.name
    for label, rx, parse in FILENAME_PATTERNS:
        for m in rx.finditer(name):
            try:
                dt = parse(m, path)
            except ValueError:  # e.g. month 13: not a date, try the next match or pattern
                continue
            # a placeholder date (PIPP writes 0001-01-01-0000_0- for captures without one)
            if dt is not None and dt.year >= 1900:
                return TimeStamp(
                    Time(dt, scale="utc"), TimeSource.FILENAME, Instant.UNKNOWN, detail=label
                )
    return None


# --- per-format sources ---------------------------------------------------------------------


def time_from_ser(path: str | Path) -> TimeStamp | None:
    from derot.core.io.ser import SerReader

    with SerReader(path) as ser:
        times = ser.frame_times()
        if times is not None and len(times) > 0:
            mid = times[0] + (times[-1] - times[0]) / 2
            return TimeStamp(
                mid,
                TimeSource.SER_FRAMES,
                Instant.MID,
                detail=f"{len(times)} frames, span {(times[-1] - times[0]).sec:.1f} s",
            )
        start = ser.header_time_utc()
        if start is not None:
            return TimeStamp(start, TimeSource.SER_HEADER, Instant.START)
    return None


def time_from_fits(path: str | Path) -> TimeStamp | None:
    from astropy.io import fits

    header = fits.getheader(path)
    value = header.get("DATE-OBS")
    if not value:
        return None
    t = Time(str(value), format="isot", scale="utc")
    return TimeStamp(t, TimeSource.FITS_DATE_OBS, Instant.UNKNOWN, detail="DATE-OBS")


def time_from_mtime(path: str | Path) -> TimeStamp:
    mtime = Path(path).stat().st_mtime
    t = Time(datetime.fromtimestamp(mtime, tz=UTC), scale="utc")
    return TimeStamp(t, TimeSource.MTIME, Instant.UNKNOWN, uncertain=True)


def capture_time(path: str | Path) -> TimeStamp:
    """Best available UTC time for a file, following the CLAUDE.md priority order."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".ser":
        ts = time_from_ser(path)
        if ts is not None:
            return ts
    if suffix in FITS_SUFFIXES:
        ts = time_from_fits(path)
        if ts is not None:
            return ts
    ts = time_from_filename(path)
    if ts is not None:
        return ts
    return time_from_mtime(path)
