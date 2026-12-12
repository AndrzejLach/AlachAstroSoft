"""Phase 10d: Saturn's rings as a map (core/maps/ringmap.py) and on the globe, from synthetic
stacks with a known ring profile rendered in true 3D."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from astropy.time import Time, TimeDelta

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.rings import saturn_rings
from derot.core.ephem.rotation import SATURN_III
from derot.core.maps.build import MapFrame
from derot.core.maps.ringmap import (
    B_INNER,
    R_INNER,
    R_OUTER,
    RingOptions,
    build_ring_map,
    ray_hits_spheroid,
    ring_points,
)
from derot.core.measure.model import Measurement
from derot.core.measure.synth import SynthOptions, render_ringed, spotty_texture

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
needs_kernels = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")

T0 = Time("2026-11-08T20:30:00", scale="utc")
TEX = spotty_texture()
CASSINI = (1.952, 2.030)


def profile(r: np.ndarray) -> np.ndarray:
    """A ring profile with C, B, the Cassini Division and A (relative to a globe of ~1)."""
    out = np.zeros_like(r)
    out = np.where((r > R_INNER) & (r < B_INNER), 0.25, out)
    out = np.where((r >= B_INNER) & (r < CASSINI[0]), 0.65 + 0.25 * (r - B_INNER) / 0.43, out)
    out = np.where((r >= CASSINI[0]) & (r < CASSINI[1]), 0.08, out)
    out = np.where((r >= CASSINI[1]) & (r < R_OUTER), 0.6, out)
    return out


def frame(t: Time, r_px: float = 110.0, blur: float = 1.0) -> MapFrame:
    g = planet_geometry(Planet.SATURN, t)
    m = Measurement(
        Planet.SATURN, t, "x", 299.5, 200.5, r_px, 3.0, False, g.apparent_flattening, g.pole_pa_deg
    )
    m.quality = 0.8
    m.ephemeris = {"eq_diameter_arcsec": g.eq_diameter_arcsec}
    opt = SynthOptions(
        width=600, height=400, blur_sigma_px=blur, limb_darkening=0.5, seed=1, noise=0.0,
        background=0.0, sun_shading=True,
    )  # fmt: skip
    img = render_ringed(m, TEX, profile, SATURN_III, opt)[..., 0].astype(np.float32) / 65535.0
    return MapFrame(img * 1.4, m, t.isot)


def test_ray_hits_spheroid() -> None:
    p = np.array([[2.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 0.0, 0.5]])
    d = np.array([-1.0, 0.0, 0.0])
    assert list(ray_hits_spheroid(p, d)) == [True, True, True]  # the last starts inside
    assert not ray_hits_spheroid(np.array([[2.0, 0.0, 0.0]]), np.array([1.0, 0.0, 0.0]))[0]
    assert not ray_hits_spheroid(np.array([[2.0, 1.5, 0.0]]), d)[0]
    # theta 0 points toward the observer direction, +90 is prograde (counter-clockwise from z)
    q = ring_points(np.array([2.0, 2.0]), np.array([0.0, 90.0]), np.array([0.0, 1.0, 0.0]))
    assert np.allclose(q, [[0.0, 2.0, 0.0], [-2.0, 0.0, 0.0]], atol=1e-12)


@needs_kernels
def test_ring_map_recovers_the_profile() -> None:
    frames = [frame(T0 + TimeDelta(k * 1800, format="sec")) for k in range(3)]
    rm = build_ring_map(frames, RingOptions(res_r=0.006, res_theta=2.0))
    lum = rm.profile.mean(axis=1)
    truth = profile(rm.r) * 1.0
    for a, b in ((B_INNER + 0.05, CASSINI[0] - 0.05), (CASSINI[1] + 0.05, R_OUTER - 0.05)):
        sel = (rm.r > a) & (rm.r < b)
        rel = np.abs(lum[sel] / truth[sel] - 1)
        assert np.median(rel) < 0.08, (a, b, np.median(rel))
    cas = (rm.r > CASSINI[0] + 0.01) & (rm.r < CASSINI[1] - 0.01)
    b_out = (rm.r > CASSINI[0] - 0.08) & (rm.r < CASSINI[0] - 0.03)
    assert lum[cas].min() < 0.5 * lum[b_out].mean()  # the Cassini Division is resolved
    # behind the globe nothing is seen; the fill there follows the profile
    far = np.abs(rm.theta) > 175
    rows = (rm.r > B_INNER + 0.05) & (rm.r < CASSINI[0] - 0.05)
    assert not rm.seen[np.ix_(rows, far)].any()
    filled = rm.filled.mean(axis=2)[np.ix_(rows, far)].mean(axis=1)
    assert np.median(np.abs(filled / truth[rows] - 1)) < 0.12
    assert 40 < rm.log["seen_pct"] < 95


@needs_kernels
def test_globe_rings_match_the_ephemeris_ellipse(tmp_path: Path) -> None:
    from derot.core.maps.build import MapOptions, build_map
    from derot.core.maps.globe import GlobeView, render_globe
    from derot.core.maps.ringmap import RING_EXTENT, RingTexture

    frames = [frame(T0)]
    m = build_map(frames, MapOptions(res_deg=1.0))
    rm = build_ring_map(frames, RingOptions(res_r=0.006, res_theta=2.0))
    rt = RingTexture(rm.filled, rm.alpha, rm.r, rm.theta, rm.log)
    g = planet_geometry(Planet.SATURN, T0)
    view = GlobeView(cm=0.0, lat=g.de_centric_deg, size=600, shading="flat", supersample=1)
    img, a_on, a_seen, _grey = render_globe(m, view, None, rt)
    rt0 = RingTexture(rm.filled, rm.alpha * 0.0, rm.r, rm.theta, rm.log)  # same scale, no rings
    img0, _o, _s, _g = render_globe(m, view, None, rt0)
    in_front = (a_on > 0.5) & (np.abs(img - img0) > 1e-4)
    ring = ((a_seen > 0.5) & (a_on < 0.5)) | in_front
    radius = 0.46 * 600 / RING_EXTENT
    ys, xs = np.nonzero(ring)
    c = (600 - 1) / 2.0
    rg = saturn_rings(g)
    outer = rg.edges[-1]
    assert abs((xs.max() - c) / radius - outer.semi_major_radii) < 1.5 / radius
    assert abs((c - xs.min()) / radius - outer.semi_major_radii) < 1.5 / radius
    # the near side passes in front of the globe at the centre: its edge is the full minor axis
    # (the far side's is behind the globe)
    half_minor = (np.abs(ys - c).max() + 0.5) / radius
    assert abs(half_minor - outer.semi_minor_radii) < 1.5 / radius
    # without rings the globe fills 0.46 of the frame as before
    _i, a_on2, _s, _g = render_globe(m, view, None, None)
    assert abs(a_on2.sum() / (np.pi * (0.46 * 600) ** 2 * 0.91) - 1) < 0.03


@needs_kernels
def test_rings_only_for_saturn_with_a_ring_map(tmp_path: Path) -> None:
    import tifffile

    from derot.core.maps.globe import find_map, make_globe, rings_for
    from derot.core.maps.session import run_map
    from derot.core.measure.model import save_sidecar

    folder = tmp_path / "night"
    folder.mkdir()
    for k in range(2):
        f = frame(T0 + TimeDelta(k * 1800, format="sec"), r_px=90.0)
        name = f"2026-11-08-{20 + (30 + 30 * k) // 60:02d}{(30 + 30 * k) % 60:02d}_0-Saturn.tif"
        img = np.clip(f.data / 1.4 * 65535, 0, 65535).astype(np.uint16)
        tifffile.imwrite(folder / name, np.stack([img] * 3, axis=-1), photometric="rgb")
        f.meas.image = name
        f.meas.fit["sharpness"] = 1.0
        save_sidecar(f.meas, folder / name)
    from derot.core.maps.build import MapOptions

    run = run_map([folder], MapOptions(res_deg=1.0), all_frames=True)
    names = {p.name for p in run.paths}
    stem = "2026-11-08-2045_0-Saturn_map_III"
    for suffix in ("_rings.tif", "_rings_filled.tif", "_rings.png", "_rings_plan.png",
                   "_rings_profile.png", ".rings.json"):  # fmt: skip
        assert stem + suffix in names, suffix
    tif = folder / "maps" / f"{stem}.tif"
    assert find_map(folder) == tif  # never a ring TIFF
    log = json.loads((folder / "maps" / f"{stem}.map.json").read_text())
    assert log["rings"]["seen_pct"] > 30
    from derot.core.maps.globe import load_map

    m = load_map(tif)
    assert rings_for(tif, m, "auto", False) is not None
    assert rings_for(tif, m, "off", False) is None
    with pytest.raises(ValueError):
        rings_for(tif, m, "sometimes", False)
    run_g = make_globe(tif, turn=None, rings="on")
    assert run_g.still.exists()
    # no ring map: auto draws none, on is an error
    for p in folder.joinpath("maps").glob("*rings*"):
        p.unlink()
    assert rings_for(tif, m, "auto", False) is None
    with pytest.raises(ValueError):
        rings_for(tif, m, "on", False)
    from derot.service.map_api import globe_info, map_previews

    assert globe_info({"map": str(tif)})["rings"] is None
    assert "rings" not in map_previews(tif)


@needs_kernels
def test_globe_info_reports_rings(tmp_path: Path) -> None:
    import tifffile

    from derot.core.maps.build import MapOptions
    from derot.core.maps.session import run_map
    from derot.core.measure.model import save_sidecar
    from derot.service.map_api import globe_info

    folder = tmp_path / "night"
    folder.mkdir()
    f = frame(T0, r_px=90.0)
    name = "2026-11-08-2030_0-Saturn.tif"
    img = np.clip(f.data / 1.4 * 65535, 0, 65535).astype(np.uint16)
    tifffile.imwrite(folder / name, np.stack([img] * 3, axis=-1), photometric="rgb")
    f.meas.image = name
    f.meas.fit["sharpness"] = 1.0
    save_sidecar(f.meas, folder / name)
    run_map([folder], MapOptions(res_deg=1.0), all_frames=True)
    info = globe_info({"folder": str(folder)})
    r = info["rings"]
    assert r is not None and Path(r["texture"]).exists()
    assert r["inner"] == pytest.approx(R_INNER) and r["outer"] == pytest.approx(R_OUTER)
    tex = __import__("cv2").imread(r["texture"], -1)
    assert tex.shape[2] == 4 and tex[..., 3].max() > 200  # opacity in alpha
    assert set(info["previews"]) >= {"cyl", "rings", "rings_plan"}


def _saturn_night(tmp_path: Path) -> Path:
    import tifffile

    from derot.core.maps.build import MapOptions
    from derot.core.maps.session import run_map
    from derot.core.measure.model import save_sidecar

    folder = tmp_path / "night"
    folder.mkdir()
    for k in range(2):
        f = frame(T0 + TimeDelta(k * 1800, format="sec"), r_px=90.0)
        name = f"2026-11-08-{20 + (30 + 30 * k) // 60:02d}{(30 + 30 * k) % 60:02d}_0-Saturn.tif"
        img = np.clip(f.data / 1.4 * 65535, 0, 65535).astype(np.uint16)
        tifffile.imwrite(folder / name, np.stack([img] * 3, axis=-1), photometric="rgb")
        f.meas.image = name
        f.meas.fit["sharpness"] = 1.0
        save_sidecar(f.meas, folder / name)
    run_map([folder], MapOptions(res_deg=1.0), all_frames=True)
    return folder / "maps" / "2026-11-08-2045_0-Saturn_map_III.tif"


@needs_kernels
def test_ring_map_processing(tmp_path: Path) -> None:
    """The ring map is processed like a map (theta wraps, every cell seen, Saturn radius in
    rows); the globe and the previews then use the newest processed ring map."""
    import tifffile

    from derot.core.maps.globe import load_map, rings_for
    from derot.core.maps.ringmap import ring_files
    from derot.core.postprocess import mapmode, ringmode
    from derot.core.postprocess.recipe import builtin
    from derot.core.postprocess.run import list_images, process_file
    from derot.service import process_api
    from derot.service.map_api import globe_info, map_previews, map_versions

    tif = _saturn_night(tmp_path)
    rtif = ring_files(tif)["filled"]
    assert ringmode.ring_base(rtif) == tif and ringmode.is_ring_map(rtif)
    assert not ringmode.is_ring_map(ring_files(tif)["seen"]) and not ringmode.is_ring_map(tif)
    assert set(list_images(tif.parent)) == {tif, rtif}  # the map and its ring map

    # no seam at theta +-180: rolling by half a turn commutes with processing
    data = tifffile.imread(rtif)
    img = data.astype(np.float32) / 65535.0
    seen = ringmode.ring_seen(data)
    rad = ringmode.ring_radius_px(rtif, img.shape[0])
    assert 200 < rad < 300  # 1 / 0.004 rows per Saturn radius
    r = builtin("jupiter-detail")
    resolved, _ = mapmode.resolve_map(r, img, None, seen, rad)
    man = resolved.manual()
    a = mapmode.apply_map(man, img, None, seen, rad)
    half = img.shape[1] // 2
    b = np.roll(mapmode.apply_map(man, np.roll(img, half, axis=1), None, seen, rad), -half, axis=1)
    assert np.isfinite(a).all() and float(np.abs(a - b).max()) < 3e-3

    target, _, facts = process_file(rtif, builtin("jupiter-detail"), new_version=True)
    assert target.name == rtif.stem + "_proc.tif" and facts["rings"]
    pics = ringmode.processed_ring_pictures(target)
    assert pics["strip"].exists() and pics["plan"].exists()
    assert ringmode.newest_processed_rings(tif) == target
    t2, _, _ = process_file(rtif, builtin("gentle"), new_version=True)
    assert t2.name == rtif.stem + "_proc_v2.tif"
    assert ringmode.newest_processed_rings(tif) == t2

    # globe: processed rings at the original rings' overall brightness, original on request
    m = load_map(tif)
    rt_o = rings_for(tif, m, "on", False, processed=False)
    rt_p = rings_for(tif, m, "on", False, processed=True)
    assert rt_o is not None and rt_p is not None
    assert rt_p.log.get("processed_rings") == t2.name and "processed_rings" not in rt_o.log
    w = rt_o.alpha[:, None, None]
    fo = rt_o.filled[..., None] if rt_o.filled.ndim == 2 else rt_o.filled
    fp = rt_p.filled[..., None] if rt_p.filled.ndim == 2 else rt_p.filled
    assert abs(float((fp * w).sum()) / float((fo * w).sum()) - 1) < 1e-3
    assert not np.allclose(fo, fp)

    # service: previews and versions follow the switch; the Process tab opens it in map mode
    pv = map_previews(tif, True)
    assert pv["rings"].endswith("_rings_filled_proc_v2.png")
    assert pv["rings_plan"].endswith("_rings_filled_proc_v2_plan.png")
    assert map_previews(tif, False)["rings"] == str(ring_files(tif)["strip"])
    v = map_versions({"map": str(tif)})
    assert v["has_processed"] and v["rings_tif"] == str(rtif)
    assert globe_info({"map": str(tif), "processed": True})["rings"] is not None
    o = process_api.open_image(str(rtif))
    assert o["map"] and o["rings"] and o["planet"] == "saturn" and "moons" in o["skip_steps"]
    png = process_api.render(str(rtif), resolved.to_dict(), 0.5)
    assert png[:4] == b"\x89PNG"
    process_api.SESSIONS.clear()


@needs_kernels
def test_rings_turn_with_the_globe(tmp_path: Path) -> None:
    """Ring longitude 0 (the near side when the ring map was made) is fixed to the night's
    central meridian: turning the globe by half a turn puts it on the far side."""
    import copy

    from derot.core.maps.globe import GlobeView, context_for, load_map, render_globe, rings_for

    tif = _saturn_night(tmp_path)
    m = load_map(tif)
    rt = rings_for(tif, m, "on", False)
    assert rt is not None
    f = rt.filled if rt.filled.ndim == 3 else rt.filled[..., None]
    marked = np.zeros_like(f)
    marked[:, np.abs(rt.theta) < 30] = 1000.0  # only a wedge around the night's near side
    rt.alpha = np.where(rt.alpha > 0, 1.0, 0.0).astype(np.float32)
    blank = copy.copy(rt)
    blank.filled = np.zeros_like(f)
    rt.filled = marked
    ctx = context_for(m)

    def halves(cm: float) -> tuple[float, float]:
        view = GlobeView(size=240, shading="flat", lat=-20.0, cm=cm, supersample=1)
        img = render_globe(m, view, ctx, rt)[0] - render_globe(m, view, ctx, blank)[0]
        a = img if img.ndim == 2 else img.max(axis=2)
        h = a.shape[0] // 2  # seen from the south: the near side of the rings is above the centre
        return float(a[: h - 5].sum()), float(a[h + 5 :].sum())

    near_up, near_down = halves(ctx.cm)
    far_up, far_down = halves(ctx.cm + 180.0)
    assert near_up > 5 * near_down  # the wedge on the near side
    assert far_down > 5 * far_up  # turned half a turn: on the far side
