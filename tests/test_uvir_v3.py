"""Venus UV + IR, V3 (docs/design/venus-uvir.md): colour map from the UV and IR maps, the
venus-uvir night preset, the app's endpoints."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from derot.core.batch.presets import resolve
from derot.core.ephem.bodies import Planet
from derot.core.maps.build import PlanetMap
from derot.core.venus import filters as fl
from derot.core.venus.compose import ComposeOptions
from derot.core.venus.uvir_maps import WHITE_PCT, map_white, mix_maps
from tests.test_venus_uvir import NIGHT, _night


def pmap(img: np.ndarray, cov: np.ndarray, system: str = "Clouds") -> PlanetMap:
    h, w = img.shape[:2]
    lon = np.linspace(359.75, 0.25, w)
    lat = np.linspace(89.75, -89.75, h)
    return PlanetMap(img.astype(np.float32), cov.astype(np.float32), lon, lat, system,
                     Planet.VENUS, {"system": system, "frames": []})  # fmt: skip


def test_colour_map_mixes_where_both_filters_saw() -> None:
    rng = np.random.default_rng(0)
    h, w = 40, 80
    uv_img = 0.5 + 0.5 * rng.random((h, w))
    ir_img = 2.0 * (0.4 + 0.6 * rng.random((h, w)))  # another scale: levels make it equal
    cov_uv = np.zeros((h, w))
    cov_uv[:, 10:60] = 1.0
    cov_ir = np.zeros((h, w))
    cov_ir[:, 30:70] = 1.0
    uv, ir = pmap(uv_img * (cov_uv > 0), cov_uv), pmap(ir_img * (cov_ir > 0), cov_ir)
    m = mix_maps(uv, ir, ComposeOptions(lum="none"))
    u = uv.image / map_white(uv)
    i = ir.image / map_white(ir)
    both = (slice(None), slice(32, 58))
    assert np.allclose(m.image[both][..., 0], i[both], atol=1e-5)
    assert np.allclose(m.image[both][..., 1], 0.5 * i[both] + 0.5 * u[both], atol=1e-5)
    assert np.allclose(m.image[both][..., 2], u[both], atol=1e-5)
    uv_only = (slice(None), slice(12, 28))
    assert np.allclose(m.image[uv_only][..., 0], u[uv_only])  # grey UV
    assert np.allclose(m.image[uv_only][..., 0], m.image[uv_only][..., 2])
    assert (m.image[:, 62:] == 0).all()  # IR only: blank (UV gives the brightness)
    assert m.seen.sum() == (cov_uv > 0).sum()
    assert m.log["uvir"]["both_seen_pct"] == pytest.approx(100 * 30 / 80, abs=0.5)
    assert np.percentile(u[cov_uv > 0], WHITE_PCT) == pytest.approx(1.0)


def test_colour_map_brightness_is_uv() -> None:
    rng = np.random.default_rng(1)
    cov = np.ones((20, 40))
    uv = pmap(0.3 + 0.7 * rng.random((20, 40)), cov)
    ir = pmap(0.3 + 0.7 * rng.random((20, 40)), cov)
    m = mix_maps(uv, ir)
    y = m.image @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    assert np.allclose(y, uv.image / map_white(uv), atol=1e-4)


def test_colour_map_refuses_other_grids_or_systems() -> None:
    cov = np.ones((20, 40))
    with pytest.raises(ValueError, match="grid"):
        mix_maps(pmap(np.ones((20, 40)), cov), pmap(np.ones((10, 20)), np.ones((10, 20))))
    with pytest.raises(ValueError, match="system"):
        mix_maps(pmap(np.ones((20, 40)), cov), pmap(np.ones((20, 40)), cov, "IAU"))


def test_preset_waits_for_confirmed_filters(tmp_path: Path) -> None:
    from derot.core.batch.night import process_night

    _night(tmp_path / "AS_P25")
    events: list[dict] = []
    rep = process_night([tmp_path], resolve("venus-uvir"), emit=events.append)
    asked = [e for e in events if e["kind"] == "needs-filters"]
    assert len(asked) == 1 and len(asked[0]["rows"]) == len(NIGHT)
    assert {r["tag"]: r["suggestion"] for r in asked[0]["rows"]} == {
        t: f for t, (f, _) in NIGHT.items()
    }
    assert not (tmp_path / "AS_P25" / "filters").exists()  # nothing taken unconfirmed
    assert not (tmp_path / "AS_P25" / "derot.toml").exists()
    assert rep.groups[0]["needs_filters"] and not rep.errors
    assert any("not confirmed" in n for n in rep.notes)


def test_night_roots_for_every_layout(tmp_path: Path) -> None:
    from derot.core.batch.night import discover
    from derot.core.batch.uvir import night_roots

    night = tmp_path / "AS_P25"
    _night(night)
    rows = fl.classify(night)
    assign = fl.resolved(rows)
    fl.save_config(night, assign)
    fl.split_folder(night, rows, assign)
    groups, _ = discover([tmp_path], resolve("venus-uvir"))
    roots, untagged = night_roots(groups)
    assert roots == [night] and untagged == []


def test_service_status_table_and_save(tmp_path: Path) -> None:
    from derot.service import uvir_api as api
    from derot.service.api import ApiError

    night = tmp_path / "AS_P25"
    _night(night)
    st = api.status({"folder": str(night)})
    assert st["venus"] and st["layout"] == "untagged"
    table = api.filter_table({"folder": str(night)})
    assert [r["tag"] for r in table["rows"]] == list(NIGHT)
    assert all(len(r["files"]) == 2 for r in table["rows"])
    assign = {t: f for t, (f, _) in NIGHT.items()}
    assign["1816_0"] = None  # left out
    res = api.save_filters({"folder": str(night), "assign": assign})
    assert set(res["dirs"]) == {"UV", "IR"}
    st = api.status({"folder": str(night)})
    assert st["layout"] == "tagged" and st["root"] == str(night)
    assert len(st["filters"]) == 2 * (len(NIGHT) - 1)
    assert api.status({"folder": str(night / "filters" / "IR")})["root"] == str(night)
    table = api.filter_table({"folder": str(night)})
    assert {r["tag"]: r["filter"] for r in table["rows"]}["1806_0"] == "UV"
    with pytest.raises(ApiError):
        api.save_filters({"folder": str(night), "assign": {"1800_0": "XX"}})
    with pytest.raises(ApiError):
        api.save_filters({"folder": str(night), "assign": {"9999_9": "UV"}})


def test_service_ghost_picture(tmp_path: Path) -> None:
    import cv2

    from derot.core.venus.ghost import deghost_folder
    from derot.service import uvir_api as api
    from tests.test_venus_uvir import SKY, _write, ghosted, venus

    for tag, (flt, off) in NIGHT.items():
        if flt == "IR":
            _write(tmp_path / "ir", tag, venus(blur=2.0) + SKY)
        else:
            _write(tmp_path / "uv", tag, ghosted(-off, -int(off * 0.8), 0.3)[0])
    deghost_folder(tmp_path / "uv")
    table = api.ghost_table({"folder": str(tmp_path / "uv")})
    assert len(table["stacks"]) == 10 and all(r["ok"] for r in table["stacks"])
    png = api.ghost_png({"path": table["stacks"][0]["path"]})
    img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[0] == img.shape[1] and img.shape[0] >= 480
    log = json.loads((tmp_path / "uv" / "deghost" / "deghost.json").read_text())
    assert table["stacks"][0]["name"] in log["stacks"]
