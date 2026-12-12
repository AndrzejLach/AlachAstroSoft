"""Equipment: setups, derived optics, storage, scale and dispersion checks."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from derot.core.capture.equipment import (
    Camera,
    Equipment,
    EquipmentError,
    Scope,
    Setup,
    dispersion_arcsec,
    dispersion_check,
    example_equipment,
    load_equipment,
    measured_barlow,
    measured_summary,
    record_scale,
    refractivity,
    save_equipment,
    scale_check,
    session_optics,
)


def test_owner_optics_by_hand() -> None:
    o = example_equipment().optics()
    # GSO 8" CC f/12 (2436 mm) x 1.5 barlow, 2.9 um pixels
    assert o.efl_mm == pytest.approx(3654.0)
    assert o.f_ratio == pytest.approx(3654 / 203)
    assert o.arcsec_per_px == pytest.approx(206.264806 * 2.9 / 3654, rel=1e-9)  # 0.1637"/px
    assert o.rayleigh_arcsec == pytest.approx(1.22 * 550e-9 / 0.203 * 206264.806)  # 0.68"
    assert o.dawes_arcsec == pytest.approx(116 / 203)
    assert o.nyquist_f_ratio == pytest.approx(2 * 2.9 / 0.55)  # f/10.5
    assert o.sampling == "good"  # f/18 on 2.9 um = 6.2 x pixel
    assert o.fov_arcmin is not None and o.fov_arcmin[0] == pytest.approx(
        1936 * o.arcsec_per_px / 60
    )
    assert o.adc and o.camera.bayer == "RGGB"
    # Saturn 2026-11 measured 0.1565"/px -> the barlow works at 1.569x, not 1.5x
    assert measured_barlow(o, 0.1565) == pytest.approx(1.569, abs=0.001)
    assert scale_check(o, 0.1565) is None  # within tolerance of the nominal barlow
    w = scale_check(o, 0.1637 * 1.5)
    assert w is not None and "coarser" in w and "1.00x" in w
    no_barlow = example_equipment().optics(barlow=0)
    assert no_barlow.barlow == 1 and no_barlow.efl_mm == 2436


def test_sampling_words() -> None:
    sc = Scope("s", 100, 500)
    cam = Camera("c", 3.75)
    assert Equipment([sc], [cam], [Setup("a", "s", "c")]).optics("a").sampling == "under"  # f/5
    assert Equipment([sc], [cam], [Setup("a", "s", "c", barlow=6)]).optics("a").sampling == "over"


def test_save_load_round_trip_and_checks(tmp_path: Path) -> None:
    eq = example_equipment()
    eq.scopes.append(Scope('Name with "quotes" ł', 127, 1500, "maksutov", 0.3))
    eq.cameras.append(Camera("Mono", 3.75, 1280, 960, "mono", 12))
    eq.setups.append(Setup("Mak + mono", eq.scopes[1].name, "Mono", 0, False))
    eq.active = "Mak + mono"
    p = save_equipment(eq, tmp_path / "equipment.toml")
    back = load_equipment(p)
    assert back == eq
    assert back.optics().camera.bayer is None
    bad = Equipment.from_json({**eq.to_json(), "active": "nope"})
    with pytest.raises(EquipmentError, match="active setup"):
        bad.check()
    with pytest.raises(EquipmentError, match="no scope"):
        Equipment.from_json(
            {**eq.to_json(), "setups": [{"name": "x", "scope": "?", "camera": "Mono"}]}
        ).check()
    with pytest.raises(EquipmentError, match="pixel size"):
        Camera("x", 0.1).check()
    with pytest.raises(EquipmentError, match="two scopes"):
        Equipment([eq.scopes[0], eq.scopes[0]], eq.cameras, []).check()
    assert load_equipment(tmp_path / "missing.toml") == Equipment()  # nothing assumed


def test_folder_pins_setup_and_barlow(tmp_path: Path) -> None:
    eq = example_equipment()
    eq.setups.append(Setup("no barlow", eq.setups[0].scope, eq.setups[0].camera, 0, False))
    night = tmp_path / "saturn" / "2026-11-27"
    night.mkdir(parents=True)
    assert session_optics(night, eq).setup == eq.active  # type: ignore[union-attr]
    (tmp_path / "saturn" / "derot.toml").write_text(
        '[equipment]\nsetup = "no barlow"\nbarlow = 2.0\n'
    )
    o = session_optics(night, eq)
    assert o is not None and o.setup == "no barlow" and o.barlow == 2.0 and not o.adc


def test_measured_scales_summary(tmp_path: Path) -> None:
    o = example_equipment().optics()
    f = tmp_path / "m.jsonl"
    for k, s in enumerate([0.1560, 0.1565, 0.1570]):
        record_scale(o, s, f"night{k}", f)
    record_scale(o, 0.1565, "night0", f)  # the same night again replaces it
    s = measured_summary(o.setup, 1.5, f)
    assert s is not None and s["nights"] == 3 and s["barlow"] == pytest.approx(1.569, abs=0.001)
    assert measured_summary(o.setup, 2.0, f) is None


def test_refractivity_and_dispersion() -> None:
    # Edlen standard air at 589 nm: n - 1 = 2.7717e-4 at 15 C, 1013.25 hPa
    assert refractivity(0.589, temp_c=15.0) == pytest.approx(2.7717e-4, rel=1e-3)
    d45 = dispersion_arcsec(45.0, temp_c=15.0)
    dn = refractivity(0.47, temp_c=15.0) - refractivity(0.62, temp_c=15.0)
    assert d45 == pytest.approx(dn * 206264.806)  # tan(45) = 1
    assert 0.6 < d45 < 1.1  # about 0.8" between B and R at 45 degrees
    assert dispersion_arcsec(20.0) > 2.5 * dispersion_arcsec(45.0)
    assert dispersion_arcsec(30.0, elevation_m=2000) < dispersion_arcsec(30.0)


def test_dispersion_check_with_and_without_adc() -> None:
    eq = example_equipment()
    o = eq.optics()  # ADC on
    alt = [25.0, 26.0, 27.0]
    pred_px = dispersion_arcsec(26.0) / o.arcsec_per_px
    info, w = dispersion_check(o, [0.3, 0.4, 0.3], alt)
    assert w is None and info["residual_share"] < 0.2  # ADC doing its job
    info, w = dispersion_check(o, [pred_px * 0.8] * 3, alt)
    assert w is not None and w.startswith("ADC")
    o2 = eq.optics(adc=False)
    info, w = dispersion_check(o2, [pred_px] * 3, alt)
    assert (
        w is not None
        and w.startswith("No ADC")
        and math.isclose(info["residual_share"], 1.0, abs_tol=0.05)
    )


def _save_example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """This test's own support folder with the example set saved (as a user would)."""
    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(tmp_path / "support"))
    save_equipment(example_equipment())


