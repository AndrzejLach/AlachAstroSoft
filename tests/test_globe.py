"""Phase 10c: 3D globe from a planet map, and turn animations."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.rotation import JUPITER_II
from derot.core.maps.build import MapOptions, PlanetMap, graphic_to_centric, map_grid
from derot.core.maps.globe import (
    GlobeContext,
    GlobeView,
    find_map,
    load_map,
    make_globe,
    render_globe,
    texture,
    to_bgr8,
    turn_cms,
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
K = PLANETS[Planet.JUPITER].polar_radius_km / PLANETS[Planet.JUPITER].equatorial_radius_km


def perfect_map(res: float = 0.25, seen_lon: tuple[float, float] | None = None) -> PlanetMap:
    """The synthetic surface as a map: every pixel seen (or only a band of longitudes)."""
    lon, lat = map_grid(MapOptions(res_deg=res))
    lon2, lat2 = np.meshgrid(lon, lat)
    img = TEX(lon2, graphic_to_centric(lat2, K)).astype(np.float32)
    cov = np.ones_like(img)
    if seen_lon is not None:
        a, b = seen_lon
        cov[:, ~((lon >= a) & (lon <= b))] = 0
        img = img * cov
    return PlanetMap(img, cov, lon, lat, "II", Planet.JUPITER, {})


@needs_kernels
def test_globe_matches_the_planet_seen_at_that_moment() -> None:
    size = 400
    g = planet_geometry(Planet.JUPITER, T0)
    r_px = 0.46 * size
    c = (size - 1) / 2.0
    # north up: rotation = -P for an unmirrored image
    m = Measurement(
        Planet.JUPITER,
        T0,
        "x",
        c,
        c,
        r_px,
        -g.pole_pa_deg,
        False,
        g.apparent_flattening,
        g.pole_pa_deg,
    )
    opt = SynthOptions(
        width=size,
        height=size,
        blur_sigma_px=0.0,
        limb_darkening=0.0,
        seed=1,
        noise=0.0,
        background=0.0,
    )
    truth = render_textured(m, TEX, JUPITER_II, opt)[..., 0].astype(np.float64) / 65535.0 * 1.4
    img, a_on, _, _ = render_globe(
        perfect_map(),
        GlobeView(
            cm=g.cm_deg["II"], lat=g.de_centric_deg, size=size, shading="flat", supersample=1
        ),
    )
    inner = cv2.erode((a_on > 0.99).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    assert np.corrcoef(img[inner], truth[inner])[0, 1] > 0.99

    # positions: no shift between the two (high-passed), well under half a degree at the centre
    def hp(x: np.ndarray) -> np.ndarray:
        x = np.where(inner, x, 0.0)
        return x - cv2.GaussianBlur(x, (0, 0), 6)

    (dx, dy), _ = cv2.phaseCorrelate(hp(img.astype(np.float64)), hp(truth))
    assert np.hypot(dx, dy) < 0.5 * np.pi / 180 * r_px, (dx, dy)
    # the outline: the oblate disc of the synthetic renderer
    assert abs(float(a_on.sum()) - float((truth > 0).sum())) / float((truth > 0).sum()) < 0.01


def test_shading_and_unseen() -> None:
    pm = perfect_map(res=1.0, seen_lon=(0.0, 180.0))
    ctx = GlobeContext(Planet.JUPITER, "II", ld_k=0.8, sun_dlon=60.0)
    flat, *_ = render_globe(pm, GlobeView(cm=90, size=101, shading="flat", supersample=1), ctx)
    limb, *_ = render_globe(pm, GlobeView(cm=90, size=101, shading="limb", supersample=1), ctx)
    c = 50
    assert limb[c, c] == pytest.approx(flat[c, c], rel=0.02)  # mu = 1 at the centre
    assert limb[c, 8] < 0.7 * flat[c, 8]  # darker toward the limb
    phase, *_ = render_globe(pm, GlobeView(cm=90, size=101, shading="phase", supersample=1), ctx)
    # the Sun 60 degrees to one side: one limb dark (night), the other lit
    assert phase[c, 8:20].max() == 0 or phase[c, 82:94].max() == 0
    # looking at longitude 270 (never seen): grey surface, no colour
    back, on_b, seen_b, grey_b = render_globe(
        pm, GlobeView(cm=270, size=101, shading="flat", supersample=1), ctx
    )
    assert seen_b[c, c] == 0 and grey_b[c, c] == pytest.approx(1.0) and on_b[c, c] == 1
    bgr = to_bgr8(back, on_b, seen_b, grey_b, 0.0, 1.0)
    assert tuple(bgr[c, c]) == (48, 48, 48) and tuple(bgr[0, 0]) == (0, 0, 0)
    with pytest.raises(ValueError):
        render_globe(pm, GlobeView(shading="glossy"), ctx)


def test_north_up_and_axis_rotation() -> None:
    lon, lat = map_grid(MapOptions(res_deg=1.0))
    img = np.tile(((lat > 0) * 1.0 + 0.1)[:, None], (1, len(lon))).astype(
        np.float32
    )  # north hemisphere bright
    pm = PlanetMap(img, np.ones_like(img), lon, lat, "II", Planet.JUPITER, {})
    up, *_ = render_globe(pm, GlobeView(size=101, shading="flat", supersample=1))
    assert up[20, 50] > 1.0 and up[80, 50] < 0.2
    turned, *_ = render_globe(pm, GlobeView(size=101, shading="flat", supersample=1, axis_deg=90))
    assert turned[50, 20] > 1.0 and turned[50, 80] < 0.2  # north 90 degrees CCW: to the left


def test_turn_sequences() -> None:
    pm = perfect_map(res=1.0, seen_lon=(100.0, 300.0))
    ctx = GlobeContext(Planet.JUPITER, "II", cm=200.0)
    full = turn_cms(pm, ctx, 36, "full")
    assert len(full) == 36 and full[0] == 200.0 and full[1] == pytest.approx(210.0)
    assert (full[-1] + 10.0) % 360 == pytest.approx(full[0])  # loops without a repeated frame
    seen = turn_cms(pm, ctx, 24, "seen")
    assert len(seen) == 24 and min(seen) >= 100 + 69 and max(seen) <= 300 - 69
    assert len(set(np.round(seen, 6))) < len(seen)  # out and back
    ctx.cm_rate = -1.0
    assert turn_cms(pm, ctx, 36, "full")[1] == pytest.approx(190.0)
    with pytest.raises(ValueError):
        turn_cms(pm, ctx, 36, "wobble")


@needs_kernels
def test_make_globe_from_a_saved_map(tmp_path: Path) -> None:
    import tifffile

    pm = perfect_map(res=1.0)
    maps = tmp_path / "maps"
    maps.mkdir()
    tif = maps / "2026-11-08-2030_0-Jupiter_map_II.tif"
    tifffile.imwrite(
        tif, (pm.image / pm.image.max() * 60000).astype(np.uint16), photometric="minisblack"
    )
    log = {"planet": "jupiter", "system": "II", "lon_increasing": "left", "mid_time": T0.isot,
           "frames": [{"limb_darkening_k": 0.8}]}  # fmt: skip
    tif.with_name(tif.stem + ".map.json").write_text(json.dumps(log))
    assert find_map(tmp_path) == tif
    m = load_map(tif)
    assert m.planet is Planet.JUPITER and m.image.shape == (180, 360) and m.seen.all()
    run = make_globe(tif, GlobeView(size=120), frames=6, fps=12, formats=("webp", "gif", "mp4"))
    assert run.still.name == "2026-11-08-2030_0-Jupiter_map_II_globe.png" and run.still.exists()
    assert sorted(p.name for p in run.animations) == [
        f"2026-11-08-2030_0-Jupiter_map_II_globe_seen-12fps.{x}" for x in ("gif", "mp4", "webp")
    ]
    assert all(p.stat().st_size > 0 for p in run.animations)
    assert cv2.VideoCapture(str(run.animations[1])).get(cv2.CAP_PROP_FRAME_COUNT) == 6
    full = make_globe(tif, GlobeView(size=100), turn="full", frames=8, fps=8, formats=("apng",))
    assert full.cms[0] == pytest.approx(planet_geometry(Planet.JUPITER, T0).cm_deg["II"])
    t = texture(tif)
    assert cv2.imread(str(t)).shape == (180, 360, 3)
    with pytest.raises(ValueError):
        find_map(tmp_path / "nothing")


@needs_kernels
def test_globe_job_and_info(tmp_path: Path) -> None:
    import time

    import tifffile

    from derot.service.jobs import JobManager
    from derot.service.map_api import routes

    pm = perfect_map(res=2.0)
    tif = tmp_path / "maps" / "2026-11-08-2030_0-Jupiter_map_II.tif"
    tif.parent.mkdir()
    tifffile.imwrite(
        tif, (pm.image / pm.image.max() * 60000).astype(np.uint16), photometric="minisblack"
    )
    tif.with_name(tif.stem + ".map.json").write_text(
        json.dumps({"planet": "jupiter", "system": "II", "mid_time": T0.isot, "frames": []})
    )
    info = routes("POST", "/api/globe/info", {}, {"folder": str(tmp_path)})
    assert info["map"] == str(tif) and Path(info["texture"]).exists()
    assert info["lon_increasing"] == "left" and info["east_positive"] is False
    assert 0.06 < info["flattening"] < 0.07 and info["cm_rate"] == 1.0
    job = JobManager().start(
        "globe", {"folder": str(tmp_path), "size": 80, "frames": 4, "fps": 8, "turn": "full"}
    )
    end = time.time() + 60
    while job.state == "running" and time.time() < end:
        time.sleep(0.05)
    last = job.events[-1]
    assert last["kind"] == "done", last
    assert Path(last["result"]["still"]).exists() and len(last["result"]["animations"]) == 1
    bad = JobManager().start("globe", {"folder": str(tmp_path / "none")})
    while bad.state == "running":
        time.sleep(0.05)
    assert bad.events[-1]["kind"] == "error"


def test_colour_balance_neutral_pictures_true_data(tmp_path: Path) -> None:
    """A blue-tinted map (like Jupiter 2026-03-08's stacks: R/G 0.82, B/G 1.08) is shown neutral;
    the data keep the tint, and a saved map's globe uses the gains from its .map.json."""
    import tifffile

    from derot.core.maps.build import colour_balance, to_display

    grey = perfect_map(res=1.0, seen_lon=(0.0, 200.0))
    tint = np.array([0.82, 1.0, 1.08], np.float32)
    rgb = grey.image[..., None] * tint * 0.5
    pm = PlanetMap(rgb, grey.coverage, grey.lon, grey.lat, "II", Planet.JUPITER, {})
    gains = colour_balance(pm)
    assert gains is not None and gains[1] == 1.0
    assert gains[0] == pytest.approx(1 / 0.82, rel=1e-3) and gains[2] == pytest.approx(
        1 / 1.08, rel=1e-3
    )
    disp = to_display(pm.image, pm.seen, gains=gains).astype(float)  # BGR
    s = pm.seen
    b, g, r = (disp[..., c][s].mean() for c in range(3))
    assert r / g == pytest.approx(1.0, abs=0.02) and b / g == pytest.approx(1.0, abs=0.02)
    assert colour_balance(grey) is None  # mono: nothing to balance

    tif = tmp_path / "2026-11-08-2030_0-Jupiter_map_II.tif"
    tifffile.imwrite(tif, (rgb * 30000).astype(np.uint16), photometric="rgb")
    log = {
        "planet": "jupiter",
        "system": "II",
        "lon_increasing": "left",
        "display_balance": [2.0, 1.0, 1.0],
    }
    tif.with_name(tif.stem + ".map.json").write_text(json.dumps(log))
    raw, bal = load_map(tif), load_map(tif, balance=True)
    assert np.allclose(bal.image[..., 0], raw.image[..., 0] * 2.0)  # gains from the log
    assert np.allclose(bal.image[..., 1:], raw.image[..., 1:])
    log.pop("display_balance")  # maps made before the balance: computed on load
    tif.with_name(tif.stem + ".map.json").write_text(json.dumps(log))
    m = load_map(tif, balance=True)
    means = m.image[m.seen].mean(axis=0)
    assert means[0] / means[1] == pytest.approx(1.0, abs=0.01)
    assert texture(tif).name.endswith("_texture.png")
    assert texture(tif, balance=False).name.endswith("_texture_unbalanced.png")


def test_webp_quality_lossy_is_smaller_and_close(tmp_path: Path) -> None:
    """Globe turns default to lossy WebP 90: much smaller than lossless, about 1 level off."""
    import cv2

    from derot.core.maps.globe import webp_quality
    from derot.core.postprocess.animate import write_animation

    assert webp_quality(90) == 90 and webp_quality("lossless") is None
    assert webp_quality(None) is None and webp_quality(101) is None
    with pytest.raises(ValueError):
        webp_quality(0)
    rng = np.random.default_rng(1)
    yy, xx = np.mgrid[0:200, 0:200]
    disc = np.hypot(xx - 100, yy - 100) < 90
    base = cv2.GaussianBlur(rng.uniform(60, 200, (200, 200, 3)).astype(np.float32), (0, 0), 3)
    frames = [(np.roll(base, 3 * k, axis=1) * disc[..., None]).astype(np.uint8) for k in range(12)]
    lossless = write_animation(frames, tmp_path, "a", ("webp",), 24.0)[0]
    lossy = write_animation(frames, tmp_path / "q", "a", ("webp",), 24.0, webp_quality=90)[0]
    assert lossy.stat().st_size * 2 < lossless.stat().st_size
    ok, anim = cv2.imreadanimation(str(lossy))
    assert ok
    got = anim.frames[5][..., :3].astype(int)
    assert np.abs(got - frames[5].astype(int))[disc].mean() < 2.0
    with pytest.raises(ValueError):
        write_animation(frames, tmp_path, "b", ("webp",), 24.0, webp_quality=0)


def test_globe_margin_sets_the_space_around() -> None:
    """``margin`` = empty space each side as a fraction of the width (0.04 = the old framing)."""
    pm = perfect_map(res=1.0)
    ctx = GlobeContext(Planet.JUPITER, "II")

    def width(margin: float) -> float:
        _, on, *_ = render_globe(
            pm, GlobeView(size=200, shading="flat", supersample=1, margin=margin), ctx
        )
        cols = np.flatnonzero(on.max(axis=0) > 0.5)
        return float(cols[-1] - cols[0] + 1)

    assert width(0.04) == pytest.approx(0.92 * 200, abs=2)
    assert width(0.12) == pytest.approx(0.76 * 200, abs=2)
    assert width(0.2) == pytest.approx(0.60 * 200, abs=2)
    with pytest.raises(ValueError):
        render_globe(pm, GlobeView(size=50, margin=0.5), ctx)
