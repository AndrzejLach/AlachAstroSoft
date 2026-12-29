"""Simulated planet image at a measured image's moment, orientation and scale
(docs/design/simulation.md). Truth: synth.render_textured / render_ringed with the same
Measurement, and the Horizons fixtures of Phase 1."""

from __future__ import annotations

import csv
import json
import math
import time
from pathlib import Path

import numpy as np
import pytest
import tifffile
from astropy.time import Time

from derot.core.derotate.project import body_to_pixels, frame_geometry, pixels_to_body
from derot.core.ephem import kernels
from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.moons import moon_positions
from derot.core.ephem.rings import saturn_rings
from derot.core.ephem.rotation import IAU, JUPITER_II, SATURN_III
from derot.core.maps.build import MapOptions, PlanetMap, graphic_to_centric, map_grid
from derot.core.maps.ringmap import R_INNER, R_OUTER, RingTexture
from derot.core.measure.model import Measurement, save_sidecar
from derot.core.measure.synth import SynthOptions, render_ringed, render_textured, spotty_texture
from derot.core.simulate import (
    SimOptions,
    find_texture,
    measurement_for_image,
    render,
    simulate,
)

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
pytestmark = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")

T0 = Time("2026-11-08T20:30:00", scale="utc")
TEX = spotty_texture()
HORIZONS = Path(__file__).parent / "data" / "horizons"


def meas(
    planet: Planet,
    t: Time,
    size: int = 400,
    r_frac: float = 0.4,
    rotation: float | None = None,
    mirrored: bool = False,
    cx: float | None = None,
    cy: float | None = None,
) -> Measurement:
    g = planet_geometry(planet, t)
    c = (size - 1) / 2.0
    rot = -g.pole_pa_deg if rotation is None else rotation
    m = Measurement(
        planet,
        t,
        "test",
        c + 0.3 if cx is None else cx,
        c - 0.2 if cy is None else cy,
        r_frac * size,
        rot,
        mirrored,
        g.apparent_flattening,
        g.pole_pa_deg,
    )
    m.image_size = (size, size)
    return m


def plain(**kw: object) -> SimOptions:
    base: dict[str, object] = dict(
        texture="none", rings="off", moons=False, moon_shadows=False, match_levels=False, blur=0
    )
    base.update(kw)
    return SimOptions(**base)  # type: ignore[arg-type]


def synth_opts(size: int, **kw: object) -> SynthOptions:
    base: dict[str, object] = dict(
        width=size, height=size, blur_sigma_px=0.0, noise=0.0, background=0.0
    )
    base.update(kw)
    return SynthOptions(**base)  # type: ignore[arg-type]


def perfect_map(planet: Planet, system: str, res: float = 0.25) -> PlanetMap:
    k = PLANETS[planet].polar_radius_km / PLANETS[planet].equatorial_radius_km
    lon, lat = map_grid(MapOptions(res_deg=res))
    lon2, lat2 = np.meshgrid(lon, lat)
    img = TEX(lon2, graphic_to_centric(lat2, k)).astype(np.float32)
    return PlanetMap(img, np.ones_like(img), lon, lat, system, planet, {})


# -- 2: geometry identity -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rotation", "mirrored"), [(None, False), (37.0, False), (None, True), (-121.0, True)]
)
def test_disc_is_exactly_where_the_measurement_puts_it(
    rotation: float | None, mirrored: bool
) -> None:
    m = meas(Planet.JUPITER, T0, size=240, rotation=rotation, mirrored=mirrored)
    truth = render_textured(
        m, lambda lo, la: np.ones_like(lo), JUPITER_II, synth_opts(240, limb_darkening=0.0)
    )
    truth_disc = truth[..., 0].astype(np.float64) / 65535.0 * 1.4
    sim, layers, _ = render(m, plain(shading="flat"), ld_k=0.75)
    assert np.abs(layers["disc"] - truth_disc).max() < 2e-3
    assert np.abs(sim[..., 0] - truth_disc).max() < 2e-3
    ys, xs = np.mgrid[0:240, 0:240]
    w = layers["disc"]
    cx, cy = (w * xs).sum() / w.sum(), (w * ys).sum() / w.sum()
    assert math.hypot(cx - m.center_x, cy - m.center_y) < 0.05


# -- 3: texture ------------------------------------------------------------------------------


def test_map_texture_with_phase_matches_the_textured_planet() -> None:
    m = meas(Planet.JUPITER, T0, size=300)
    truth = render_textured(
        m, TEX, JUPITER_II, synth_opts(300, limb_darkening=0.5, sun_shading=True)
    )
    truth_v = truth[..., 0].astype(np.float64) / 65535.0 * 1.4
    sim, layers, _ = render(m, plain(), perfect_map(Planet.JUPITER, "II"), ld_k=0.75)
    sel = layers["disc"] > 0.999
    a, b = truth_v[sel], sim[..., 0][sel]
    assert np.corrcoef(a, b)[0, 1] > 0.99
    lit = a > 0.05 * a.max()
    assert np.median(np.abs(b[lit] / a[lit] - 1)) < 0.01


