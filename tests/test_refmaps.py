"""Public reference maps (docs/design/simulation.md, S6): catalogue rules, conversion to the
project's map convention, checked download, and the simulation picking a reference map up."""

from __future__ import annotations

import hashlib
import io
import json
import os
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import tifffile
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.maps.build import graphic_to_centric
from derot.core.maps.globe import load_map
from derot.core.measure.synth import spotty_texture
from derot.core.simulate import refmaps

TEX = spotty_texture()


def _source(planet: Planet, conv: refmaps.SourceConvention, w: int = 1440) -> np.ndarray:
    """A picture laid out in the source convention, painted from the known texture."""
    h = w // 2
    k = PLANETS[planet].polar_radius_km / PLANETS[planet].equatorial_radius_km
    step = 360.0 / w * (1.0 if conv.lon_increasing == "right" else -1.0)
    if conv.centres_on_edges:
        lon_num = (conv.lon_left_edge + np.arange(w + 1) * step) % 360.0
        lat = conv.lat_top - np.arange(h + 1) * (conv.lat_top - conv.lat_bottom) / h
    else:
        lon_num = (conv.lon_left_edge + (np.arange(w) + 0.5) * step) % 360.0
        lat = conv.lat_top - (np.arange(h) + 0.5) * (conv.lat_top - conv.lat_bottom) / h
    lon_planet = refmaps._planet_lon(lon_num, conv.lon_positive, planet)
    lat_c = lat if conv.lat_type == "planetocentric" else graphic_to_centric(lat, k)
    lo, la = np.meshgrid(lon_planet, lat_c)
    return TEX(lo, la).astype(np.float32)


def _truth(planet: Planet, m: refmaps.PlanetMap) -> np.ndarray:
    k = PLANETS[planet].polar_radius_km / PLANETS[planet].equatorial_radius_km
    lo, la = np.meshgrid(m.lon, m.lat)
    return TEX(lo, graphic_to_centric(la, k)).astype(np.float32)


CONVS = [
    # OPAL-like: west longitudes growing to the left from 360 at the left edge, planetocentric
    refmaps.SourceConvention("III", "west", "left", 360.0, "planetocentric", 90.0, -90.0),
    # east-positive numbers growing to the right from -180, planetographic
    refmaps.SourceConvention("III", "east", "right", 180.0, "planetographic", 90.0, -90.0),
    # pixel centres on the edges (721 x 361 at 0.5 deg), west longitudes growing to the right
    refmaps.SourceConvention("III", "west", "right", 0.0, "planetographic", 90.0, -90.0, True),
]


# -- 17: conversion -------------------------------------------------------------------------


@pytest.mark.parametrize("conv", CONVS)
@pytest.mark.parametrize("planet", [Planet.JUPITER, Planet.URANUS])
def test_conversion_lands_every_feature_at_its_longitude_and_latitude(
    planet: Planet, conv: refmaps.SourceConvention
) -> None:
    m = refmaps.convert(_source(planet, conv), planet, conv, res_deg=0.5)
    truth = _truth(planet, m)
    inner = np.abs(m.lat) < 80  # bilinear sampling near the poles is coarse in longitude
    err = np.abs(m.image - truth)[inner]
    assert np.median(err) < 0.01 * float(truth.max())
    corr = np.corrcoef(m.image[inner].ravel(), truth[inner].ravel())[0, 1]
    assert corr > 0.99
    # and it really is laid out the project's way: longitude growing to the left
    assert m.lon[0] > m.lon[1]


def test_untrusted_latitudes_are_left_unseen() -> None:
    conv = replace(CONVS[0], lat_valid_min=-10.0, lat_valid_max=40.0)
    m = refmaps.convert(_source(Planet.JUPITER, conv), Planet.JUPITER, conv, res_deg=1.0)
    k = PLANETS[Planet.JUPITER].polar_radius_km / PLANETS[Planet.JUPITER].equatorial_radius_km
    lat_c = graphic_to_centric(m.lat, k)
    assert not m.seen[(lat_c < -11) | (lat_c > 41)].any()
    assert m.seen[(lat_c > -9) & (lat_c < 39)].all()


