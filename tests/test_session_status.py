"""The app's step bar: where a session stands, read from the folder tree."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import tifffile

from derot.service.api import ApiError
from derot.service.session_api import resolve, status


def _stack(d: Path, name: str) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    tifffile.imwrite(p, np.zeros((8, 8), np.uint16))
    return p


def test_captures_only(tmp_path: Path) -> None:
    (tmp_path / "2026-11-27-1958_2-Saturn.ser").write_bytes(b"x")
    s = status(str(tmp_path))
    assert s["kind"] == "captures"
    assert s["steps"]["capture"]["state"] == "done"
    assert s["steps"]["stack"]["state"] == "todo"
    assert s["next"] == "stack"


def test_stacks_measured_and_derotated(tmp_path: Path) -> None:
    (tmp_path / "a.ser").write_bytes(b"x")
    st = tmp_path / "stacks" / "AS_P25"
    for t in ("2026-11-27-2000_0-Saturn_lapl6_ap40.tif", "2026-11-27-2002_0-Saturn_lapl6_ap40.tif"):
        _stack(st, t)
    root, stacks, caps = resolve(st)
    assert root == tmp_path and stacks == st and len(caps) == 1
    s = status(str(tmp_path))
    assert s["stacks"] == str(st)
    assert s["steps"]["stack"]["count"] == 2
    assert s["steps"]["measure"]["state"] == "todo"
    assert s["next"] == "measure"
    der = st / "derotated"
    _stack(der, "2026-11-27-2001_0-Saturn_derot.tif")
    _stack(der, "2026-11-27-2001_0-Saturn_derot_proc.tif")
    s = status(str(st))
    assert s["steps"]["derotate"]["count"] == 1
    assert s["steps"]["process"]["state"] == "done"
    assert s["steps"]["process"]["newest"].endswith("_proc.tif")


def test_plain_stacks_folder(tmp_path: Path) -> None:
    _stack(tmp_path, "2026-11-27-2000_0-Saturn_lapl6_ap40.tif")
    s = status(str(tmp_path))
    assert s["kind"] == "stacks"
    assert s["stacks"] == str(tmp_path)
    assert s["steps"]["stack"]["state"] == "done"
    json.dumps(s)  # plain JSON


def test_not_a_folder(tmp_path: Path) -> None:
    with pytest.raises(ApiError):
        status(str(tmp_path / "missing"))
