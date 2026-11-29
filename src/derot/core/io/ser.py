"""SER video reader/writer (Lucam Recorder format, spec v3).

Layout: 178-byte header, ``frame_count`` raw frames, optional trailer of ``frame_count``
int64 UTC timestamps (.NET ticks: 100 ns units since 0001-01-01).

Frames are memory-mapped and read lazily, so multi-GB files never sit in RAM.

Byte order note: the spec's ``LittleEndian`` flag is set inconsistently by capture programs
(many write 0 for little-endian data). All common Mac/Windows capture software writes
little-endian 16-bit samples, so we default to little-endian and ignore the flag unless the
caller overrides ``byteorder``.
"""

from __future__ import annotations

import os
import struct
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import TracebackType
from typing import Any, BinaryIO, Literal

import cv2
import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.io.frames import ColorLayout, Frame, ImageMeta

HEADER_SIZE = 178
FILE_ID = b"LUCAM-RECORDER"
_HEADER = struct.Struct("<14s7i40s40s40sqq")
assert _HEADER.size == HEADER_SIZE

_COLOR_ID_TO_LAYOUT: dict[int, ColorLayout] = {
    0: ColorLayout.MONO,
    8: ColorLayout.BAYER_RGGB,
    9: ColorLayout.BAYER_GRBG,
    10: ColorLayout.BAYER_GBRG,
    11: ColorLayout.BAYER_BGGR,
    100: ColorLayout.RGB,
    101: ColorLayout.RGB,  # BGR on disk, reordered to RGB on read
}
_LAYOUT_TO_COLOR_ID: dict[ColorLayout, int] = {
    ColorLayout.MONO: 0,
    ColorLayout.BAYER_RGGB: 8,
    ColorLayout.BAYER_GRBG: 9,
    ColorLayout.BAYER_GBRG: 10,
    ColorLayout.BAYER_BGGR: 11,
    ColorLayout.RGB: 100,
}

_TICKS_EPOCH = datetime(1, 1, 1, tzinfo=UTC)


