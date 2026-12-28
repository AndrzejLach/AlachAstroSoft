"""Post-processing of planet maps (core/postprocess/mapmode.py): the seen part of the map is
the planet, longitude wraps, unseen stays unseen, and the globe uses the processed map."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import tifffile

from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.maps.build import MapOptions, graphic_to_centric, map_grid
from derot.core.maps.globe import find_map, levels, load_map, texture
from derot.core.measure.synth import spotty_texture
from derot.core.postprocess import mapmode, ops
from derot.core.postprocess.recipe import Recipe, resolve
from derot.core.postprocess.run import list_images, process_file

TEX = spotty_texture()
K = PLANETS[Planet.JUPITER].polar_radius_km / PLANETS[Planet.JUPITER].equatorial_radius_km


def surface(res: float = 0.5) -> np.ndarray:
    """A colourful synthetic map (RGB, 0..1), every pixel seen."""
    lon, lat = map_grid(MapOptions(res_deg=res))
    lon2, lat2 = np.meshgrid(lon, lat)
    g = TEX(lon2, graphic_to_centric(lat2, K)).astype(np.float32)
    g = 0.15 + 0.6 * g / max(float(g.max()), 1e-6)
    rgb = np.stack([g * 1.05, g, g * 0.85], axis=2)
    return np.clip(rgb, 0, 1).astype(np.float32)


def write_map(
    folder: Path, img: np.ndarray, name: str = "2026-03-08-2017_0-Jupiter_map_II"
) -> Path:
    """A map as `derot map` writes it: 16-bit TIFF, .map.json, PNG and polar views."""
    folder.mkdir(parents=True, exist_ok=True)
    tif = folder / f"{name}.tif"
    tifffile.imwrite(tif, ops.from_float(img, 65535.0), photometric="rgb")
    log = {"planet": "jupiter", "system": "II", "lon_increasing": "left", "grid": True}
    (folder / f"{name}.map.json").write_text(json.dumps(log))
    for extra in ("", "_north", "_south"):
        (folder / f"{name}{extra}.png").write_bytes(b"")
    for pole in ("north", "south"):
        tifffile.imwrite(folder / f"{name}_{pole}.tif", np.zeros((8, 8, 3), np.uint16))
    (folder / f"{name}_coverage.png").write_bytes(b"")
    return tif


def sharpen() -> Recipe:
    r = Recipe.neutral()
    r.wavelets.enabled = True
    r.wavelets.gains = [1.0, 2.5, 2.0, 1.5, 1.0, 1.0]
    r.wavelets.layers = "classic"
    return r


def test_fill_continues_the_seen_part_smoothly() -> None:
    img = surface()
    seen = np.zeros(img.shape[:2], bool)
    seen[:, 100:500] = True
    filled = mapmode.fill_unseen(img * seen[..., None], seen)
    assert np.array_equal(filled[seen], img[seen])  # seen pixels untouched
    # just outside the seen edge the fill continues the edge's brightness (no step to zero)
    edge, beyond = filled[:, 499].mean(), filled[:, 501].mean()
    assert abs(beyond - edge) < 0.05 * edge


def test_sharpening_wraps_around_longitude() -> None:
    """Rolling the map in longitude and processing gives the rolled result: no seam at 0/360."""
    img = surface()
    w = img.shape[1]
    r = sharpen()
    a = mapmode.apply_map(r, img, Planet.JUPITER)
    b = np.roll(mapmode.apply_map(r, np.roll(img, w // 2, axis=1), Planet.JUPITER), -w // 2, axis=1)
    band = slice(img.shape[0] // 4, 3 * img.shape[0] // 4)  # away from the mirrored poles
    diff = np.abs(a[band] - b[band])
    assert diff.max() < 2e-3, diff.max()
    assert np.abs(a - img).mean() > 5e-3  # it did sharpen


def test_unseen_stays_unseen_and_edges_do_not_ring() -> None:
    img = surface()
    seen = np.zeros(img.shape[:2], bool)
    seen[60:300, 150:450] = True
    src = img * seen[..., None]
    out = mapmode.apply_map(sharpen(), src, Planet.JUPITER)
    assert np.all(out[~seen] == 0)
    assert np.all(out[seen].max(axis=1) > 0)
    # at the seen edge the sharpened map stays close to the input (no dark/bright rim)
    edge = np.zeros_like(seen)
    edge[60:300, 150:153] = edge[60:300, 447:450] = True
    assert np.abs(out[edge] - src[edge]).mean() < 0.01


def test_auto_on_a_map_has_no_sky_and_no_disc_steps() -> None:
    img = surface()
    r = Recipe()
    r.background.enabled = r.moons.enabled = r.levels.enabled = True
    r.deconv.enabled, r.deconv.psf = True, "auto"
    w = mapmode.MapWork(img)
    with ops.fixed_mask(w.fixed):
        res, facts = resolve(r, w.img, None, Planet.JUPITER)
    assert not res.background.enabled and not res.moons.enabled
    assert res.deconv.psf == "gaussian"
    assert res.levels.black == 0.0
    assert facts["radius_px"] == pytest.approx(img.shape[1] / (2 * np.pi))


def test_process_file_writes_a_processed_map(tmp_path: Path) -> None:
    img = surface()
    seen = np.ones(img.shape[:2], bool)
    seen[:, :200] = False  # a night that saw part of the planet
    tif = write_map(tmp_path / "maps", img * seen[..., None])
    target, _, facts = process_file(tif, sharpen(), new_version=True)
    assert target.name == f"{tif.stem}_proc.tif" and facts["map"]
    out = tifffile.imread(target)
    assert np.all(out[~seen] == 0) and np.all(out[seen].max(axis=1) > 0)
    log = json.loads(mapmode.map_json(target).read_text())
    assert log["processed"] and log["processed_from"] == tif.name
    assert log["display_balance"] is None
    for extra in (".png", "_north.tif", "_north.png", "_south.tif", "_south.png"):
        assert target.with_name(target.stem + extra).exists(), extra
    assert target.with_name(target.name + ".process.json").exists()
    # polar views at the map's own brightness (not clipped to white)
    north = tifffile.imread(target.with_name(target.stem + "_north.tif"))
    lit = north[north.max(axis=2) > 0]
    assert lit.size and np.median(lit) < 0.9 * 65535
    assert abs(np.median(lit) - np.median(out[seen])) < 0.25 * np.median(out[seen])
    # the processed map is a map again: the globe uses it, at its own levels
    m = load_map(target)
    assert levels(m) == (0.0, 65535.0)  # load_map reads 16-bit counts
    assert np.array_equal(m.seen, seen)
    assert find_map(tmp_path, processed=True) == target
    assert find_map(tmp_path, processed=False) == tif
    assert find_map(tmp_path) == tif
    assert find_map(target, processed=False) == tif
    t2, _, _ = process_file(tif, sharpen(), new_version=True)
    assert t2.name == f"{tif.stem}_proc_v2.tif"
    assert mapmode.newest_processed(tif) == t2
    assert find_map(tif, processed=True) == t2
    assert texture(t2).name == f"{t2.stem}_texture.png"


def test_maps_folder_lists_only_the_maps(tmp_path: Path) -> None:
    tif = write_map(tmp_path / "maps", surface())
    assert list_images(tmp_path / "maps") == [tif]
    process_file(tif, sharpen())
    assert list_images(tmp_path / "maps") == [tif]


def test_process_service_opens_renders_and_saves_a_map(tmp_path: Path) -> None:
    from derot.service import process_api

    img = surface()
    seen = np.ones(img.shape[:2], bool)
    seen[:, 500:] = False
    tif = write_map(tmp_path / "maps", img * seen[..., None])
    assert process_api.files(str(tmp_path / "maps"))["files"] == [str(tif)]
    o = process_api.open_image(str(tif))
    assert o["map"] and set(o["skip_steps"]) == {"background", "moons", "frame"}
    assert o["planet"] == "jupiter" and o["planet_rect"] is None
    rec = sharpen().to_dict()
    assert process_api.render(str(tif), rec, 0.5)[:4] == b"\x89PNG"
    assert process_api.render(str(tif), rec, 1.0)[:4] == b"\x89PNG"
    a = process_api.auto(str(tif), Recipe().to_dict(), keep_manual=False)
    assert not a["recipe"]["background"]["enabled"]
    saved = Path(process_api.save(str(tif), rec)["target"])
    assert saved.exists() and mapmode.is_map(saved)


def test_globe_info_reports_the_processed_map(tmp_path: Path) -> None:
    from derot.service.map_api import globe_info, map_previews

    tif = write_map(tmp_path / "maps", surface())
    target, _, _ = process_file(tif, sharpen())
    assert set(map_previews(target)) == {"cyl", "north", "south"}
    i = globe_info({"map": str(tif)})  # no mid time in this log: neutral geometry
    assert i["processed"] and i["has_processed"] and i["original"] == str(tif)
    assert i["map"] == str(target) and i["previews"]["cyl"].endswith("_proc.png")
    j = globe_info({"map": str(tif), "processed": False})
    assert not j["processed"] and j["map"] == str(tif) and j["has_processed"]
    from derot.service.map_api import map_versions

    v = map_versions({"map": str(tif)})
    assert v["map"] == str(target) and v["previews"]["north"].endswith("_proc_north.png")
    assert map_versions({"map": str(tif), "processed": False})["previews"]["cyl"].endswith("II.png")