def test_longitude_offset_moves_the_surface() -> None:
    m = meas(Planet.JUPITER, T0, size=200)
    mp = perfect_map(Planet.JUPITER, "II", res=0.5)
    a, _, _ = render(m, plain(shading="flat"), mp, ld_k=0.75)
    b, _, geo = render(m, plain(shading="flat", lon_offset_deg=10.0), mp, ld_k=0.75)
    # a feature at longitude L now shows at L + 10: the image seen at CM + 10 without offset
    fg = frame_geometry(m, JUPITER_II)
    ys, xs = np.mgrid[0:200, 0:200].astype(float)
    _, on, _ = pixels_to_body(fg, xs.ravel(), ys.ravel())
    assert geo["lon_shift"] == 10.0
    assert not np.allclose(a, b)
    assert on.sum() > 1000


# -- 5: sub-observer point and pole ----------------------------------------------------------


def test_central_meridian_through_centre_and_pole_at_the_axis_angle() -> None:
    m = meas(Planet.JUPITER, T0, size=400, rotation=25.0)
    res = simulate(m, plain())
    lines = res.outlines["cm"]
    c = np.array([m.center_x, m.center_y])
    best = 1e9
    for line in lines:
        q = np.array(line)
        a, b = q[:-1], q[1:]
        t = np.clip(((c - a) * (b - a)).sum(1) / ((b - a) ** 2).sum(1), 0, 1)
        best = min(best, float(np.min(np.linalg.norm(a + t[:, None] * (b - a) - c, axis=1))))
    assert best < 0.05, best  # the meridian line passes through the sub-observer point
    fg = frame_geometry(m, JUPITER_II)
    k = fg.k
    px, py, _ = body_to_pixels(fg, np.array([[0.0, 0.0, k]]))
    ang = math.degrees(math.atan2(-(px[0] - m.center_x), -(py[0] - m.center_y)))
    assert abs(math.remainder(ang - m.axis_angle_deg, 360.0)) < 0.05
    assert (
        abs(math.remainder(res.facts["cm"] - planet_geometry(Planet.JUPITER, T0).cm_deg["II"], 360))
        < 1e-9
    )


# -- 6: phase against Horizons ---------------------------------------------------------------


def _horizons_rows(name: str) -> list[dict[str, str]]:
    with (HORIZONS / f"{name}.csv").open() as f:
        return list(csv.DictReader(f))


