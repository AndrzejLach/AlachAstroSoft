"""Stack tab endpoints with SER captures (owner: "SER files are not opened in the Stack tab").

SER files like the app's own recorder writes them (RGGB 8 bit, UTC per frame, ``.ser.capture.json``
beside them) must list, preview and analyse, from their folder and opened as a single file.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from derot.core.io.frames import ColorLayout
from derot.core.io.ser import write_ser
from derot.service import session_api, stack_api
from derot.service.api import ApiError
from tests.test_stack import seeing_frames


def _rggb(rgb: np.ndarray) -> np.ndarray:
    m = np.empty(rgb.shape[:2], rgb.dtype)
    m[0::2, 0::2] = rgb[0::2, 0::2, 0]
    m[0::2, 1::2] = rgb[0::2, 1::2, 1]
    m[1::2, 0::2] = rgb[1::2, 0::2, 1]
    m[1::2, 1::2] = rgb[1::2, 1::2, 2]
    return m


def _ser_night(folder: Path, n: int = 12) -> list[Path]:
    """Two recordings like the app's recorder makes (one with an upper-case suffix)."""
    folder.mkdir(parents=True)
    frames, _ = seeing_frames(n)
    t0 = datetime(2026, 12, 12, 20, 10, tzinfo=UTC)
    caps = []
    for name in ("2026-12-12-2010_0-Saturn.ser", "2026-12-12-2012_0-Saturn.SER"):
        p = folder / name
        write_ser(
            p,
            [_rggb(np.asarray(f)) for f in frames],
            layout=ColorLayout.BAYER_RGGB,
            bit_depth=8,
            timestamps=[t0 + timedelta(seconds=0.01 * i) for i in range(n)],
            instrument="ZWO ASI462MC",
        )
        (folder / f"{name}.capture.json").write_text(json.dumps({"frames": n, "gain": 360}))
        caps.append(p)
    (folder / ".2026-12-12-2014_0-Saturn.ser").write_bytes(b"x")  # hidden: never a capture
    return sorted(caps)


def test_ser_folder_session_lists_and_previews(tmp_path: Path) -> None:
    night = tmp_path / "Saturn" / "2026-12-12Z"
    caps = _ser_night(night)
    s = session_api.status(str(night))
    assert s["kind"] == "captures" and s["steps"]["capture"]["count"] == 2
    assert s["capture"] is None
    r = stack_api.captures(str(night))
    assert [c["path"] for c in r["captures"]] == [str(c) for c in caps]
    assert r["selected"] is None
    png = stack_api.frame_png(str(caps[0]))
    assert png[:4] == b"\x89PNG"


def test_single_ser_file_opens_its_session(tmp_path: Path) -> None:
    night = tmp_path / "Saturn" / "2026-12-12Z"
    caps = _ser_night(night)
    s = session_api.status(str(caps[1]))
    assert s["root"] == str(night) and s["kind"] == "captures" and s["capture"] == str(caps[1])
    r = stack_api.captures(str(caps[1]))
    assert r["folder"] == str(night) and r["selected"] == str(caps[1])
    assert len(r["captures"]) == 2
    json.dumps(s), json.dumps(r)
    with pytest.raises(ApiError):
        stack_api.captures(str(night / "2026-12-12-2010_0-Saturn.ser.capture.json"))


def test_ser_capture_analysed(tmp_path: Path) -> None:
    """Ingest + grade of a SER capture (the Stack tab's Analyse), times from the SER frames."""
    from derot.core.stack.pipeline import StackJob, ingested
    from derot.core.stack.quality import GradeOptions, grade

    night = tmp_path / "Saturn" / "2026-12-12Z"
    cap = _ser_night(night)[0]
    job = StackJob(cap, grade=GradeOptions(keep_pct=50))
    ing = ingested(job)
    grade(ing, job.grade).save(job.root / "ingest" / f"{cap.name}.grade.json")
    info = next(c for c in stack_api.captures(str(night))["captures"] if c["path"] == str(cap))
    assert info["ingested"] and info["graded"] and info["frames"] == 12
    assert "ser" in (info["times"] or "").lower()
    assert stack_api.frame_png(str(cap))[:4] == b"\x89PNG"