def ticks_to_datetime(ticks: int) -> datetime:
    """Convert .NET ticks (100 ns since 0001-01-01) to an aware UTC datetime."""
    return _TICKS_EPOCH + timedelta(microseconds=ticks // 10)


def datetime_to_ticks(dt: datetime) -> int:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    delta = dt - _TICKS_EPOCH
    return (delta.days * 86_400 + delta.seconds) * 10_000_000 + delta.microseconds * 10


class SerError(ValueError):
    pass


class SerReader:
    """Lazy, memory-mapped reader for one SER file."""

    def __init__(self, path: str | Path, byteorder: Literal["<", ">"] = "<") -> None:
        self.path = Path(path)
        with self.path.open("rb") as fh:
            raw = fh.read(HEADER_SIZE)
        if len(raw) < HEADER_SIZE:
            raise SerError(f"{self.path}: file shorter than the SER header")
        (
            file_id,
            self.lu_id,
            self.color_id,
            self.little_endian_flag,
            width,
            height,
            depth,
            frame_count,
            observer,
            instrument,
            telescope,
            dt_local,
            dt_utc,
        ) = _HEADER.unpack(raw)
        if file_id != FILE_ID:
            raise SerError(f"{self.path}: not a SER file (id {file_id!r})")
        if self.color_id not in _COLOR_ID_TO_LAYOUT:
            raise SerError(f"{self.path}: unsupported ColorID {self.color_id}")
        layout = _COLOR_ID_TO_LAYOUT[self.color_id]
        self._bgr = self.color_id == 101
        self._fd: int | None = None
        self.observer = _cstr(observer)
        self.instrument = _cstr(instrument)
        self.telescope = _cstr(telescope)
        self.header_datetime_local_ticks: int = dt_local
        self.header_datetime_utc_ticks: int = dt_utc

        bytes_per_sample = 1 if depth <= 8 else 2
        self.frame_size = width * height * layout.planes * bytes_per_sample
        file_size = self.path.stat().st_size
        data_end = HEADER_SIZE + frame_count * self.frame_size
        if data_end > file_size:
            # Truncated capture (e.g. software crash): keep the complete frames only.
            frame_count = (file_size - HEADER_SIZE) // self.frame_size
            data_end = HEADER_SIZE + frame_count * self.frame_size

        dtype = np.dtype(np.uint8) if bytes_per_sample == 1 else np.dtype(f"{byteorder}u2")
        shape: tuple[int, ...] = (frame_count, height, width)
        if layout.planes == 3:
            shape = (*shape, 3)
        self._frames: NDArray[Any] | None = (
            np.memmap(self.path, dtype=dtype, mode="r", offset=HEADER_SIZE, shape=shape)
            if frame_count > 0
            else None
        )

        trailer_bytes = file_size - data_end
        self._timestamps_ticks: NDArray[np.int64] | None = None
        if frame_count > 0 and trailer_bytes >= 8 * frame_count:
            ticks = np.fromfile(self.path, dtype="<i8", count=frame_count, offset=data_end)
            if np.all(ticks > 0):
                self._timestamps_ticks = ticks

        self.meta = ImageMeta(
            path=self.path,
            width=width,
            height=height,
            bit_depth=depth,
            layout=layout,
            frame_count=frame_count,
            header={
                "color_id": self.color_id,
                "little_endian_flag": self.little_endian_flag,
                "observer": self.observer,
                "instrument": self.instrument,
                "telescope": self.telescope,
            },
        )

    # -- context manager -------------------------------------------------------------------
    def __enter__(self) -> SerReader:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._frames = None
        if getattr(self, "_fd", None) is not None:
            os.close(self._fd)  # type: ignore[arg-type]
            self._fd = None

    # -- frames ----------------------------------------------------------------------------
    def __len__(self) -> int:
        return self.meta.frame_count

    def frame(self, index: int) -> Frame:
        """Return frame ``index`` as an in-memory copy in native byte order, RGB channel order.

        One pread per frame (streaming through the memory map faulted page by page, several
        times slower than the disk)."""
        if self._frames is None or not 0 <= index < len(self):
            raise IndexError(f"frame {index} out of range (0..{len(self) - 1})")
        fr = self._frames
        if self._fd is None:
            self._fd = os.open(self.path, os.O_RDONLY)
        buf = os.pread(self._fd, self.frame_size, HEADER_SIZE + index * self.frame_size)
        data = np.frombuffer(buf, dtype=fr.dtype).reshape(fr.shape[1:]).astype(self.meta.dtype)
        if self._bgr:
            data = np.asarray(cv2.cvtColor(data, cv2.COLOR_BGR2RGB))
        return Frame(data=data, meta=self.meta, index=index)

    def __iter__(self) -> Iterator[Frame]:
        for i in range(len(self)):
            yield self.frame(i)

    # -- time ------------------------------------------------------------------------------
    @property
    def has_frame_timestamps(self) -> bool:
        return self._timestamps_ticks is not None

    def frame_times(self) -> Time | None:
        """Per-frame UTC times from the trailer, or None if the file has none."""
        if self._timestamps_ticks is None:
            return None
        return Time([ticks_to_datetime(int(t)) for t in self._timestamps_ticks], scale="utc")

    def header_time_utc(self) -> Time | None:
        """The header's DateTime_UTC (usually capture start), or None if unset."""
        if self.header_datetime_utc_ticks <= 0:
            return None
        return Time(ticks_to_datetime(self.header_datetime_utc_ticks), scale="utc")


def _cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("latin-1").strip()


def write_ser(
    path: str | Path,
    frames: Sequence[NDArray[Any]] | Iterator[NDArray[Any]],
    *,
    layout: ColorLayout,
    bit_depth: int,
    timestamps: Sequence[datetime] | None = None,
    observer: str = "",
    instrument: str = "",
    telescope: str = "",
) -> int:
    """Stream frames into a SER file. Frames may be a generator. Returns the frame count.

    RGB frames are written as ColorID 100 (RGB order). 16-bit samples are written little-endian.
    """
    path = Path(path)
    count = 0
    width = height = 0
    with path.open("wb") as fh:
        fh.write(b"\x00" * HEADER_SIZE)  # placeholder until we know the frame count
        for arr in frames:
            arr = np.asarray(arr)
            if count == 0:
                height, width = arr.shape[:2]
            if arr.shape[:2] != (height, width):
                raise SerError("all frames must have the same size")
            dtype = "<u1" if bit_depth <= 8 else "<u2"
            fh.write(np.ascontiguousarray(arr, dtype=dtype).tobytes())
            count += 1
        if timestamps is not None:
            if len(timestamps) != count:
                raise SerError("timestamps must match the frame count")
            fh.write(np.array([datetime_to_ticks(t) for t in timestamps], dtype="<i8").tobytes())
        start = timestamps[0] if timestamps else None
        utc_ticks = datetime_to_ticks(start) if start else 0
        _write_header(
            fh,
            layout,
            width,
            height,
            bit_depth,
            count,
            observer,
            instrument,
            telescope,
            utc_ticks,
        )
    return count


def _write_header(
    fh: BinaryIO,
    layout: ColorLayout,
    width: int,
    height: int,
    bit_depth: int,
    count: int,
    observer: str,
    instrument: str,
    telescope: str,
    utc_ticks: int,
) -> None:
    fh.seek(0)
    fh.write(
        _HEADER.pack(
            FILE_ID,
            0,
            _LAYOUT_TO_COLOR_ID[layout],
            0,
            width,
            height,
            bit_depth,
            count,
            observer.encode("latin-1")[:40],
            instrument.encode("latin-1")[:40],
            telescope.encode("latin-1")[:40],
            utc_ticks,
            utc_ticks,
        )
    )
