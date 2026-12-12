"""App endpoints for CLI features: save a night preset, WinJUPOS import, own reference map."""

from __future__ import annotations

import tomllib
from pathlib import Path

import numpy as np
import pytest

from derot.core.batch import presets as presets_mod
from derot.service import extras_api
from derot.service.api import ApiError


def test_save_preset_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEROT_PRESETS", str(tmp_path / "presets"))
    r = extras_api.save_preset(
        {
            "name": "My Jupiter",
            "title": "Jupiter, 10 min",
            "base": "series-20m",
            "values": {"every_min": 10.0},
        }
    )
    assert r["name"] == "my-jupiter"
    raw = tomllib.loads(Path(r["file"]).read_text())
    assert raw["every_min"] == 10.0 and raw["title"] == "Jupiter, 10 min"
    p = presets_mod.available()["my-jupiter"]
    assert p.every_min == 10.0 and p.title == "Jupiter, 10 min"


def test_save_preset_refuses_bad_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEROT_PRESETS", str(tmp_path / "presets"))
    for body in (
        {"name": "single-mid"},  # a built-in
        {"name": "../x"},
        {"name": "ok", "values": {"no_such_key": 1}},
        {"name": "ok", "values": {"mode": "sideways"}},
    ):
        with pytest.raises(ApiError):
            extras_api.save_preset(body)
    assert not (tmp_path / "presets" / "ok.toml").exists()


def test_winjupos_import_empty_and_missing(tmp_path: Path) -> None:
    assert extras_api.import_winjupos_folder(str(tmp_path)) == {
        "imported": 0,
        "files": [],
        "skipped": [],
    }
    with pytest.raises(ApiError):
        extras_api.import_winjupos_folder(str(tmp_path / "nope"))


def test_winjupos_import_real(tmp_path: Path) -> None:
    import shutil

    src = next(Path("testdata").glob("*/*/winjupos"), None)
    if src is None or not any(src.glob("*.ims")):
        pytest.skip("no WinJUPOS .ims in testdata/")
    night = src.parent
    raw = night / "raw"
    if not raw.exists():
        pytest.skip("no images beside the .ims")
    work = tmp_path / "night"
    shutil.copytree(
        night, work, symlinks=True, ignore=shutil.ignore_patterns("measurements", "derotated")
    )
    r = extras_api.import_winjupos_folder(str(work))
    assert r["imported"] + len(r["skipped"]) == len(list(work.rglob("*.ims")))


def test_add_refmap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import cv2

    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(tmp_path / "support"))
    pic = tmp_path / "mymap.png"
    img = np.zeros((90, 180, 3), np.uint8)
    img[40:50] = 200
    cv2.imwrite(str(pic), img)
    r = extras_api.add_refmap({"picture": str(pic), "planet": "jupiter", "system": "II"})
    assert Path(r["map"]).exists()
    with pytest.raises(ApiError):
        extras_api.add_refmap({"picture": str(tmp_path / "none.png"), "planet": "jupiter"})