@pytest.mark.parametrize("planet", [Planet.VENUS, Planet.MERCURY, Planet.MARS])
def test_lit_fraction_and_bright_limb_match_horizons(planet: Planet) -> None:
    rows = [r for r in _horizons_rows(planet.value) if 15 < float(r["Illu%"]) < 92]
    assert rows
    r = rows[len(rows) // 2]
    t = Time(float(r["Date_________JDUT"]), format="jd", scale="utc")
    m = meas(planet, t, size=420, r_frac=0.45, rotation=15.0)
    sim, layers, geo = render(m, plain(), ld_k=1.0)
    lit = layers["disc"] * (sim[..., 0] > 1e-6)
    frac = lit.sum() / layers["disc"].sum()
    assert abs(100 * frac - float(r["Illu%"])) < 0.5, (frac, r["Illu%"])
    ys, xs = np.mgrid[0:420, 0:420]
    lx, ly = (lit * xs).sum() / lit.sum(), (lit * ys).sum() / lit.sum()
    e, n = m.image_to_sky(lx, ly, m.eq_radius_px)
    pa = math.degrees(math.atan2(float(e), float(n)))
    assert abs(math.remainder(pa - geo["bright_limb_pa"], 360.0)) < 0.5


# -- 7, 8: rings -----------------------------------------------------------------------------

T_RINGS = Time("2031-06-01T02:00:00", scale="utc")  # rings open ~ 20 deg


def test_ring_edges_where_the_ephemeris_puts_them() -> None:
    m = meas(Planet.SATURN, T_RINGS, size=600, r_frac=0.18, rotation=0.0)
    _, layers, geo = render(m, plain(rings="nominal", shading="flat"), ld_k=0.75)
    rg = saturn_rings(planet_geometry(Planet.SATURN, T_RINGS))
    outer = rg.edges[-1].semi_major_radii * m.eq_radius_px
    # along the ring's major axis (PA = P + 90): where the A ring's opacity falls to half
    p = math.radians(rg.major_axis_pa_deg)
    rs = np.arange(outer - 4.5, outer + 6, 0.05)  # outside the Encke gap
    x, y = m.sky_to_image(rs * math.sin(p), rs * math.cos(p), 1.0)
    from scipy import ndimage

    a = ndimage.map_coordinates(layers["rings"], [np.asarray(y), np.asarray(x)], order=1)
    full = a[: len(a) // 3].mean()
    edge = rs[np.argmax(a < full / 2)]
    assert abs(edge - outer) < 0.3, (edge, outer)
    assert geo["rings"] == "nominal"


def test_ring_shadow_on_globe_and_globe_shadow_on_rings() -> None:
    size = 400
    m = meas(Planet.SATURN, T_RINGS, size=size, r_frac=0.2)
    r = np.linspace(1.0, 2.4, 400)
    alpha = ((r > R_INNER) & (r < R_OUTER)).astype(np.float32)
    rt = RingTexture(np.ones((400, 2, 1), np.float32), alpha, r, np.array([-90.0, 90.0]), {})
    sim, layers, geo = render(m, plain(supersample=1, rings="map"), rings=rt, ld_k=0.75)
    bare, _, _ = render(m, plain(supersample=1), ld_k=0.75)
    # independent: pixel -> surface point, Sun ray -> ring plane
    fg = geo["_fg"]
    sun = geo["_sun"]
    ys, xs = np.mgrid[0:size, 0:size].astype(float)
    b, on, _ = pixels_to_body(fg, xs.ravel(), ys.ravel())
    t = -b[:, 2] / sun[2]
    q = b + np.outer(t, sun)
    rho = np.hypot(q[:, 0], q[:, 1])
    truth = (on & (t > 0) & (rho > R_INNER) & (rho < R_OUTER)).reshape(size, size)
    globe = (layers["disc"] > 0.999) & (layers["rings"] < 1e-3) & (bare[..., 0] > 0.02)
    got = sim[..., 0] < 0.5 * bare[..., 0]
    assert truth[globe].any()
    assert (got[globe] == truth[globe]).mean() > 0.995
    # the globe's shadow on the rings: same pixels as the 3D synthetic Saturn
    ringed = render_ringed(
        m,
        lambda lo, la: np.ones_like(lo),
        lambda rr: np.ones_like(rr),
        SATURN_III,
        synth_opts(size),
    )
    rv = ringed[..., 0].astype(np.float64) / 65535.0 * 1.4
    on_rings = layers["rings"] > 0.999
    assert ((sim[..., 0] < 0.1)[on_rings] == (rv < 0.1)[on_rings]).mean() > 0.99


# -- 9, 10: moons and shadows ----------------------------------------------------------------

T_IO = Time("2026-03-09T01:30:00", scale="utc")  # Io's shadow near the centre of Jupiter


def test_moons_drawn_at_their_ephemeris_positions() -> None:
    m = meas(Planet.JUPITER, T_IO, size=1400, r_frac=0.12)
    _, layers, geo = render(m, plain(moons=True), ld_k=0.75)
    _, pos = moon_positions(Planet.JUPITER, T_IO)
    ys, xs = np.mgrid[0:1400, 0:1400]
    checked = 0
    for mo in geo["moons"]:
        near = math.hypot(mo["x"] - m.center_x, mo["y"] - m.center_y) < 1.3 * m.eq_radius_px
        if mo["front"] is False and near:
            continue  # behind the disc
        if not (10 < mo["x"] < 1390 and 10 < mo["y"] < 1390):
            continue
        box = (np.abs(xs - mo["x"]) < mo["r_px"] + 3) & (np.abs(ys - mo["y"]) < mo["r_px"] + 3)
        a = layers["moons"] * box
        cx, cy = (a * xs).sum() / a.sum(), (a * ys).sum() / a.sum()
        assert math.hypot(cx - mo["x"], cy - mo["y"]) < 0.1, mo["name"]
        checked += 1
    assert checked >= 2
    names = {p.name for p in pos}
    assert {mo["name"] for mo in geo["moons"]} <= names


def test_moon_shadow_where_the_ephemeris_puts_it_and_as_large_as_the_moon() -> None:
    size = 900
    m = meas(Planet.JUPITER, T_IO, size=size, r_frac=0.45)
    _, layers, geo = render(m, plain(moon_shadows=True), ld_k=0.75)
    io = next(mo for mo in geo["moons"] if mo["name"] == "Io")
    assert io["shadow"] is not None
    sh = layers["shadows"]
    ys, xs = np.mgrid[0:size, 0:size]
    core = sh > 0.5
    cx, cy = (sh * core * xs).sum() / (sh * core).sum(), (sh * core * ys).sum() / (sh * core).sum()
    off = math.hypot(cx - io["shadow"][0], cy - io["shadow"][1]) / m.eq_radius_px
    assert off < 0.02, off
    # half the Sun covered on the edge of the moon's geometric shadow: the >50 % region is the
    # moon's own cross-section (foreshortened by mu / mu0, ~1 near the centre at small phase)
    r_eq = math.sqrt(core.sum() / math.pi)
    r_moon = 1821.5 / PLANETS[Planet.JUPITER].equatorial_radius_km * m.eq_radius_px
    assert abs(r_eq / r_moon - 1) < 0.05, (r_eq, r_moon)
    assert sh.max() > 0.99  # an umbra


# -- 12: look matching -----------------------------------------------------------------------


def test_levels_and_blur_matched_to_the_image() -> None:
    m = meas(Planet.JUPITER, T0, size=300)
    img = render_textured(
        m,
        TEX,
        JUPITER_II,
        synth_opts(300, limb_darkening=0.5, sun_shading=True, blur_sigma_px=2.0, background=0.05),
    )
    img = img.astype(np.float64) * 0.7
    res = simulate(
        m,
        SimOptions(texture="none", moons=False, moon_shadows=False),
        img,
        perfect_map(Planet.JUPITER, "II"),
    )
    assert abs(res.facts["blur_px"] - 2.0) < 0.3, res.facts["blur_px"]
    assert abs(res.facts["ld_k"] - 0.75) < 0.08, res.facts["ld_k"]
    sel = res.alpha["disc"] > 0.999
    lum_i, lum_s = img[..., 0][sel], res.image[..., 0][sel]
    bright = lum_i > 0.3 * lum_i.max()
    # the disc's 99.5th percentile is matched exactly; pixel by pixel the sharp map (inside is
    # never blurred again: a map from stacks already holds their seeing) is within ~1 %
    assert abs(np.percentile(lum_s, 99.5) / np.percentile(lum_i, 99.5) - 1) < 0.005
    assert np.median(np.abs(lum_s[bright] / lum_i[bright] - 1)) < 0.015
    sky = np.median(img[..., 0][res.alpha["disc"] < 1e-3])
    assert abs(res.facts["levels"]["sky"][0] - sky) < 0.01 * sky + 1
    assert res.facts["match"] > 0.98


# -- 13: which measurement -------------------------------------------------------------------


def _write(path: Path, size: tuple[int, int]) -> None:
    tifffile.imwrite(path, np.zeros((size[1], size[0], 3), np.uint16))


def test_measurement_lookup(tmp_path: Path) -> None:
    m = meas(Planet.JUPITER, T0, size=64)
    a = tmp_path / "a.tif"
    _write(a, (64, 64))
    save_sidecar(m, a)
    assert measurement_for_image(a).center_x == m.center_x
    # a processed image: the source named in its .process.json
    p = tmp_path / "a_proc.tif"
    _write(p, (64, 64))
    p.with_name(p.name + ".process.json").write_text(json.dumps({"source": "a.tif"}))
    assert measurement_for_image(p).center_x == m.center_x
    # a raw twin measured on its _conv
    raw, conv = tmp_path / "b.tif", tmp_path / "b_conv.tif"
    _write(raw, (64, 64))
    _write(conv, (64, 64))
    save_sidecar(m, conv)
    assert measurement_for_image(raw).center_x == m.center_x
    # not measured
    c = tmp_path / "c.tif"
    _write(c, (64, 64))
    with pytest.raises(ValueError, match="not measured"):
        measurement_for_image(c)
    # a crop: refused
    d = tmp_path / "d.tif"
    _write(d, (50, 64))
    save_sidecar(m, d)
    with pytest.raises(ValueError, match="cropped or resized"):
        measurement_for_image(d)


def test_auto_texture_takes_the_nearest_map_of_the_planet(tmp_path: Path) -> None:
    night = tmp_path / "night"
    (night / "maps").mkdir(parents=True)
    stacks = night / "stacks"
    stacks.mkdir()
    img = stacks / "x.tif"
    m = meas(Planet.JUPITER, T0, size=64)
    for name, planet, mid in [
        ("a-Jupiter_map_II", "jupiter", "2026-11-08T21:00:00"),
        ("b-Jupiter_map_II", "jupiter", "2026-11-01T21:00:00"),
        ("c-Saturn_map_III", "saturn", "2026-11-08T20:30:00"),
    ]:
        tifffile.imwrite(night / "maps" / f"{name}.tif", np.ones((8, 16), np.uint16))
        (night / "maps" / f"{name}.map.json").write_text(
            json.dumps({"planet": planet, "system": "II", "mid_time": mid})
        )
    ch = find_texture(img, m, SimOptions())
    assert ch.path is not None and ch.path.name == "a-Jupiter_map_II.tif"
    # a season folder's maps/<night>/ layout (derot map --out maps/<night>)
    deeper = night / "maps" / "11-08"
    deeper.mkdir()
    tifffile.imwrite(deeper / "d-Jupiter_map_II.tif", np.ones((8, 16), np.uint16))
    (deeper / "d-Jupiter_map_II.map.json").write_text(
        json.dumps({"planet": "jupiter", "system": "II", "mid_time": "2026-11-08T20:31:00"})
    )
    assert find_texture(img, m, SimOptions()).path.name == "d-Jupiter_map_II.tif"
    assert ch.kind == "night"
    assert find_texture(img, m, SimOptions(texture="none")).path is None


def test_system_must_match_the_map() -> None:
    m = meas(Planet.JUPITER, T0, size=64)
    with pytest.raises(ValueError, match="System II"):
        render(m, plain(system="III"), perfect_map(Planet.JUPITER, "II", res=2.0))
    _, _, geo = render(m, plain(), ld_k=0.75)
    assert geo["system"] == "II"  # the derotation default
    m2 = meas(Planet.MARS, T0, size=64)
    _, _, geo2 = render(m2, plain(), ld_k=0.75)
    assert geo2["system"] == IAU.name


def test_outlines_are_json_and_follow_the_disc() -> None:
    m = meas(Planet.SATURN, T_RINGS, size=300, r_frac=0.15)
    res = simulate(m, SimOptions(texture="none", match_levels=False, blur=0))
    json.dumps(res.outlines)
    json.dumps({k: v for k, v in res.facts.items()})
    for key in ("limb", "terminator", "graticule", "cm", "ring_edges", "ring_shadow"):
        assert key in res.outlines
    assert len(res.outlines["ring_edges"]) >= 5
    limb = np.array(res.outlines["limb"][0])
    rr = np.hypot(limb[:, 0] - m.center_x, limb[:, 1] - m.center_y)
    assert abs(rr.max() - m.eq_radius_px) < 0.05


# -- 16: speed -------------------------------------------------------------------------------


def test_speed_of_a_large_stack() -> None:
    m = meas(Planet.SATURN, T_RINGS, size=1000, r_frac=0.2)
    t0 = time.perf_counter()
    render(
        m,
        SimOptions(texture="none", match_levels=False, blur=0),
        perfect_map(Planet.SATURN, "III", res=0.5),
        ld_k=0.75,
    )
    dt = time.perf_counter() - t0
    print(f"1000 x 1000 Saturn with rings and moons, 2x supersampled: {dt:.2f} s")
    assert dt < 20  # reported; the < 1 s target is checked by hand, not in CI


# -- 4: through a real map -------------------------------------------------------------------


def test_round_trip_through_a_map_of_the_night() -> None:
    from astropy.time import TimeDelta

    from derot.core.maps.build import build_map
    from tests.test_maps import frame

    frames = [
        frame(Planet.JUPITER, T0 + TimeDelta(k * 2400, format="sec"), JUPITER_II) for k in range(9)
    ]
    mp = build_map(frames, MapOptions(res_deg=0.5, lat_limit=70))
    one = frames[4]
    m = one.meas
    m.image_size = (one.data.shape[1], one.data.shape[0])
    res = simulate(
        m, SimOptions(texture="none", moons=False, moon_shadows=False, blur=0), one.data, mp
    )
    assert res.facts["match"] > 0.95, res.facts["match"]


# -- 15: the CLI and its pictures ------------------------------------------------------------


def _night(tmp_path: Path) -> tuple[Path, Measurement]:
    """A folder with a raw + _conv pair of a synthetic Jupiter (measured on _conv) and an
    unmeasured stack."""
    folder = tmp_path / "night"
    folder.mkdir()
    m = meas(Planet.JUPITER, T0, size=200)
    img = render_textured(
        m,
        TEX,
        JUPITER_II,
        synth_opts(200, limb_darkening=0.5, sun_shading=True, blur_sigma_px=1.5, background=0.03),
    )
    raw, conv = (
        folder / "2026-11-08-2030_0-Jupiter.tif",
        folder / "2026-11-08-2030_0-Jupiter_conv.tif",
    )
    tifffile.imwrite(raw, img)
    tifffile.imwrite(conv, img)
    m.image = conv.name
    save_sidecar(m, conv)
    tifffile.imwrite(folder / "2026-11-08-2040_0-Jupiter.tif", img)
    return folder, m


def test_cli_simulates_a_folder_into_out(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app

    folder, _ = _night(tmp_path)
    out = tmp_path / "out"
    r = CliRunner().invoke(app, ["simulate", str(folder), "--out", str(out)])
    assert r.exit_code == 0, r.output
    assert "1 simulated, 1 skipped" in r.output
    assert "not measured" in r.output
    stem = "2026-11-08-2030_0-Jupiter_conv"
    for suffix in ("_sim.tif", "_sim.png", "_compare_side.png", "_compare_overlay.png",
                   "_compare_swipe.png", ".sim.json"):  # fmt: skip
        assert (out / f"{stem}{suffix}").exists(), suffix
    assert list(out.glob(f"{stem}_compare_blink*.webp"))
    meta = json.loads((out / f"{stem}.sim.json").read_text())
    assert meta["facts"]["match"] > 0.8  # plain disc against a spotty planet
    assert meta["options"]["texture"] == "auto"
    sim = tifffile.imread(out / f"{stem}_sim.tif")
    assert sim.shape == (200, 200, 3) and sim.dtype == np.uint16
    assert not (folder / "simulated").exists()  # nothing written beside the images
    # a second run over the folder never takes our own outputs for stacks
    r2 = CliRunner().invoke(app, ["simulate", str(folder), "--source", "both", "--compare", "side"])
    assert r2.exit_code == 0, r2.output
    assert "2 simulated" in r2.output  # raw and _conv (raw measured through its twin)
    r3 = CliRunner().invoke(app, ["simulate", str(folder), "--compare", "side"])
    assert "1 simulated" in r3.output, r3.output


def test_simulation_outputs_are_never_stacks() -> None:
    from derot.core.io.pairs import is_derived
    from derot.core.simulate.sheet import is_simulation_output

    assert is_derived(Path("x_conv_sim.tif"))
    assert is_derived(Path("x_compare_side.png"))
    assert is_simulation_output(Path("night/simulated/x.tif"))
    assert not is_derived(Path("2026-11-08-2030_0-Jupiter_conv.tif"))


def test_overlay_draws_the_outlines() -> None:
    from derot.core.simulate.sheet import draw_outlines

    m = meas(Planet.JUPITER, T0, size=120)
    res = simulate(m, plain())
    blank = np.zeros((120, 120, 3), np.uint8)
    drawn = draw_outlines(blank, res.outlines)
    assert drawn.sum() > 0
    ys, xs = np.nonzero(drawn.max(axis=2) > 0)
    r = np.hypot(xs - m.center_x, ys - m.center_y)
    assert r.max() < m.eq_radius_px + 3  # nothing outside the limb (no rings or moons asked)


# -- 11: shadow transits against IMCCE ---------------------------------------------------------

# IMCCE predictions of the Galilean phenomena for 2026 (ftp.imcce.fr/pub/ephem/satel/phenjupiter,
# phenE.2026, Lainey 2021 theory): mid-event times (the umbra bisected by the limb), TT, printed to
# the minute. Only the four instants are kept here.
IMCCE_2026_03_09 = [
    ("Io", "2026-03-09T00:36:00", False),  # shadow ingress (SHI)
    ("Io", "2026-03-09T02:52:00", True),  # shadow egress (SHE)
    ("Europa", "2026-03-09T14:44:00", False),
    ("Europa", "2026-03-09T17:34:00", True),
]


def _shadow_on_disc(t: Time, name: str) -> bool:
    _, pos = moon_positions(Planet.JUPITER, t)
    return next(p for p in pos if p.name == name).shadow is not None


@pytest.mark.parametrize(("name", "tt", "egress"), IMCCE_2026_03_09)
def test_shadow_transit_times_match_imcce(name: str, tt: str, egress: bool) -> None:
    from astropy.time import TimeDelta

    c = Time(tt, scale="tt")
    a, b = c - TimeDelta(900, format="sec"), c + TimeDelta(900, format="sec")
    assert _shadow_on_disc(a, name) == egress and _shadow_on_disc(b, name) != egress
    for _ in range(24):  # bisect the moment the shadow's centre crosses the visible limb
        m = a + (b - a) / 2
        if _shadow_on_disc(m, name) == egress:
            a = m
        else:
            b = m
    # Io: +10 / +19 s; Europa: +55 / +54 s (a constant offset; minute rounding and the
    # difference between JPL's and Lainey's satellite theories, see docs/validation/simulation.md)
    assert abs((a - c).sec) < 60, (a - c).sec
    # and the rendered umbra sits on the limb then
    m_img = meas(Planet.JUPITER, a.utc, size=600, r_frac=0.45)
    _, layers, _ = render(m_img, plain(moon_shadows=True), ld_k=0.75)
    sh = layers["shadows"]
    assert sh.max() > 0.05  # foreshortened to a sliver at the limb
    ys, xs = np.mgrid[0:600, 0:600]
    cx, cy = (sh * xs).sum() / sh.sum(), (sh * ys).sum() / sh.sum()
    pr = m_img.image_to_planet(cx, cy)
    rr = math.hypot(pr[0], pr[1] / (1 - m_img.apparent_flattening))
    assert 0.9 < rr < 1.01, rr


def test_nominal_ring_brightness_follows_the_sun_height() -> None:
    from derot.core.simulate import RING_REFLECTIVITY, RING_TAU, nominal_rings, ring_brightness

    lo = ring_brightness(RING_TAU["B"], RING_REFLECTIVITY["B"], -7.0, -3.0)
    hi = ring_brightness(RING_TAU["B"], RING_REFLECTIVITY["B"], -7.0, -12.0)
    assert hi > lo  # brighter with the Sun higher above the rings
    rt = nominal_rings(-7.0, np.ones(1), -8.0)
    i = int(np.argmin(np.abs(rt.r - 1.75)))  # B ring
    want = ring_brightness(RING_TAU["B"], RING_REFLECTIVITY["B"], -7.0, -8.0)
    assert abs(float(rt.filled[i, 0, 0] * rt.alpha[i]) - want) < 1e-5


# -- owner feedback 2026-12-11: longitude 0, finer renders, colour, offset fit, export -------


def test_longitude_zero_line_lies_on_longitude_zero() -> None:
    from derot.core.derotate.project import body_lonlat

    m = meas(Planet.JUPITER, T0, size=400)
    cm = planet_geometry(Planet.JUPITER, T0).cm_deg["II"]
    # turn the image's time until longitude 0 faces us (System II: 360 deg in ~9.9 h)
    dt = (math.remainder(cm, 360.0) / 360.0) * 9.9250 * 3600.0
    from astropy.time import TimeDelta

    m = meas(Planet.JUPITER, T0 + TimeDelta(dt, format="sec"), size=400)
    res = simulate(m, plain())
    lines = res.outlines["lon0"]
    assert lines, "longitude 0 faces the observer"
    fg = frame_geometry(m, JUPITER_II)
    pts = np.array([p for line in lines for p in line])
    b, on, _ = pixels_to_body(fg, pts[:, 0], pts[:, 1])
    lon, lat = body_lonlat(b[on], PLANETS[Planet.JUPITER].east_positive)
    assert on.mean() > 0.9
    away = np.abs(lat) < 75  # longitude is ill-defined at the poles
    assert np.max(np.abs(np.remainder(lon[away] + 180.0, 360.0) - 180.0)) < 0.2


def test_finer_render_matches_the_image_size_render() -> None:
    m = meas(Planet.JUPITER, T0, size=160)
    img = render_textured(
        m, TEX, JUPITER_II, synth_opts(160, limb_darkening=0.5, sun_shading=True, blur_sigma_px=1.2)
    )
    mp = perfect_map(Planet.JUPITER, "II", res=0.5)
    one = simulate(m, SimOptions(texture="none", moons=False, moon_shadows=False), img, mp)
    two = simulate(m, SimOptions(texture="none", moons=False, moon_shadows=False, scale=2), img, mp)
    assert two.image.shape[:2] == (320, 320)
    assert two.facts["match"] == pytest.approx(one.facts["match"], abs=0.01)
    small = two.image.reshape(160, 2, 160, 2, -1).mean(axis=(1, 3))
    assert np.abs(small - one.image).mean() < 0.02 * float(one.image.max())
    assert set(two.outlines) == set(one.outlines)  # outlines stay in image px


def test_finer_render_is_antialiased() -> None:
    """Zoomed renders are supersampled too: edges have part-covered pixels (with one ray per
    pixel Saturn's ring and limb edges came out stepped), and the render still matches 1x."""
    from derot.core.simulate.renderer import render

    m = meas(Planet.SATURN, T_RINGS, size=120, r_frac=0.2)
    o = SimOptions(texture="none", moons=False, moon_shadows=False)
    one, _, _ = render(m, o)
    two, lay, _ = render(m, o, scale=2)
    assert two.shape[:2] == (240, 240)
    d = lay["disc"]  # coverage: 0 or 1 everywhere with one ray per pixel
    assert np.count_nonzero((d > 0.05) & (d < 0.95)) > 100
    small = two.reshape(120, 2, 120, 2, -1).mean(axis=(1, 3))
    # the Encke gap is far below a pixel here: sampled a little differently at each scale
    assert np.abs(small - one).mean() < 0.0025 * float(one.max())


def test_image_colour_takes_the_brightness_from_the_map() -> None:
    from derot.core.simulate import TextureChoice, grey_map, resolve_colour

    m = meas(Planet.JUPITER, T0, size=160)
    mp = perfect_map(Planet.JUPITER, "II", res=0.5)
    rgb = np.stack([mp.image * 1.3, mp.image, mp.image * 0.5], axis=2).astype(np.float32)
    col = PlanetMap(rgb, mp.coverage, mp.lon, mp.lat, "II", Planet.JUPITER, {})
    grey = grey_map(col)
    assert np.allclose(grey.image[..., 0], grey.image[..., 2])
    ref = TextureChoice(None, "reference", "")
    own = TextureChoice(None, "night", "")
    assert resolve_colour(SimOptions(), col, ref) == "image"
    assert resolve_colour(SimOptions(), col, own) == "map"
    assert resolve_colour(SimOptions(colour="map"), col, ref) == "map"
    # the image is grey: with image colour the simulation's channels come out (nearly) equal
    img = render_textured(m, TEX, JUPITER_II, synth_opts(160, sun_shading=True, limb_darkening=0.5))
    img = np.repeat(np.asarray(img, np.float32)[..., None], 3, axis=2) if img.ndim == 2 else img
    o = SimOptions(texture="none", moons=False, moon_shadows=False, blur=0)
    a = simulate(m, o, img, col, None, ref).image
    disc = a.mean(axis=2) > 0.3 * a.max()
    ratio = a[..., 0][disc].mean() / a[..., 2][disc].mean()
    assert abs(ratio - 1.0) < 0.03, ratio
    with pytest.raises(ValueError):
        from derot.core.simulate import sim_options

        sim_options({"colour": "pink"})


def test_offset_fit_finds_a_turned_map(tmp_path: Path) -> None:
    from derot.core.simulate import fit_lon_offset
    from derot.core.simulate.refmaps import write_converted

    m = meas(Planet.JUPITER, T0, size=200)
    img = render_textured(
        m, TEX, JUPITER_II, synth_opts(200, limb_darkening=0.5, sun_shading=True, blur_sigma_px=1.0)
    )
    p = tmp_path / "2026-11-08-2030_0-Jupiter.tif"
    tifffile.imwrite(p, img)
    m.image = p.name
    save_sidecar(m, p)
    # the true map turned by 20 deg: the fit must turn it back by -20
    mp = perfect_map(Planet.JUPITER, "II", res=0.5)
    turned = PlanetMap(
        np.roll(mp.image, round(20 / 0.5), axis=1), mp.coverage, mp.lon, mp.lat, "II",
        Planet.JUPITER, {"mid_time": str(T0.isot)},
    )  # fmt: skip
    tif = write_converted(turned, tmp_path / "maps", "turned", {"mid_time": str(T0.isot)})
    r = fit_lon_offset(p, SimOptions(texture=str(tif)))
    assert not r["flat"]
    assert r["score"] > r["score_at_zero"]
    assert min(abs(r["offset"] - 20.0), abs(r["offset"] + 20.0)) < 1.0, r


def test_export_puts_the_outlines_on_the_chosen_pictures(tmp_path: Path) -> None:
    from PIL import Image

    from derot.core.simulate.sheet import write_simulation

    folder, m = _night(tmp_path)
    img_path = folder / "2026-11-08-2030_0-Jupiter_conv.tif"
    data = tifffile.imread(img_path)
    res = simulate(m, plain(), data)

    def side(on: str, layers: tuple[str, ...] | None = None) -> np.ndarray:
        out = tmp_path / on
        write_simulation(res, img_path, data, out, ("side",), outlines_on=on, layers=layers)
        return np.asarray(Image.open(out / f"{img_path.stem}_compare_side.png").convert("RGB"))

    none, left, right = side("none"), side("image"), side("simulation")
    half = none.shape[1] // 2
    assert np.abs(left[:, :half].astype(int) - none[:, :half]).sum() > 0
    assert np.array_equal(left[:, half:], none[:, half:])
    assert np.array_equal(right[:, :half], none[:, :half])
    assert np.abs(right[:, half:].astype(int) - none[:, half:]).sum() > 0
    only_limb = side("both", ("limb",))
    every = side("both")
    assert np.abs(only_limb.astype(int) - none).sum() < np.abs(every.astype(int) - none).sum()
    with pytest.raises(ValueError):
        write_simulation(res, img_path, data, tmp_path / "x", ("side",), outlines_on="left")
    # every picture with outlines on both (the owner's Save failed: the swipe line was drawn
    # into the read-only outlined picture)
    every_kind = ("side", "overlay", "swipe", "blink")
    files = write_simulation(res, img_path, data, tmp_path / "all", every_kind, outlines_on="both")
    assert any(f.name.endswith("_compare_swipe.png") for f in files)
    # a finer render is saved at the image's size
    big = simulate(m, plain(scale=2), data)
    files = write_simulation(big, img_path, data, tmp_path / "big", ("side",))
    assert tifffile.imread(files[0]).shape[:2] == data.shape[:2]
