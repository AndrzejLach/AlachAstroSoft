"""Phase 2: measurement model, synthetic fits with known answers, sidecars, sessions, CLI."""

from __future__ import annotations

import math
from pathlib import Path

import astropy.units as u
import numpy as np
import pytest
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.measure.fit import FitOptions, _centres2, fit_limb
from derot.core.measure.model import Measurement, load_sidecar, save_sidecar, sidecar_path
from derot.core.measure.session import SessionSettings
from derot.core.measure.synth import SynthOptions, render

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
needs_kernels = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")

T = Time("2026-11-08T20:45:00", scale="utc")


def meas(
    planet: Planet = Planet.SATURN,
    rot: float = 0.0,
    mirrored: bool = False,
    f: float = 0.1,
    p: float = 10.0,
    r: float = 50.0,
) -> Measurement:
    return Measurement(planet, T, "test", 100.0, 120.0, r, rot, mirrored, f, p)


# --- model conventions ---------------------------------------------------------------------


def test_unmirrored_north_up_east_left() -> None:
    m = meas(rot=0.0, mirrored=False)
    x, y = m.sky_to_image(0.0, 1.0, 10.0)  # 1" north
    assert (x, y) == pytest.approx((100.0, 110.0))
    x, y = m.sky_to_image(1.0, 0.0, 10.0)  # 1" east -> left
    assert (x, y) == pytest.approx((90.0, 120.0))


def test_mirrored_east_right_and_rotation_ccw() -> None:
    m = meas(rot=0.0, mirrored=True)
    x, _ = m.sky_to_image(1.0, 0.0, 10.0)
    assert x == pytest.approx(110.0)
    m = meas(rot=90.0, mirrored=False)  # north rotated CCW to point left
    x, y = m.sky_to_image(0.0, 1.0, 10.0)
    assert (x, y) == pytest.approx((90.0, 120.0))


@pytest.mark.parametrize("mirrored", [False, True])
def test_planet_image_round_trip_and_axis(mirrored: bool) -> None:
    m = meas(rot=25.0, mirrored=mirrored, p=12.0)
    x, y = m.planet_to_image(0.3, -0.7)
    assert m.image_to_planet(x, y) == pytest.approx((0.3, -0.7))
    px, py = m.planet_to_image(0.0, 1.0)  # north pole direction on screen
    ang = math.degrees(math.atan2(-(px - m.center_x), -(py - m.center_y)))
    assert ang == pytest.approx(m.axis_angle_deg)
    assert m.axis_angle_deg == pytest.approx(25.0 - 12.0 if mirrored else 25.0 + 12.0)


def test_sidecar_round_trip(tmp_path: Path) -> None:
    m = meas(planet=Planet.JUPITER, rot=3.5, mirrored=True)
    m.quality, m.fit = 0.87, {"inliers": 300}
    img = tmp_path / "2026-11-08-2045_8-Jupiter.tif"
    path = save_sidecar(m, img)
    assert path == sidecar_path(img) and path.name.endswith(".tif.derot.json")
    back = load_sidecar(path)
    assert back.target is Planet.JUPITER and back.mirrored and back.quality == 0.87
    assert abs((back.time - m.time).sec) < 1e-3
    assert path == tmp_path / "measurements" / "2026-11-08-2045_8-Jupiter.tif.derot.json"
    assert back.center_x == m.center_x and back.fit == {"inliers": 300}


def test_old_sidecars_next_to_images_are_read_and_moved_on_save(tmp_path: Path) -> None:
    import json

    from derot.core.measure.model import legacy_sidecar_path

    m = meas(planet=Planet.JUPITER)
    img = tmp_path / "a.tif"
    old = legacy_sidecar_path(img)
    old.write_text(json.dumps(m.to_json()))
    assert sidecar_path(img) == old and load_sidecar(sidecar_path(img)).target is Planet.JUPITER
    new = save_sidecar(m, img)
    assert new.parent.name == "measurements" and not old.exists() and sidecar_path(img) == new
    out = save_sidecar(m, img, tmp_path / "elsewhere")  # read-only folders: flat in out_dir
    assert out == tmp_path / "elsewhere" / "a.tif.derot.json"


def test_session_settings(tmp_path: Path) -> None:
    (tmp_path / "derot.toml").write_text(
        'planet = "saturn"\nmirrored = true\nrotation_deg = 3.9\n[site]\nlat = 54.56\nlon = 18.54\n'
    )
    sub = tmp_path / "raw"
    sub.mkdir()
    s = SessionSettings.load(sub)  # found in the parent folder
    assert s.planet is Planet.SATURN and s.mirrored is True and s.rotation_deg == 3.9
    assert s.site is not None and s.site.lat_deg == 54.56
    assert SessionSettings.load(Path("/")).planet is None


