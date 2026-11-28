"""Phase 3: derotation against a textured, rotating synthetic planet with known truth."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.moons import moon_positions
from derot.core.ephem.rotation import JUPITER_II, SATURN_III
from derot.core.measure.model import Measurement, load_sidecar, save_sidecar
from derot.core.measure.synth import SynthOptions, render_textured, spotty_texture

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
pytestmark = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")

T0 = Time("2026-11-08T20:30:00", scale="utc")
TEX = spotty_texture()


def synth_frames(
    planet: Planet,
    system,
    n: int = 9,
    step_s: float = 120.0,
    blur: float = 1.5,
    ld: float = 0.5,
    noise: float = 0.0,
    moons: bool = False,
    rings: bool = False,
    mirrored: bool = True,
    rot: float = 4.0,
    r_px: float = 150.0,
):
    from derot.core.derotate.engine import Frame

    frames = []
    for k in range(n):
        t = T0 + k * step_s / 86400
        g = planet_geometry(planet, t)
        m = Measurement(
            planet,
            t,
            "x",
            238 + k * 0.7,
            241 - k * 0.3,
            r_px,
            rot,
            mirrored,
            g.apparent_flattening,
            g.pole_pa_deg,
        )
        m.quality = 0.8
        m.ephemeris = {"eq_diameter_arcsec": g.eq_diameter_arcsec}
        spots = []
        if moons:
            _, ms = moon_positions(planet, t)
            spots = [
                (
                    mo.offset.east_arcsec / g.eq_radius_arcsec,
                    mo.offset.north_arcsec / g.eq_radius_arcsec,
                )
                for mo in ms
                if not mo.occulted
            ]
        opt = SynthOptions(
            width=480,
            height=480,
            blur_sigma_px=blur,
            limb_darkening=ld,
            seed=k,
            noise=noise,
            background=0.0,
            moons=spots,
            ring_b_deg=g.de_centric_deg if rings else None,
        )
        frames.append(Frame(render_textured(m, TEX, system, opt), m, f"f{k}"))
    return frames


def truth_for(res, system, blur=1.5, ld=0.5, moons=False, rings=False):
    m = res.measurement
    g = planet_geometry(m.target, m.time)
    spots = []
    if moons:
        _, ms = moon_positions(m.target, m.time)
        spots = [
            (
                mo.offset.east_arcsec / g.eq_radius_arcsec,
                mo.offset.north_arcsec / g.eq_radius_arcsec,
            )
            for mo in ms
            if not mo.occulted
        ]
    opt = SynthOptions(
        width=480,
        height=480,
        blur_sigma_px=blur,
        limb_darkening=ld,
        noise=0.0,
        background=0.0,
        moons=spots,
        ring_b_deg=g.de_centric_deg if rings else None,
    )
    return render_textured(m, TEX, system, opt).astype(float)[..., 0]


def mu_map(res, system):
    from derot.core.derotate.project import frame_geometry, pixels_to_body

    ys, xs = np.mgrid[0:480, 0:480].astype(float)
    _, on, mu = pixels_to_body(frame_geometry(res.measurement, system), xs.ravel(), ys.ravel())
    return on.reshape(480, 480), mu.reshape(480, 480)


@pytest.mark.parametrize("ref_k", [4, 8])
def test_derotation_reproduces_the_truth(ref_k: int) -> None:
    from derot.core.derotate.engine import derotate

    frames = synth_frames(Planet.JUPITER, JUPITER_II)
    res = derotate(frames, T0 + ref_k * 120 / 86400)
    truth = truth_for(res, JUPITER_II)
    out = res.image[..., 0].astype(float)
    on, mu = mu_map(res, JUPITER_II)
    err = (out - truth) / truth[on].mean()
    assert np.sqrt(np.mean(err[on & (mu > 0.4)] ** 2)) < 0.002  # interior: 0.2 %
    assert np.sqrt(np.mean(err[on & (mu > 0.2) & (mu <= 0.4)] ** 2)) < 0.01
    assert np.sqrt(np.mean(err[on & (mu <= 0.2)] ** 2)) < 0.03  # limb zone: blur limits it
    assert res.log["limb_darkening_k"] == pytest.approx(0.5, abs=0.05)
    assert res.measurement.mirrored is False  # corrected view
    assert abs(res.measurement.axis_angle_deg) < 1e-6  # planet axis straight up


def test_stacking_reduces_noise() -> None:
    from derot.core.derotate.engine import derotate

    frames = synth_frames(Planet.JUPITER, JUPITER_II, noise=0.02)
    res = derotate(frames, T0 + 480 / 86400)
    truth = truth_for(res, JUPITER_II)
    on, mu = mu_map(res, JUPITER_II)
    resid = (res.image[..., 0].astype(float) - truth)[on & (mu > 0.5)]
    assert np.std(resid) < 0.55 * 0.02 * 65535 / 1.4  # 9 frames: noise well below one frame's


def test_no_ghost_moons_and_real_moons_kept() -> None:
    """Saturn with its moons: at the reference time each moon appears once, where it was then;
    where moons stood in the other frames there is no residue."""
    from derot.core.derotate.engine import derotate

    frames = synth_frames(Planet.SATURN, SATURN_III, r_px=60, moons=True, rings=True, step_s=150.0)
    ep = T0 + 600 / 86400
    res = derotate(frames, ep)
    truth = truth_for(res, SATURN_III, moons=True, rings=True)
    out = res.image[..., 0].astype(float)
    m = res.measurement
    g, ms_ref = moon_positions(Planet.SATURN, ep)
    scale = m.eq_radius_px / g.eq_radius_arcsec
    checked = 0
    for k in (0, 8):  # where the moons were at the first and last frame
        _, ms = moon_positions(Planet.SATURN, frames[k].meas.time)
        for mo, mr in zip(ms, ms_ref, strict=True):
            x, y = m.sky_to_image(mo.offset.east_arcsec, mo.offset.north_arcsec, scale)
            xr, yr = m.sky_to_image(mr.offset.east_arcsec, mr.offset.north_arcsec, scale)
            if not (5 < x < 475 and 5 < y < 475) or math.hypot(x - xr, y - yr) < 6:
                continue
            xi, yi = round(float(x)), round(float(y))
            assert abs(out[yi, xi] - truth[yi, xi]) < 0.05 * 65535, mo.name  # no ghost
            checked += 1
    for mr in ms_ref:
        xr, yr = m.sky_to_image(mr.offset.east_arcsec, mr.offset.north_arcsec, scale)
        if 5 < xr < 475 and 5 < yr < 475 and not mr.occulted:
            xi, yi = round(float(xr)), round(float(yr))
            assert out[yi, xi] > 0.5 * truth[yi, xi], mr.name  # the real moon is there
    assert checked >= 1


def test_saturn_rings_are_preserved() -> None:
    from derot.core.derotate.engine import derotate, ring_front_mask

    frames = synth_frames(Planet.SATURN, SATURN_III, r_px=60, rings=True)
    res = derotate(frames, T0 + 480 / 86400)
    truth = truth_for(res, SATURN_III, rings=True)
    out = res.image[..., 0].astype(float)
    front = ring_front_mask(res.measurement, (480, 480))
    m = res.measurement
    ys, xs = np.mgrid[0:480, 0:480].astype(float)
    px, py = m.image_to_planet(xs, ys)
    ansae = (np.abs(px) > 1.5) & (np.abs(px) < 2.1) & (np.abs(py) < 0.05)
    for region in (front, ansae):
        assert region.sum() > 20
        assert np.median(np.abs(out[region] - truth[region])) < 0.03 * 65535


def test_session_helpers() -> None:
    from derot.core.derotate.session import MeasuredImage, choose_frames, output_name, series_epochs

    imgs = []
    for k in range(10):
        m = Measurement(Planet.SATURN, T0 + k * 180 / 86400, "x", 0, 0, 1, 0, False, 0.1, 0)
        imgs.append(MeasuredImage(Path(f"f{k}.tif"), m))
    ep = T0 + 600 / 86400
    near = choose_frames(imgs, ep, count=4)
    assert [i.path.name for i in near] == ["f2.tif", "f3.tif", "f4.tif", "f5.tif"]
    assert len(choose_frames(imgs, ep, window_min=6.1)) == 2  # 9 and 12 min, within ±3.05 of 10
    eps = series_epochs(imgs, window_min=12, every_min=5)
    assert len(eps) == 4 and abs((eps[0] - T0).sec - 360) < 1  # 27 min span
    assert (
        output_name("saturn", Time("2026-11-08T20:45:50", scale="utc"))
        == "2026-11-08-2045_8-Saturn_derot.tif"
    )
    assert (
        output_name("jupiter", Time("2026-11-08T20:45:58", scale="utc"))
        == "2026-11-08-2046_0-Jupiter_derot.tif"
    )


def test_derotate_cli(tmp_path: Path) -> None:
    import tifffile
    from typer.testing import CliRunner

    from derot.cli.main import app

    frames = synth_frames(Planet.JUPITER, JUPITER_II, n=5, step_s=180.0)
    for k, fr in enumerate(frames):
        p = tmp_path / f"f{k}-Jupiter.tif"
        tifffile.imwrite(p, fr.data, photometric="rgb")
        fr.meas.image = p.name
        save_sidecar(fr.meas, p)
    out = tmp_path / "out"
    r = CliRunner().invoke(app, ["derotate", str(tmp_path), "--ref", "mid", "--out", str(out)])
    assert r.exit_code == 0, r.output
    tifs = list(out.glob("*_derot.tif"))
    assert len(tifs) == 1
    m = load_sidecar(tifs[0].with_name(tifs[0].name + ".derot.json"))
    assert m.method == "derotated" and m.fit["frames"] == 5
    assert (tifs[0].with_name(tifs[0].name + ".derot-log.json")).exists()
    r = CliRunner().invoke(
        app,
        [
            "derotate",
            str(tmp_path),
            "--window",
            "6m",
            "--every",
            "3m",
            "--out",
            str(out / "series"),
        ],
    )
    assert r.exit_code == 0, r.output
    assert len(list((out / "series").glob("*_derot.tif"))) == 3


def _limb_notch(img, m) -> float:
    """Steepest fall just inside the limb / gentlest fall at the limb, along the limb profile
    (~1 for a smooth limb; well above 1 = a dark ring inside, a bright shoulder outside)."""
    import math

    from scipy import ndimage

    rs = np.arange(0.93, 1.06, 0.004)
    a = np.linspace(0, 2 * math.pi, 180, endpoint=False)
    fl = 1 - m.apparent_flattening
    lum = img.mean(axis=2) if img.ndim == 3 else img
    prof = []
    for r in rs:
        x, y = m.planet_to_image(r * np.cos(a), r * fl * np.sin(a))
        prof.append(
            ndimage.map_coordinates(
                lum.astype(float), [np.asarray(y), np.asarray(x)], order=1
            ).mean()
        )
    s = -np.diff(prof)
    inner = s[(rs[1:] > 0.965) & (rs[1:] < 0.99)].max()
    edge = s[(rs[1:] >= 0.995) & (rs[1:] < 1.012)].min()
    return float(inner / max(edge, 1e-9))


def test_no_dark_ring_inside_the_limb_on_soft_stacks() -> None:
    """Soft (raw) stacks of a small disc: correcting every sample by mu**k right up to the limb,
    where blur rather than limb darkening sets the brightness, left a dark ring just inside it
    (Saturn 2026-11-27). The measured limb profile fixes it."""
    from derot.core.derotate.engine import DerotateOptions, derotate

    frames = synth_frames(Planet.JUPITER, JUPITER_II, n=7, step_s=300.0, blur=4.0, ld=0.2, r_px=60)
    ep = frames[3].meas.time
    single = _limb_notch(frames[3].data, frames[3].meas)
    new = derotate(frames, ep, DerotateOptions())
    old = derotate(frames, ep, DerotateOptions(ld_model="power", ld_taper=None))
    assert _limb_notch(old.image, old.measurement) > single + 0.3  # the test sees the ring
    assert _limb_notch(new.image, new.measurement) < single + 0.15