def test_partial_latitude_range_leaves_the_rest_unseen() -> None:
    conv = replace(CONVS[0], lat_top=60.0, lat_bottom=-60.0)
    m = refmaps.convert(_source(Planet.JUPITER, conv), Planet.JUPITER, conv, res_deg=1.0)
    k = PLANETS[Planet.JUPITER].polar_radius_km / PLANETS[Planet.JUPITER].equatorial_radius_km
    lat_c = graphic_to_centric(m.lat, k)
    assert not m.seen[np.abs(lat_c) > 61].any()
    assert m.seen[np.abs(lat_c) < 59].all()


# -- 18: catalogue + checked download -------------------------------------------------------


def test_catalogue_entries_are_complete_or_not_downloadable() -> None:
    entries = refmaps.catalogue()
    assert entries and len({e.id for e in entries}) == len(entries)
    for e in entries:
        assert e.credit and e.licence and e.url.startswith("https://")
        assert e.pinned == (not e.problems()), e.id


def test_every_planet_has_a_downloadable_map() -> None:
    have = {e.planet for e in refmaps.catalogue() if not e.problems()}
    assert have == set(Planet)


# Solar System Scope textures: left edge 180 W, east longitude growing to the right
SSS = refmaps.SourceConvention("IAU", "east", "right", -180.0, "planetocentric", 90.0, -90.0)


@pytest.mark.parametrize("planet", [Planet.MARS, Planet.MERCURY, Planet.VENUS])
def test_solar_system_scope_layout_lands_features_right(planet: Planet) -> None:
    m = refmaps.convert(_source(planet, SSS), planet, SSS, res_deg=0.5)
    truth = _truth(planet, m)
    inner = np.abs(m.lat) < 80
    assert np.corrcoef(m.image[inner].ravel(), truth[inner].ravel())[0, 1] > 0.99
    entry = refmaps.entries_for(planet)[0]
    c = entry.convention
    assert c is not None and (c.lon_positive, c.lon_increasing, c.lon_left_edge) == (
        "east",
        "right",
        -180.0,
    )


def test_one_filter_maps_get_the_planets_colour_and_limits(tmp_path: Path) -> None:
    tint = refmaps.planet_tint(Planet.URANUS)
    assert tint is not None and tint.max() == pytest.approx(1.0)
    assert tint[2] > tint[0] and tint[1] > tint[0]  # cyan: blue and green over red
    assert refmaps.planet_tint(Planet.MERCURY) is None  # no palette: left grey
    conv = refmaps.SourceConvention("IAU", "east", "left", 360.0, "planetographic", 90.0, -90.0)
    m = refmaps.convert(np.full((180, 360), 0.8, np.float32), Planet.URANUS, conv, res_deg=1.0)
    tif = refmaps.write_converted(
        m, tmp_path, "opal-uranus-2026a", {"refmap_id": "opal-uranus-2026a"}
    )
    got = load_map(tif)
    assert got.image.ndim == 3 and got.image.shape[2] == 3
    lat = np.asarray(got.lat)
    assert not got.seen[lat < 7.5].any() and got.seen[lat > 8.5].all()  # Uranus trusted from 8 N
    px = got.image[np.argmin(np.abs(lat - 45)), 0]
    assert px[2] > px[0] and px.max() == pytest.approx(65535, rel=0.02)  # white = the map's top


def _png_bytes(a: np.ndarray) -> bytes:
    import cv2

    ok, buf = cv2.imencode(".png", np.clip(a * 255, 0, 255).astype(np.uint8))
    assert ok
    return buf.tobytes()


def _entry(data: bytes, **kw: object) -> refmaps.RefMapEntry:
    base = dict(
        id="test-jupiter",
        planet=Planet.JUPITER,
        title="Test Jupiter",
        source="test",
        page="https://example.org",
        url="https://example.org/test.png",
        credit="test credit",
        licence="CC0",
        pinned=True,
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        epoch="2026-11-01T00:00:00",
        convention=CONVS[0],
    )
    base.update(kw)
    return refmaps.RefMapEntry(**base)  # type: ignore[arg-type]