def test_two_point_centres() -> None:
    c = _centres2(np.array([[1.0, 0.0], [0.0, 1.0]]), 1.0)
    assert any(abs(x) < 1e-9 and abs(y) < 1e-9 for x, y, _ in c)
    assert _centres2(np.array([[0.0, 0.0], [5.0, 0.0]]), 1.0) == []


# --- synthetic planets with known geometry -------------------------------------------------

CASES = [
    # planet, rotation, mirrored, synth options, centre tol px, radius tol %, check axis
    ("jupiter", 12.0, True, dict(bands=6, blur_sigma_px=1.5), 0.3, 0.4, True),
    # upside-down camera, poor seeing; beyond sigma ~2 px a single phased frame cannot tell the
    # sunlit side reliably and batch mode votes over the session instead
    ("jupiter", -178.0, True, dict(bands=6, blur_sigma_px=2.0, limb_darkening=0.6), 0.3, 0.7, True),
    ("saturn", -3.0, True, dict(blur_sigma_px=1.5), 0.3, 0.4, True),
    ("saturn", 177.0, False, dict(blur_sigma_px=2.5, limb_darkening=0.6), 0.6, 0.4, True),
    # 60 deg phase: only the sunlit half of the limb is usable
    ("venus", 20.0, False, dict(phase_angle_deg=60.0, blur_sigma_px=1.5), 0.3, 0.5, False),
    # very bad seeing (sigma 3 px) with strong limb darkening: radius to 0.7%
    ("uranus", 0.0, False, dict(blur_sigma_px=3.0, limb_darkening=0.8), 0.3, 0.7, False),
]


@needs_kernels
@pytest.mark.parametrize(
    ("planet", "rot", "mirrored", "so", "ctol", "rtol", "axis"),
    CASES,
    ids=[f"{c[0]}-{c[1]}" for c in CASES],
)
def test_synthetic_fit(
    planet: str, rot: float, mirrored: bool, so: dict, ctol: float, rtol: float, axis: bool
) -> None:
    pl = Planet.parse(planet)
    g = planet_geometry(pl, T)
    opt = SynthOptions(**so)
    if pl is Planet.SATURN:
        opt.ring_b_deg = g.de_centric_deg
    if not opt.phase_angle_deg:  # render the planet's real phase for that date
        opt.phase_angle_deg = g.phase_angle_deg
    opt.bright_limb_pa_deg = g.bright_limb_pa_deg
    truth = Measurement(
        pl, T, "x", 321.3, 238.7, 61.6, rot, mirrored, g.apparent_flattening, g.pole_pa_deg
    )
    m = fit_limb(render(truth, opt), pl, T, opts=FitOptions(mirrored=mirrored)).measurement
    assert math.hypot(m.center_x - truth.center_x, m.center_y - truth.center_y) < ctol
    assert abs(m.eq_radius_px / truth.eq_radius_px - 1) * 100 < rtol
    if axis:  # axis direction is found mod 180 from rings / belts
        assert abs(math.remainder(m.axis_angle_deg - truth.axis_angle_deg, 180.0)) < 0.5
    assert not m.needs_review


@needs_kernels
def test_fixed_radius_and_given_orientation() -> None:
    pl = Planet.JUPITER
    g = planet_geometry(pl, T)
    truth = Measurement(
        pl, T, "x", 300.2, 250.9, 80.0, 30.0, True, g.apparent_flattening, g.pole_pa_deg
    )
    img = render(truth, SynthOptions(bands=6, blur_sigma_px=1.0, limb_darkening=0.0))
    free = fit_limb(img, pl, T, opts=FitOptions(mirrored=True)).measurement
    edge = free.fit["edge_radius_px"]
    m = fit_limb(
        img,
        pl,
        T,
        opts=FitOptions(mirrored=True, rotation_deg=30.0, radius_px=80.0, edge_radius_px=edge),
    ).measurement
    assert m.eq_radius_px == 80.0 and m.rotation_deg == pytest.approx(30.0)
    assert math.hypot(m.center_x - 300.2, m.center_y - 250.9) < 0.3


