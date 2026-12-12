"""Phase 10a: planet maps from a synthetic, textured planet with known surface."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from astropy.time import Time, TimeDelta

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.rotation import JUPITER_II, SATURN_III
from derot.core.maps.build import (
    MapFrame,
    MapOptions,
    PlanetMap,
    build_map,
    graphic_to_centric,
    map_grid,
    polar_view,
)
from derot.core.measure.model import Measurement
from derot.core.measure.synth import SynthOptions, render_textured, spotty_texture

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
needs_kernels = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")

T0 = Time("2026-11-08T20:30:00", scale="utc")
TEX = spotty_texture()


def frame(
    planet: Planet, t: Time, system, ld: float = 0.5, r_px: float = 170.0, rings: bool = False
) -> MapFrame:
    g = planet_geometry(planet, t)
    m = Measurement(
        planet, t, "x", 239.5, 240.5, r_px, 3.0, False, g.apparent_flattening, g.pole_pa_deg
    )
    m.quality = 0.8
    m.ephemeris = {"eq_diameter_arcsec": g.eq_diameter_arcsec}
    opt = SynthOptions(
        width=480, height=480, blur_sigma_px=1.0, limb_darkening=ld, seed=1, noise=0.0,
        background=0.0, sun_shading=True, ring_b_deg=g.de_centric_deg if rings else None,
    )  # fmt: skip
    return MapFrame(render_textured(m, TEX, system, opt)[..., 0].astype(np.float32), m, t.isot)


def test_grid_and_latitudes() -> None:
    lon, lat = map_grid(MapOptions(res_deg=1.0, lat_limit=60))
    assert len(lon) == 360 and len(lat) == 120
    assert lon[0] > lon[-1]  # increasing to the left by default
    assert lat[0] == pytest.approx(59.5) and lat[-1] == pytest.approx(-59.5)
    # planetographic latitude is farther from the equator than planetocentric on an oblate planet
    k = 0.935
    assert abs(graphic_to_centric(45.0, k)) < 45.0
    assert graphic_to_centric([0.0, 90.0], k) == pytest.approx([0.0, 90.0])


def test_polar_view_orientation() -> None:
    lon, lat = map_grid(MapOptions(res_deg=1.0))
    img = np.tile(lon.astype(np.float32), (len(lat), 1))  # each pixel = its longitude
    m = PlanetMap(img, np.ones_like(img), lon, lat, "II", Planet.JUPITER)
    north = polar_view(m, "north", size=201)
    south = polar_view(m, "south", size=201)
    c = 100
    v = float(north[200 - 30, c - 1])  # just beside the 0/360 seam, below the centre
    assert v < 4 or v > 356  # longitude 0 at the bottom
    # seen from above the north pole, east longitude runs counter-clockwise: right of centre is
    # east 90 = west 270 (Jupiter longitudes are west-positive)
    assert north[c, c + 50] == pytest.approx(270, abs=2)
    assert south[c, c + 50] == pytest.approx(90, abs=2)
    assert north[0, 0] == 0  # outside the disc


def _lon_shift(m: PlanetMap, k: float) -> float:
    """Longitude shift (deg) that best matches the map to the true surface, to 0.1 deg."""
    good = m.coverage > 0.2 * m.coverage.max()
    lat2 = np.meshgrid(m.lon, m.lat)[1]
    shifts = np.arange(-3.0, 3.01, 0.1)
    lat_c = graphic_to_centric(lat2, k)
    err = [
        np.var(m.image[good] / TEX(np.meshgrid(m.lon + d, m.lat)[0], lat_c)[good]) for d in shifts
    ]
    return float(shifts[int(np.argmin(err))])


@needs_kernels
def test_single_stack_lands_at_the_right_longitudes() -> None:
    f = frame(Planet.JUPITER, T0, JUPITER_II)
    m = build_map([f], MapOptions(res_deg=0.5, lat_limit=60))
    assert abs(_lon_shift(m, 66854.0 / 71492.0)) <= 0.5
    seen = m.seen.any(axis=0)
    cm = planet_geometry(Planet.JUPITER, T0).cm_deg["II"]
    assert seen[
        np.argmin(np.abs((m.lon - cm + 180) % 360 - 180))
    ]  # the central meridian is on the map
    assert 30 < m.log["longitude_covered_pct"] < 60  # one stack sees under half the planet


@needs_kernels
def test_night_of_jupiter_recovers_the_surface() -> None:
    frames = [
        frame(Planet.JUPITER, T0 + TimeDelta(k * 2400, format="sec"), JUPITER_II) for k in range(9)
    ]  # 5.3 h
    m = build_map(frames, MapOptions(res_deg=1.0, lat_limit=60))
    assert m.log["longitude_covered_pct"] > 90  # 5.3 h of a 9.9 h rotation
    lon2, lat2 = np.meshgrid(m.lon, m.lat)
    truth = TEX(lon2, graphic_to_centric(lat2, 66854.0 / 71492.0))
    good = m.coverage > 0.2 * m.coverage.max()
    ratio = m.image[good] / truth[good]
    rel = np.abs(ratio / np.median(ratio) - 1)
    assert np.median(rel) < 0.01, np.median(rel)
    assert np.corrcoef(m.image[good], truth[good])[0, 1] > 0.99
    # limb darkening flattened: no brightness trend with distance from each stack's centre
    assert np.percentile(rel, 95) < 0.04


@needs_kernels
def test_saturn_rings_masked() -> None:
    frames = [
        frame(Planet.SATURN, T0 + TimeDelta(k * 1800, format="sec"), SATURN_III, rings=True)
        for k in range(4)
    ]
    m = build_map(frames, MapOptions(res_deg=1.0, lat_limit=70))
    lon2, lat2 = np.meshgrid(m.lon, m.lat)
    truth = TEX(lon2, graphic_to_centric(lat2, 54364.0 / 60268.0))
    good = m.coverage > 0.2 * m.coverage.max()
    ratio = m.image[good] / truth[good]
    rel = np.abs(ratio / np.median(ratio) - 1)
    # the synthetic rings (flat 0.75) would show up as large errors where they cover the globe
    assert np.percentile(rel, 98) < 0.15, np.percentile(rel, 98)


def _night_folder(tmp_path: Path, n: int = 3) -> Path:
    import tifffile

    from derot.core.measure.model import save_sidecar

    folder = tmp_path / "night"
    folder.mkdir()
    for k in range(n):
        t = T0 + TimeDelta(k * 1200, format="sec")
        f = frame(Planet.JUPITER, t, JUPITER_II)
        name = f"2026-11-08-{20 + (30 + 20 * k) // 60:02d}{(30 + 20 * k) % 60:02d}_0-Jupiter.tif"
        img = (
            np.clip(f.data * 65535, 0, 65535).astype(np.uint16)
            if f.data.max() <= 1.5
            else f.data.astype(np.uint16)
        )
        tifffile.imwrite(folder / name, np.stack([img] * 3, axis=-1), photometric="rgb")
        f.meas.image = name
        f.meas.fit["sharpness"] = 1.0
        save_sidecar(f.meas, folder / name)
    return folder


@needs_kernels
def test_run_map_writes_a_night(tmp_path: Path) -> None:
    from derot.core.maps.session import parse_projections, run_map

    folder = _night_folder(tmp_path)
    run = run_map([folder], MapOptions(res_deg=1.0), all_frames=True)
    names = sorted(p.name for p in run.paths)
    assert names == sorted(
        [f"2026-11-08-2050_0-Jupiter_map_II{s}" for s in
         (".tif", ".png", "_annotated.png", "_coverage.png", "_north.tif", "_north.png",
          "_north_annotated.png", "_south.tif", "_south.png", "_south_annotated.png",
          ".map.json", "_sessions.md", "_sessions.txt", "_sessions.csv", "_sessions.html")]
    )  # fmt: skip
    assert all(p.parent == folder / "maps" for p in run.paths)
    assert set(run.previews) == {"cyl", "north", "south"}
    assert 40 < run.map.log["longitude_covered_pct"] < 70  # 40 min: a little over one stack
    import json

    js = json.loads((folder / "maps" / "2026-11-08-2050_0-Jupiter_map_II.map.json").read_text())
    assert "display_balance" in js  # gains for the PNGs (None: mono stacks)
    with pytest.raises(ValueError):
        parse_projections("cyl,mercator")


@needs_kernels
def test_map_job(tmp_path: Path) -> None:
    import time

    from derot.service.jobs import JobManager

    folder = _night_folder(tmp_path, 2)
    job = JobManager().start("map", {"folder": str(folder), "proj": "cyl", "res": 1.0, "all": True})
    end = time.time() + 120
    while job.state == "running" and time.time() < end:
        time.sleep(0.05)
    last = job.events[-1]
    assert last["kind"] == "done", last
    r = last["result"]
    assert r["system"] == "II" and r["frames"] == 2 and set(r["previews"]) == {"cyl"}
    assert Path(r["previews"]["cyl"]).exists() and Path(r["coverage"]).exists()
    bad = JobManager().start("map", {"folder": str(folder), "system": "X"})
    while bad.state == "running":
        time.sleep(0.05)
    assert bad.events[-1]["kind"] == "error"


def test_annotated_pictures_grid_and_description() -> None:
    """Annotated map: a dark sheet bigger than the map, the map pasted inside, solid grid lines
    every 30 deg of longitude (dark on a bright map), the header naming the time span."""
    import cv2

    from derot.core.maps.sheet import MapFacts, annotate_cylindrical, annotate_polar

    m = PlanetMap(
        np.full((180, 360), 0.6, np.float32), np.ones((180, 360), np.float32),
        360.0 - (np.arange(360) + 0.5), 90.0 - (np.arange(180) + 0.5), "II", Planet.JUPITER, {},
    )  # fmt: skip
    disp = np.full((180, 360, 3), 128, np.uint8)
    facts = MapFacts("Jupiter", "II", "2026-03-08 20:02", "2026-03-08 20:31", 23, 64.0)
    assert facts.summary().startswith("8 Mar 2026, 20:02\u201320:31 UT")
    assert "23 stacks" in facts.summary() and facts.system_label == "System II"
    seen = np.zeros((180, 360), bool)
    seen[20:160] = True  # +70 .. -70: cropped to the seen latitudes
    sheet = annotate_cylindrical(disp, m.lon, m.lat, facts, seen)
    assert sheet.shape[1] > 1600 and sheet.shape[0] > 0.39 * 1600  # 140 of 180 deg kept
    grey = cv2.cvtColor(sheet, cv2.COLOR_BGR2GRAY).astype(int)
    rows = np.flatnonzero((np.abs(grey - 128) < 3).sum(axis=1) > 1000)  # plain map rows
    cols = np.flatnonzero((np.abs(grey - 128) < 3).sum(axis=0) > 0.3 * len(rows))
    top, bottom, left, right = rows[0], rows[-1], cols[0], cols[-1]
    assert abs((bottom - top + 1) / (right - left + 1) - 140 / 360) < 0.02
    y = round(top + (70 - 2.5) / 140 * (bottom - top))  # +2.5 deg: between latitude lines
    mid = grey[y - 2 : y + 3, left : right + 1].mean(axis=0)
    ink = np.convolve(128 - mid, np.ones(3), "same")  # antialiased: a line spreads over 2 px
    main = np.flatnonzero(ink > 40)  # solid main lines, darker than the bright map
    starts = main[np.concatenate([[True], np.diff(main) > 3])]
    assert 10 <= len(starts) <= 12 and abs(np.median(np.diff(starts)) - (right - left) / 12) < 3
    sub = np.flatnonzero((ink > 6) & (ink <= 40))  # dashed sub lines, fainter, every 5 deg
    assert len(sub) > 30
    polar = annotate_polar(disp[:100, :100].copy(), Planet.JUPITER, "south", facts)
    assert polar.shape[0] > 820 and polar[5, 5].tolist() == [18, 15, 13]  # dark sheet (BGR)


def test_map_facts_nights_and_span() -> None:
    from derot.core.maps.sheet import facts_from_log

    frames = [{"time": t} for t in ("2026-03-04T20:00:00", "2026-03-04T21:30:00",
                                    "2026-03-05T01:10:00", "2026-03-09T19:40:00")]  # fmt: skip
    f = facts_from_log({"planet": "jupiter", "system": "II", "frames": frames,
                        "longitude_covered_pct": 99.6, "processed": True})  # fmt: skip
    assert f.nights == 2 and f.images == 4 and f.processed
    assert f.summary() == (
        "4 Mar \u2013 9 Mar 2026  ·  2 nights  ·  4 stacks  ·  100 % of longitudes  ·  processed"
    )


def test_belts_and_zones_named_from_the_profile() -> None:
    """Dark rows near the NEB and SEB latitudes are named; a belt that is not there is not."""
    from derot.core.maps.features import bands

    lat = 90.0 - (np.arange(720) + 0.5) / 4
    prof = 160 + 0 * lat
    for c, depth in ((14.0, 50), (-15.5, 45), (27.0, 25)):  # NEB, SEB, NTB
        prof = prof - depth * np.exp(-0.5 * ((lat - c) / 2.5) ** 2)
    img = np.repeat(np.repeat(prof[:, None], 1440, axis=1)[..., None], 3, axis=2)
    seen = np.abs(lat)[:, None].repeat(1440, axis=1) < 70
    found = {b.name: b for b in bands(img.astype(np.uint8), seen, lat, "jupiter")}
    assert {"NEB", "SEB", "NTB", "EZ"} <= set(found)
    assert abs(found["NEB"].lat - 14.0) < 0.5 and found["NEB"].kind == "belt"
    assert "STB" not in found and "NPR" in found and found["NPR"].kind == "region"
    assert bands(img.astype(np.uint8), seen, lat, "mars") == []