def test_fetch_checks_converts_and_keeps_the_map(tmp_path: Path) -> None:
    src = _source(Planet.JUPITER, CONVS[0], 720)
    data = _png_bytes(src / src.max())
    progress: list[float | None] = []
    tif = refmaps.fetch(
        _entry(data), tmp_path, lambda _m, f: progress.append(f), lambda _u: io.BytesIO(data), 0.5
    )
    log = json.loads(tif.with_name(tif.name.removesuffix(".tif") + ".map.json").read_text())
    assert log["credit"] == "test credit" and log["mid_time"] == "2026-11-01T00:00:00"
    m = load_map(tif)
    assert m.system == "III" and m.planet is Planet.JUPITER and m.image.shape == (360, 720)
    truth = _truth(Planet.JUPITER, m)
    inner = np.abs(m.lat) < 80
    assert np.corrcoef(m.image[inner].ravel(), truth[inner].ravel())[0, 1] > 0.98
    assert progress and progress[-1] is None
    (it,) = refmaps.installed(Planet.JUPITER, tmp_path)
    assert it.ok
    # a changed file on disk is noticed (and not used by the simulation)
    tifffile.imwrite(tif, np.zeros((360, 720), np.uint16))
    assert not refmaps.installed(Planet.JUPITER, tmp_path)[0].ok
    assert refmaps.remove("test-jupiter", tmp_path)
    assert not refmaps.installed(Planet.JUPITER, tmp_path)


@pytest.mark.parametrize(
    "bad", [dict(sha256="0" * 64), dict(size=10), dict(pinned=False), dict(convention=None)]
)
def test_fetch_refuses_and_keeps_nothing(tmp_path: Path, bad: dict[str, object]) -> None:
    data = _png_bytes(np.ones((10, 20), np.float32))
    with pytest.raises(ValueError):
        refmaps.fetch(_entry(data, **bad), tmp_path, opener=lambda _u: io.BytesIO(data))
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_user_map_is_added_with_its_conventions(tmp_path: Path) -> None:
    src = _source(Planet.URANUS, CONVS[1], 720)
    pic = tmp_path / "my map.tif"
    tifffile.imwrite(pic, (src / src.max() * 60000).astype(np.uint16))
    tif = refmaps.add_map(pic, Planet.URANUS, CONVS[1], None, dest=tmp_path / "store", res_deg=0.5)
    (it,) = refmaps.installed(Planet.URANUS, tmp_path / "store")
    assert it.ok and it.log["kind"] == "user" and it.tif == tif


# -- 19: the simulation takes a reference map after the user's own -------------------------


def test_simulation_uses_a_reference_map_after_the_nights_own(tmp_path: Path) -> None:
    from derot.core.simulate import SimOptions, find_texture, simulate
    from tests.test_simulate import meas

    try:
        kernels.load_planetary()
    except kernels.KernelMissing:
        pytest.skip("kernels missing")
    src = _source(Planet.JUPITER, CONVS[0], 720)
    data = _png_bytes(src / src.max())
    store = refmaps.store_dir()
    assert str(store).startswith(os.environ["DEROT_SUPPORT_DIR"])
    refmaps.fetch(_entry(data), opener=lambda _u: io.BytesIO(data), res_deg=0.5)
    t = Time("2026-11-08T20:30:00", scale="utc")
    m = meas(Planet.JUPITER, t, size=96)
    img = tmp_path / "night" / "x.tif"
    img.parent.mkdir()
    ch = find_texture(img, m, SimOptions())
    assert ch.kind == "reference" and ch.path is not None
    assert "7.9 days" in ch.reason
    opts = SimOptions(moons=False, moon_shadows=False, rings="off", match_levels=False, blur=0)
    res = simulate(m, opts, texture=load_map(ch.path), texture_choice=ch)
    assert res.facts.get("map_credit") == "test credit"
    assert res.image.max() > 0
    # the night's own map wins
    maps = img.parent / "maps"
    maps.mkdir()
    tifffile.imwrite(maps / "a-Jupiter_map_II.tif", np.ones((8, 16), np.uint16))
    (maps / "a-Jupiter_map_II.map.json").write_text(
        json.dumps({"planet": "jupiter", "system": "II", "mid_time": "2026-01-01T00:00:00"})
    )
    assert find_texture(img, m, SimOptions()).kind == "night"


# -- 20: the real catalogue URLs (network; DEROT_REFMAPS_DOWNLOAD=1) -------------------------


@pytest.mark.skipif(os.environ.get("DEROT_REFMAPS_DOWNLOAD") != "1", reason="network check off")
def test_network_fetch_every_pinned_entry(tmp_path: Path) -> None:
    pinned = [e for e in refmaps.catalogue() if not e.problems()]
    if not pinned:
        pytest.skip("no pinned entries yet")
    for e in pinned:
        tif = refmaps.fetch(e, tmp_path)
        assert load_map(tif).seen.mean() > 0.4, e.id
