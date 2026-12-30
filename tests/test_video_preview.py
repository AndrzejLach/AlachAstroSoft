"""Frame preview of a capture (Stack tab, "All frames"): right frame, colour, levels, times."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest

from derot.core.io.avi import write_avi
from derot.core.io.frames import ColorLayout
from derot.core.io.ser import write_ser
from derot.service import video_api
from derot.service.api import ApiError
from tests.test_stack_service import _ser_night

T0 = datetime(2026, 12, 12, 20, 10, tzinfo=UTC)


def _decode(png: bytes) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
    return img[..., ::-1] if img.ndim == 3 else img


@pytest.fixture(autouse=True)
def _closed():  # type: ignore[no-untyped-def]
    yield
    video_api.close()


def _ramp(n: int, dtype: type = np.uint8, top: int = 200) -> list[np.ndarray]:
    """Flat frames, each brighter than the last; the last one at ``top``."""
    return [np.full((20, 30), top * (i + 1) // n, dtype) for i in range(n)]


def test_frames_keep_the_captures_levels(tmp_path: Path) -> None:
    """Frame i is frame i, and a dim (clouded) frame stays dim: one white level per capture."""
    p = tmp_path / "a.ser"
    write_ser(p, _ramp(10, np.uint16, 4000), layout=ColorLayout.MONO, bit_depth=12)
    means = [_decode(video_api.frame_png(str(p), i)).mean() for i in range(10)]
    assert means == pytest.approx([25.5 * (i + 1) for i in range(10)], abs=0.6)
    for bad in (-1, 10):
        with pytest.raises(ApiError):
            video_api.frame_png(str(p), bad)


def test_colour_ser_and_avi(tmp_path: Path) -> None:
    rgb = np.zeros((20, 30, 3), np.uint8)
    rgb[...] = (200, 100, 50)
    mosaic = np.empty((20, 30), np.uint8)
    mosaic[0::2, 0::2], mosaic[1::2, 1::2] = 200, 50
    mosaic[0::2, 1::2] = mosaic[1::2, 0::2] = 100
    ser, avi = tmp_path / "a.ser", tmp_path / "b.avi"
    write_ser(ser, [mosaic] * 3, layout=ColorLayout.BAYER_RGGB, bit_depth=8)
    write_avi(avi, [rgb] * 3)
    for p in (ser, avi):
        img = _decode(video_api.frame_png(str(p), 1))
        assert img.shape == (20, 30, 3)
        assert img[10, 15] == pytest.approx([255, 127.5, 63.75], abs=1), p.name


def test_info_times_and_changed_file(tmp_path: Path) -> None:
    p = tmp_path / "a.ser"
    ts = [T0 + timedelta(seconds=0.02 * i) for i in range(5)]
    write_ser(p, _ramp(5), layout=ColorLayout.MONO, bit_depth=8, timestamps=ts)
    r = video_api.info(str(p))
    assert (r["frames"], r["width"], r["height"], r["fps"]) == (5, 30, 20, 50.0)
    assert r["start_utc"].startswith("2026-12-12T20:10:00")
    assert r["offsets_s"] == pytest.approx([0, 0.02, 0.04, 0.06, 0.08], abs=1e-3)
    assert r["quality"] is None and r["crop"] is None
    write_ser(p, _ramp(7), layout=ColorLayout.MONO, bit_depth=8)
    assert video_api.info(str(p))["frames"] == 7  # never the old file
    assert video_api.info(str(p))["offsets_s"] is None


def test_unreadable_captures_are_refused(tmp_path: Path) -> None:
    (tmp_path / "x.ser").write_bytes(b"nothing")
    (tmp_path / "x.mp4").write_bytes(b"nothing")
    for name in ("x.ser", "x.mp4", "missing.avi"):
        with pytest.raises(ApiError):
            video_api.info(str(tmp_path / name))
    empty = tmp_path / "empty.ser"  # a recording that never got a frame
    write_ser(empty, [np.zeros((8, 8), np.uint8)], layout=ColorLayout.MONO, bit_depth=8)
    raw = bytearray(empty.read_bytes()[:178])
    raw[38:42] = bytes(4)
    empty.write_bytes(raw)
    assert video_api.info(str(empty))["frames"] == 0
    with pytest.raises(ApiError):
        video_api.frame_png(str(empty), 0)


def test_analysed_capture_centres_and_grades(tmp_path: Path) -> None:
    from derot.core.stack.pipeline import StackJob, ingested
    from derot.core.stack.quality import GradeOptions, grade

    cap = _ser_night(tmp_path / "Saturn" / "2026-12-12Z")[0]
    whole = _decode(video_api.frame_png(str(cap), 3, centre=True))  # not analysed: whole frame
    job = StackJob(cap, grade=GradeOptions(keep_pct=50))
    ing = ingested(job)
    # a frame without the planet keeps the size and the last place it was seen
    path = job.root / "ingest" / f"{cap.name}.ingest.json"
    ing.frames[3].reason = "planet missing"
    ing.save(path)
    grade(ing, job.grade).save(job.root / "ingest" / f"{cap.name}.grade.json")
    r = video_api.info(str(cap))  # the analysis is picked up without reopening by hand
    json.dumps(r, allow_nan=False)
    assert r["crop"] == ing.crop and r["rejected"][3] == "planet missing"
    assert max(q for q in r["quality"] if q is not None) == 100 and r["quality"][3] is None
    assert len(r["quality"]) == len(r["kept"]) == 12 and 0 < sum(r["kept"]) < 12
    shapes = {_decode(video_api.frame_png(str(cap), i, centre=True)).shape for i in range(12)}
    assert shapes == {(ing.crop, ing.crop, 3)}
    assert _decode(video_api.frame_png(str(cap), 3)).shape == whole.shape