def test_rules_profile_follows_the_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from derot.core.recommend.rules import resolve_rules

    _save_example(tmp_path, monkeypatch)

    user = tmp_path / "rules.yaml"
    user.write_text('profiles:\n  "C8 CC + ASI462MC":\n    selection: {min_score_pct: 77}\n')
    r = resolve_rules("saturn", None, tmp_path, user)
    assert r["_meta"]["profile"] == "C8 CC + ASI462MC" and r["selection"]["min_score_pct"] == 77
    assert resolve_rules("saturn", None, tmp_path)["_meta"]["profile"] is None  # no such profile


def test_collimation_obstruction_check() -> None:
    from derot.core.collimate.measure import measure
    from derot.core.collimate.session import CollimationSession, SessionOptions
    from derot.core.collimate.synth import DonutSpec, render_donut

    r = measure(render_donut(DonutSpec(obstruction=0.35, off_x=0.05)))
    s = CollimationSession(SessionOptions(expected_obstruction=0.35))
    for _ in range(3):
        s.add(r)
    assert not [w for w in s.warnings() if "obstruction" in w]
    s.opts.expected_obstruction = 0.5
    assert any("defocus more" in w for w in s.warnings())


def test_planets_disc_and_altitude(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Capture tab: expected disc in px and altitude (checked against Skyfield's own alt/az)."""
    from skyfield.api import wgs84

    from derot.core.ephem.kernels import KernelMissing, load_planetary, timescale
    from derot.service.equipment_api import planets

    try:
        eph = load_planetary()
    except KernelMissing:
        pytest.skip("JPL kernels not downloaded")

    _save_example(tmp_path, monkeypatch)
    monkeypatch.setenv("DEROT_SITE", "52.23,21.01")
    d = planets(None, "2026-11-08T20:45:50")
    assert d["site"]
    sat = next(p for p in d["planets"] if p["planet"] == "saturn")
    o = example_equipment().optics()
    assert sat["disc_px"] == pytest.approx(sat["diameter_arcsec"] / o.arcsec_per_px, abs=0.1)
    ts = timescale()
    here = eph["earth"] + wgs84.latlon(52.23, 21.01)
    obs = here.at(ts.utc(2026, 11, 8, 20, 45, 50)).observe(eph["saturn barycenter"])
    alt = obs.apparent().altaz()[0]
    assert sat["altitude_deg"] == pytest.approx(alt.degrees, abs=0.1)
    monkeypatch.delenv("DEROT_SITE")


def test_save_site_keeps_other_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from derot.core.config import default_site, save_site, site_source
    from derot.core.ephem.geometry import Site
    from derot.service.equipment_api import save_site_api, site_state

    cfg = tmp_path / "derot" / "config.toml"
    monkeypatch.setenv("DEROT_CONFIG", str(cfg))
    monkeypatch.delenv("DEROT_SITE", raising=False)
    assert default_site() is None and site_source() == "none"
    cfg.parent.mkdir()
    cfg.write_text('[other]\nkey = "x"\n\n[site]\nlat = 1\nlon = 2\n\n[more]\nn = 3\n')
    save_site(Site(54.56, 18.54, 20))
    assert default_site() == Site(54.56, 18.54, 20) and site_source() == "config"
    text = cfg.read_text()
    assert '[other]\nkey = "x"' in text and "[more]\nn = 3" in text and text.count("[site]") == 1
    with pytest.raises(ValueError, match="latitude"):
        save_site(Site(95, 0))
    st = save_site_api({"lat": 50.06, "lon": 19.94, "elevation_m": 219})
    assert st["lat"] == 50.06 and st["elevation_m"] == 219 and st["source"] == "config"
    assert save_site_api({"clear": True})["source"] == "none" and "[more]" in cfg.read_text()
    monkeypatch.setenv("DEROT_SITE", "10,20")
    assert site_state()["source"] == "env" and site_state()["lat"] == 10


def test_no_equipment_until_set_up(tmp_path: Path) -> None:
    """A new user starts with no equipment: nothing about anyone's setup is assumed."""
    from derot.core.capture.equipment import NO_EQUIPMENT

    eq = load_equipment(tmp_path / "equipment.toml")
    assert eq.setups == [] and eq.active == ""
    with pytest.raises(EquipmentError, match="Settings -> Equipment"):
        eq.optics()
    assert NO_EQUIPMENT.startswith("no equipment")
    assert session_optics(tmp_path, eq) is None
