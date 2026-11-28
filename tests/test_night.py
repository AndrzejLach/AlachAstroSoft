"""Phase 5: presets, night discovery, the whole-night pipeline, resume and cancel."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import numpy as np
import pytest
import tifffile
from astropy.time import Time

from derot.core.batch import presets as P
from derot.core.batch.night import discover, family_of, process_night
from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.rotation import JUPITER_II, SATURN_III
from derot.core.measure.model import Measurement, load_sidecar, sidecar_path
from derot.core.measure.synth import SynthOptions, render_textured, spotty_texture

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
needs_kernels = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")


def test_family_ignores_timestamp_and_digits() -> None:
    assert (
        family_of("2026-11-08-2044_8-Saturn_pipp_lapl6_ap42_conv.tif")
        == family_of("2026-11-08-2113_0-Saturn_pipp_lapl6_ap38_conv.tif")
        == "saturn_pipp_lapl_ap_conv"
    )
    assert family_of("2026-11-08-2045_8-Saturn_pipp_lapl6_ap42_conv_WS.png").endswith("_ws")
    assert family_of("2026-11-08-2040.4-Saturn_conv.tif") == "saturn_conv"


def test_presets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEROT_PRESETS", str(tmp_path / "presets"))
    assert P.resolve(None).name == "series-20m"
    assert P.resolve("single-mid").mode == "mid"
    mine = P.Preset(name="quick", mode="count", count=5, formats=("tif", "png"))
    P.save_user_preset(mine)
    assert P.available()["quick"].count == 5
    assert P.available()["quick"].formats == ("tif", "png")
    night = tmp_path / "night"
    night.mkdir()
    (night / "derot.toml").write_text('preset = "quick"\n[night]\ncount = 3\nview = "captured"\n')
    p = P.resolve(None, night)
    assert (p.name, p.count, p.view) == ("quick", 3, "captured")
    (night / "derot.toml").write_text("[night]\nbogus = 1\n")
    with pytest.raises(ValueError):
        P.resolve(None, night)
    with pytest.raises(ValueError):
        P.resolve("nope")


def _write_stack(
    path: Path,
    planet: Planet,
    t: Time,
    system,
    size: int = 480,
    r: float = 120.0,
    rot: float = 4.0,
    seed: int = 0,
) -> None:
    g = planet_geometry(planet, t)
    m = Measurement(
        planet, t, "x", size / 2, size / 2, r, rot, False, g.apparent_flattening, g.pole_pa_deg
    )
    img = render_textured(
        m,
        spotty_texture(),
        system,
        SynthOptions(
            width=size,
            height=size,
            noise=0.01,
            seed=seed,
            ring_b_deg=g.de_centric_deg if planet is Planet.SATURN else None,
        ),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    tifffile.imwrite(path, img, photometric="rgb")


def make_night(root: Path) -> Path:
    """Two planets, two image sizes, junk in processed/, a WinJUPOS output, a stray copy."""
    night = root / "2026-11-08"
    t0 = Time("2026-11-08T20:30:00", scale="utc")
    for k in range(5):
        t = t0 + k * 150 / 86400
        hhmm = t.to_datetime().hour * 100 + t.to_datetime().minute
        tenth = t.to_datetime().second // 6
        _write_stack(
            night
            / "raw"
            / "jupiter"
            / f"2026-11-08-{hhmm:04d}_{tenth}-Jupiter_lapl6_ap3{k}_conv.tif",
            Planet.JUPITER,
            t,
            JUPITER_II,
            seed=k,
        )
        _write_stack(
            night / "raw" / "saturn" / f"2026-11-08-{hhmm:04d}_{tenth}-Saturn_conv.tif",
            Planet.SATURN,
            t,
            SATURN_III,
            size=320,
            r=40.0,
            seed=k,
        )
    # things that must be ignored
    _write_stack(
        night / "processed" / "2026-11-08-2035_0-Jupiter_final.tif", Planet.JUPITER, t0, JUPITER_II
    )
    _write_stack(
        night / "raw" / "jupiter" / "2026-11-08-2035_0-Jupiter_lapl6_ap30_conv_WS.tif",
        Planet.JUPITER,
        t0,
        JUPITER_II,
    )
    wj = night / "raw" / "jupiter" / "2026-11-08-2034_0-Jupiter_derotated.png"
    wj.write_bytes(b"")  # unreadable on purpose: must be skipped before reading
    (night / "raw" / "jupiter" / "2026-11-08-2034_0-Jupiter_derotated.ims.xml").write_text(
        "<x><DerotationNumberOfUsedImages>5</DerotationNumberOfUsedImages></x>"
    )
    return night


@needs_kernels
def test_discover(tmp_path: Path) -> None:
    night = make_night(tmp_path)
    groups, notes = discover([night], P.BUILTIN["single-mid"])
    got = sorted((g.planet.value, len(g.files), g.size) for g in groups)
    assert got == [("jupiter", 5, (480, 480)), ("saturn", 5, (320, 320))]
    assert any("_ws" in n for n in notes)  # the stray sharpened copy is too small a group


@needs_kernels
def test_process_night_resume_and_report(tmp_path: Path) -> None:
    night = make_night(tmp_path)
    preset = P.Preset(name="t", mode="mid", window_min=30.0, formats=("tif", "png"), workers=2)
    events: list[dict] = []
    report = process_night([night], preset, emit=events.append)
    assert not report.errors, report.errors
    assert {e["kind"] for e in events} >= {"plan", "step", "group-done", "done"}
    for g in report.groups:
        assert g["measured"] == 5 and len(g["outputs"]) == 1
        out = Path(g["outputs"][0])
        assert out.exists() and out.with_suffix(".png").exists()
        assert load_sidecar(out.with_name(out.name + ".derot.json")).method == "derotated"
    rep = json.loads((night / "derot-night" / "report.json").read_text())
    assert rep["preset"] == "t" and len(rep["groups"]) == 2
    assert (night / "derot-night" / "summary.png").exists()
    stamp = {p: p.stat().st_mtime for p in night.rglob("*.derot.json")}
    # second run: nothing redone
    report2 = process_night([night], preset)
    assert {p: p.stat().st_mtime for p in night.rglob("*.derot.json")} == stamp
    assert all(g["measured"] == 5 for g in report2.groups)
    # orientation was found from the moons? (synthetic frames have none) -> sunlit or unknown
    jup = next(f for f in (night / "raw" / "jupiter").glob("*_conv.tif"))
    assert sidecar_path(jup).exists()


@needs_kernels
def test_cancel_stops_early(tmp_path: Path) -> None:
    night = make_night(tmp_path)
    cancel = threading.Event()
    cancel.set()
    report = process_night([night], P.BUILTIN["single-mid"], cancel=cancel)
    assert report.cancelled and not report.groups


def test_night_cli_dry_run(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app

    if not HAVE_KERNELS:
        pytest.skip("kernels missing")
    night = make_night(tmp_path)
    r = CliRunner().invoke(app, ["night", str(night), "--dry-run", "--preset", "single-mid"])
    assert r.exit_code == 0, r.output
    assert "jupiter" in r.output and "saturn" in r.output
    assert not list(night.rglob("*.derot.json"))  # dry run writes nothing
    r = CliRunner().invoke(app, ["presets"])
    assert "series-20m" in r.output


def test_bundled_kernel_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    bundle = tmp_path / "bundle"
    (bundle / "kernels").mkdir(parents=True)
    (bundle / "kernels" / "de440s.bsp").write_bytes(b"x")
    monkeypatch.delenv("DEROT_KERNELS", raising=False)
    monkeypatch.setattr(kernels, "user_kernel_dir", lambda: tmp_path / "empty")
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    assert kernels.kernel_dir() == bundle / "kernels"
    monkeypatch.setenv("DEROT_KERNELS", str(tmp_path / "mine"))
    assert kernels.kernel_dir() == tmp_path / "mine"
    _ = np  # keep numpy import used for parity with other test modules
