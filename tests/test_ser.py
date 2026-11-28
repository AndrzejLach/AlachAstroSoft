from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from derot.core.io.frames import ColorLayout
from derot.core.io.ser import (
    HEADER_SIZE,
    SerError,
    SerReader,
    datetime_to_ticks,
    ticks_to_datetime,
    write_ser,
)

T0 = datetime(2026, 11, 8, 20, 45, 0, 123456, tzinfo=UTC)


def _frames(n: int, shape: tuple[int, ...], dtype: type, seed: int = 0) -> list[np.ndarray]:
    rng = np.random.default_rng(seed)
    hi = 255 if dtype is np.uint8 else 4095
    return [rng.integers(0, hi, size=shape, dtype=dtype) for _ in range(n)]


def test_ticks_roundtrip() -> None:
    assert ticks_to_datetime(datetime_to_ticks(T0)) == T0
    assert ticks_to_datetime(0) == datetime(1, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("layout", "depth", "shape", "dtype"),
    [
        (ColorLayout.MONO, 8, (6, 7), np.uint8),
        (ColorLayout.MONO, 12, (6, 7), np.uint16),
        (ColorLayout.BAYER_RGGB, 8, (6, 8), np.uint8),
        (ColorLayout.BAYER_GBRG, 16, (6, 8), np.uint16),
        (ColorLayout.RGB, 8, (6, 7, 3), np.uint8),
        (ColorLayout.RGB, 16, (6, 7, 3), np.uint16),
    ],
)
def test_roundtrip_frames(tmp_path: Path, layout: ColorLayout, depth: int, shape, dtype) -> None:
    frames = _frames(5, shape, dtype)
    path = tmp_path / "a.ser"
    assert write_ser(path, iter(frames), layout=layout, bit_depth=depth, observer="me") == 5
    with SerReader(path) as ser:
        assert len(ser) == 5
        assert ser.meta.layout is layout
        assert ser.meta.bit_depth == depth
        assert (ser.meta.height, ser.meta.width) == shape[:2]
        assert ser.observer == "me"
        assert not ser.has_frame_timestamps
        assert ser.frame_times() is None
        for i, f in enumerate(ser):
            assert f.index == i
            assert f.data.dtype == dtype
            np.testing.assert_array_equal(f.data, frames[i])


def test_frame_timestamps(tmp_path: Path) -> None:
    times = [T0 + timedelta(milliseconds=10 * i) for i in range(4)]
    path = tmp_path / "t.ser"
    write_ser(
        path, _frames(4, (4, 4), np.uint8), layout=ColorLayout.MONO, bit_depth=8, timestamps=times
    )
    with SerReader(path) as ser:
        assert ser.has_frame_timestamps
        ft = ser.frame_times()
        assert ft is not None
        got = [t.to_datetime(timezone=UTC) for t in ft]
        assert all(abs((g - e).total_seconds()) < 1e-6 for g, e in zip(got, times, strict=True))
        start = ser.header_time_utc()
        assert start is not None
        assert abs((start.to_datetime(timezone=UTC) - T0).total_seconds()) < 1e-6


def test_bgr_is_reordered(tmp_path: Path) -> None:
    frame = np.zeros((2, 2, 3), np.uint8)
    frame[..., 0] = 10  # on disk: B
    frame[..., 2] = 30  # on disk: R
    path = tmp_path / "bgr.ser"
    write_ser(path, [frame], layout=ColorLayout.RGB, bit_depth=8)
    raw = bytearray(path.read_bytes())
    raw[18:22] = (101).to_bytes(4, "little")  # ColorID -> BGR
    path.write_bytes(bytes(raw))
    with SerReader(path) as ser:
        f = ser.frame(0)
    assert f.data[0, 0, 0] == 30 and f.data[0, 0, 2] == 10


def test_truncated_file_keeps_complete_frames(tmp_path: Path) -> None:
    path = tmp_path / "trunc.ser"
    write_ser(path, _frames(3, (4, 4), np.uint8), layout=ColorLayout.MONO, bit_depth=8)
    data = path.read_bytes()
    path.write_bytes(data[: HEADER_SIZE + 16 * 2 + 5])  # 2 full frames + partial
    with SerReader(path) as ser:
        assert len(ser) == 2


def test_frames_are_lazy_memmap(tmp_path: Path) -> None:
    path = tmp_path / "lazy.ser"
    write_ser(path, _frames(3, (4, 4), np.uint8), layout=ColorLayout.MONO, bit_depth=8)
    with SerReader(path) as ser:
        assert isinstance(ser._frames, np.memmap)


def test_not_a_ser(tmp_path: Path) -> None:
    path = tmp_path / "x.ser"
    path.write_bytes(b"\x00" * 200)
    with pytest.raises(SerError):
        SerReader(path)


def test_index_out_of_range(tmp_path: Path) -> None:
    path = tmp_path / "a.ser"
    write_ser(path, _frames(1, (2, 2), np.uint8), layout=ColorLayout.MONO, bit_depth=8)
    with SerReader(path) as ser, pytest.raises(IndexError):
        ser.frame(1)
