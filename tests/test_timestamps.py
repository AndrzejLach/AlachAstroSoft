import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from derot.core.io.frames import ColorLayout
from derot.core.io.ser import write_ser
from derot.core.io.timestamps import (
    Instant,
    TimeSource,
    capture_time,
    time_from_filename,
)


def _dt(ts) -> datetime:
    return ts.time.to_datetime(timezone=UTC)


@pytest.mark.parametrize(
    ("name", "expected", "label"),
    [
        (
            "2026-11-08-2044_8-Saturn_pipp_lapl6_ap42_conv.tif",
            datetime(2026, 11, 8, 20, 44, 48),
            "winjupos",
        ),
        ("2026-11-08-2040.4-Saturn_conv.ims", datetime(2026, 11, 8, 20, 40, 24), "winjupos"),
        ("2026-11-08-2359_9-Jup.ser", datetime(2026, 11, 8, 23, 59, 54), "winjupos"),
        ("2026-11-08-0000_0-Jup.ser", datetime(2026, 11, 8, 0, 0, 0), "winjupos"),
        ("Jupiter_261108_204512_R.ser", datetime(2026, 11, 8, 20, 45, 12), "firecapture"),
        ("Saturn_20261108-204512.ser", datetime(2026, 11, 8, 20, 45, 12), "iso_compact"),
    ],
)
def test_filename_patterns(name: str, expected: datetime, label: str) -> None:
    ts = time_from_filename(Path("/data") / name)
    assert ts is not None
    assert ts.detail == label
    assert ts.source is TimeSource.FILENAME
    assert ts.instant is Instant.UNKNOWN
    assert _dt(ts) == expected.replace(tzinfo=UTC)


def test_sharpcap_uses_date_folder() -> None:
    ts = time_from_filename(Path("/caps/2026-11-08/Saturn/20_45_12.ser"))
    assert ts is not None and ts.detail == "sharpcap"
    assert _dt(ts) == datetime(2026, 11, 8, 20, 45, 12, tzinfo=UTC)


def test_sharpcap_without_date_folder_is_rejected() -> None:
    assert time_from_filename(Path("/caps/Saturn/20_45_12.ser")) is None


def test_invalid_date_is_skipped() -> None:
    assert time_from_filename(Path("2026-13-08-2044_8-x.tif")) is None


def test_no_pattern() -> None:
    assert time_from_filename(Path("saturn_final.png")) is None


def test_priority_ser_frames_beat_filename(tmp_path: Path) -> None:
    t0 = datetime(2026, 11, 8, 21, 0, 0, tzinfo=UTC)
    times = [t0 + timedelta(seconds=s) for s in (0, 30, 60)]
    path = tmp_path / "2026-11-08-2000_0-Saturn.ser"  # name says 20:00, frames say 21:00:30
    frames = [np.zeros((2, 2), np.uint8)] * 3
    write_ser(path, frames, layout=ColorLayout.MONO, bit_depth=8, timestamps=times)
    ts = capture_time(path)
    assert ts.source is TimeSource.SER_FRAMES
    assert ts.instant is Instant.MID
    assert abs((_dt(ts) - (t0 + timedelta(seconds=30))).total_seconds()) < 1e-3


def test_ser_header_used_without_trailer(tmp_path: Path) -> None:
    path = tmp_path / "noname.ser"
    write_ser(path, [np.zeros((2, 2), np.uint8)], layout=ColorLayout.MONO, bit_depth=8)
    # write_ser leaves the header time unset without timestamps -> falls back to mtime
    ts = capture_time(path)
    assert ts.source is TimeSource.MTIME and ts.uncertain


def test_fits_date_obs(tmp_path: Path) -> None:
    path = tmp_path / "2026-11-08-2000_0-x.fits"
    hdu = fits.PrimaryHDU(np.zeros((2, 2), np.uint16))
    hdu.header["DATE-OBS"] = "2026-11-08T20:45:30.500"
    hdu.writeto(path)
    ts = capture_time(path)
    assert ts.source is TimeSource.FITS_DATE_OBS
    assert _dt(ts) == datetime(2026, 11, 8, 20, 45, 30, 500000, tzinfo=UTC)


def test_mtime_fallback(tmp_path: Path) -> None:
    path = tmp_path / "final.png"
    path.write_bytes(b"x")
    when = datetime(2026, 11, 8, 22, 0, tzinfo=UTC).timestamp()
    os.utime(path, (when, when))
    ts = capture_time(path)
    assert ts.source is TimeSource.MTIME and ts.uncertain
    assert _dt(ts) == datetime(2026, 11, 8, 22, 0, tzinfo=UTC)