@needs_kernels
def test_orientation_from_moons_finds_mirror_and_half_turn() -> None:
    from derot.core.ephem.moons import moon_positions
    from derot.core.measure.batch import orientation_from_moons
    from derot.core.measure.fit import luminance

    pl = Planet.SATURN
    g, moons = moon_positions(pl, T)
    scale = 61.6 / g.eq_radius_arcsec
    for mirrored, rot in ((True, 3.9), (False, 183.9)):
        truth = Measurement(
            pl, T, "x", 320.0, 240.0, 61.6, rot, mirrored, g.apparent_flattening, g.pole_pa_deg
        )
        spots = [
            (mo.offset.east_arcsec * scale / 61.6, mo.offset.north_arcsec * scale / 61.6)
            for mo in moons
            if not mo.occulted
        ]
        img = render(truth, SynthOptions(ring_b_deg=g.de_centric_deg, moons=spots, noise=0.003))
        fit = fit_limb(img, pl, T, opts=FitOptions()).measurement  # orientation unknown
        o = orientation_from_moons(fit, luminance(img), scale)
        assert o is not None and o["mirrored"] is mirrored
        assert abs(math.remainder(o["rotation_deg"] - rot, 360.0)) < 2.0


@needs_kernels
def test_measure_cli_on_synthetic_folder(tmp_path: Path) -> None:
    import tifffile
    from typer.testing import CliRunner

    from derot.cli.main import app

    pl = Planet.JUPITER
    for k, minute in enumerate((40, 45, 50)):
        t = Time(f"2026-11-08T20:{minute}:00", scale="utc")
        g = planet_geometry(pl, t)
        truth = Measurement(
            pl, t, "x", 240.0 + k, 236.0, 120.0, 4.0, True, g.apparent_flattening, g.pole_pa_deg
        )
        tifffile.imwrite(
            tmp_path / f"2026-11-08-20{minute}_0-Jupiter.tif",
            render(truth, SynthOptions(width=480, height=480, bands=6)),
            photometric="rgb",
        )
    (tmp_path / "derot.toml").write_text("mirrored = true\n")
    out = tmp_path / "sidecars"
    r = CliRunner().invoke(app, ["measure", str(tmp_path), "--out", str(out)])
    assert r.exit_code == 0, r.output
    files = sorted(out.glob("*.derot.json"))
    assert len(files) == 3
    m = load_sidecar(files[1])
    assert m.target is Planet.JUPITER and m.mirrored
    assert m.center_x == pytest.approx(241.0, abs=0.4)


@needs_kernels
def test_batch_votes_sunlit_side_in_bad_seeing() -> None:
    from derot.core.measure.batch import ImageJob, measure_session

    pl = Planet.JUPITER
    jobs = []
    for k in range(4):
        t = T + k * 300 / 86400
        g = planet_geometry(pl, t)
        truth = Measurement(
            pl, t, "x", 321.3 + k, 238.7, 61.6, -178.0, True, g.apparent_flattening, g.pole_pa_deg
        )
        opt = SynthOptions(
            bands=6,
            blur_sigma_px=2.3,
            limb_darkening=0.6,
            seed=k,
            phase_angle_deg=g.phase_angle_deg,
            bright_limb_pa_deg=g.bright_limb_pa_deg,
        )
        jobs.append(ImageJob(Path(f"f{k}.tif"), pl, t, "test", data=render(truth, opt)))
    res = measure_session(jobs, SessionSettings(mirrored=True))
    assert res.orientation["source"] in ("sunlit side", "moons")
    assert abs(math.remainder(res.orientation["rotation_deg"] + 178.0, 360)) < 3
    for k, job in enumerate(jobs):
        m = res.measurements[job.path]
        assert math.hypot(m.center_x - (321.3 + k), m.center_y - 238.7) < 0.5


@needs_kernels
@pytest.mark.parametrize("rot", [37.0, 205.0])
def test_round_planet_orientation_from_sunlit_side(rot: float) -> None:
    """Venus has no rings, belts or moons: the bright limb alone sets the rotation
    (unmirrored assumed when derot.toml does not say)."""
    from derot.core.measure.batch import ImageJob, measure_session

    pl = Planet.VENUS
    t0 = Time("2026-04-24T18:40:00", scale="utc")
    jobs = []
    for k in range(4):
        t = t0 + k * 300 * u.s
        g = planet_geometry(pl, t)
        truth = Measurement(
            pl, t, "x", 160.0 + k, 150.0, 40.0, rot, False, g.apparent_flattening, g.pole_pa_deg
        )
        opt = SynthOptions(
            bands=0,
            blur_sigma_px=1.5,
            seed=k,
            phase_angle_deg=g.phase_angle_deg,
            bright_limb_pa_deg=g.bright_limb_pa_deg,
        )
        jobs.append(ImageJob(Path(f"v{k}.tif"), pl, t, "test", data=render(truth, opt)))
    res = measure_session(jobs, SessionSettings())
    assert res.orientation["source"] == "sunlit side"
    assert res.orientation.get("mirror_assumed")
    assert abs(math.remainder(res.orientation["rotation_deg"] - rot, 360)) < 1.0
    m = res.measurements[jobs[0].path]
    assert m.fit["orientation_known"] and "assumed" in m.fit.get("orientation_note", "")
