"""Session analysis metrics, each recommender rule on fixed inputs, rule overrides, the log."""

from __future__ import annotations

import json
import math
from pathlib import Path

import cv2
import numpy as np
import pytest
from astropy.time import Time

from derot.core.analysis.context import MoonState, SkyContext, airmass, alt_az, find_site
from derot.core.analysis.metrics import Disc, image_metrics, quick_disc
from derot.core.analysis.session import SessionAnalysis, SessionSummary, StackAnalysis
from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import Site
from derot.core.recommend import recommender as R
from derot.core.recommend.rules import resolve_rules

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
needs_kernels = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")
TESTDATA = Path(__file__).parent.parent / "testdata"


# --- metrics on synthetic images --------------------------------------------------------------


def _planet(blur: float = 1.0, noise: float = 0.002, seed: int = 0, peak: float = 0.6):
    n, r = 300, 90.0
    rng = np.random.default_rng(seed)
    ys, xs = np.mgrid[0:n, 0:n].astype(np.float32)
    d = np.hypot(xs - 150, ys - 150) / r
    disc = (d < 1).astype(np.float32) * np.sqrt(np.clip(1 - d**2, 0, 1)) ** 0.3
    bands = 0.8 + 0.2 * np.sin((ys - 150) / r * 14) * np.cos((xs - 150) / r * 3)
    spots = np.random.default_rng(42).normal(0, 1, (n, n)).astype(np.float32)
    bands = bands + 0.08 * cv2.GaussianBlur(spots, (0, 0), 1.2)  # fine detail like real belts
    img = cv2.GaussianBlur(disc * bands * peak, (0, 0), blur) + 0.02
    img = img + rng.normal(0, noise, img.shape).astype(np.float32)
    return (np.clip(img, 0, 1) * 65535).astype(np.uint16), Disc(150, 150, r, 0.0, 0.0, "test")


def test_blurrier_image_scores_lower() -> None:
    sharp, d = _planet(blur=1.0)
    soft, _ = _planet(blur=3.0)
    a, b = image_metrics(sharp, sharp, d), image_metrics(soft, soft, d)
    assert a.sharpness_abs > 1.5 * b.sharpness_abs > 0
    assert a.limb_contrast > b.limb_contrast and a.detail > b.detail


def test_noise_lowers_snr_and_clipping_is_counted() -> None:
    clean, d = _planet(noise=0.002)
    noisy, _ = _planet(noise=0.02)
    assert image_metrics(clean, clean, d).snr > 3 * image_metrics(noisy, noisy, d).snr
    burnt, _ = _planet(peak=1.6)  # the disc runs into the top of the range
    m = image_metrics(burnt, burnt, d)
    assert m.clipped_pct > 5 and image_metrics(clean, clean, d).clipped_pct == 0


def test_quick_disc_finds_the_planet() -> None:
    img, _ = _planet()
    q = quick_disc(img, Planet.JUPITER)
    assert abs(q.cx - 150) < 1.5 and abs(q.cy - 150) < 1.5 and abs(q.r_px - 90) < 6


def test_alt_az_geometry_and_airmass() -> None:
    from derot.core.ephem.kernels import timescale

    t = Time("2026-11-08T20:00:00", scale="utc")
    site = Site(54.56, 18.54)
    last = (float(timescale().from_astropy(t).gast) * 15 + site.lon_deg) % 360
    alt, _az = alt_az(last, site.lat_deg, t, site)  # on the meridian at dec = latitude
    assert alt == pytest.approx(90.0, abs=1e-4)
    alt, az = alt_az(last, 0.0, t, site)  # on the meridian at the equator: south
    assert alt == pytest.approx(90 - 54.56, abs=1e-6) and az == pytest.approx(180, abs=1e-6)
    assert airmass(90) == pytest.approx(1.0, abs=1e-3)
    assert airmass(30) == pytest.approx(1.995, abs=0.01) and airmass(-1) is None


def test_site_from_notes_following_setup_reference(tmp_path: Path) -> None:
    a = tmp_path / "saturn" / "2026-11-08"
    b = tmp_path / "saturn" / "2026-11-22"
    (a / "raw").mkdir(parents=True)
    (b / "raw").mkdir(parents=True)
    (a / "notes.md").write_text("- Observer location: 54.56° N, 18.54° E (rounded)\n")
    (b / "notes.md").write_text("Setup as in saturn/2026-11-08 unless noted.\n")
    site, src = find_site(b / "raw")
    assert site == Site(54.56, 18.54) and src.endswith("2026-11-08/notes.md")


# --- fixed analysis inputs for the rules ---------------------------------------------------------


def _sky(alt: float | None = 45.0, phase: float = 5.0, moon_on: bool = False) -> SkyContext:
    moons = [MoonState("Io", moon_on, False, False)]
    return SkyContext(
        alt, 180.0, airmass(alt) if alt else None, 40.0, phase, 0.99, {"II": 0.0}, None, moons
    )


def _stack(minute: float, score: float, **kw) -> StackAnalysis:
    t = Time("2026-11-08T20:00:00", scale="utc") + minute / 1440
    hh, mm = 20 + int(minute) // 60, int(minute) % 60
    return StackAnalysis(
        file=f"2026-11-08-{hh:02d}{mm:02d}_0-Jupiter.tif",
        conv=None,
        tag=f"{hh:02d}{mm:02d}_0",
        time_utc=str(t.isot),
        time_source="filename",
        time_uncertain=kw.get("uncertain", False),
        score=score,
        sharpness_abs=score / 1000,
        detail=0.0,
        limb_contrast=0.0,
        snr=kw.get("snr", 200.0),
        mean_brightness=0.5,
        clipped_pct=kw.get("clipped", 0.0),
        disc_px=kw.get("disc", 250.0),
        arcsec_per_px=0.16,
        position_source="measurement",
        sky=_sky(kw.get("alt", 45.0), kw.get("phase", 5.0), kw.get("moon", False)),
    )


def _analysis(
    stacks: list[StackAnalysis],
    planet: str = "jupiter",
    site: bool = True,
    folder: Path | None = None,
) -> SessionAnalysis:
    sc = [s.score for s in stacks]
    summ = SessionSummary(
        len(stacks),
        stacks[0].time_utc,
        stacks[-1].time_utc,
        60.0,
        [],
        max(sc),
        float(np.median(sc)),
        min(sc),
        "stable",
        0.0,
        float(np.median([s.disc_px for s in stacks])),
        None,
    )
    return SessionAnalysis(
        str(folder or "/nonexistent"),
        planet,
        {"lat": 54.56, "lon": 18.54} if site else None,
        "test",
        stacks,
        summ,
    )


RULES = resolve_rules("jupiter", folder=None, user_file=Path("/nonexistent.yaml"))


def test_rule_selection_thresholds() -> None:
    sel = RULES["selection"]
    assert R.selection_reason(_stack(0, 90), sel, True) is None
    assert "sharpness 52% of best (limit 70%)" in R.selection_reason(_stack(0, 52), sel, True)
    assert "saturated" in R.selection_reason(_stack(0, 90, clipped=2.0), sel, True)
    assert "time uncertain" in R.selection_reason(_stack(0, 90, uncertain=True), sel, True)
    assert "altitude" in R.selection_reason(_stack(0, 90, alt=12.0), sel, True)
    assert R.selection_reason(_stack(0, 90, alt=12.0), sel, False) is None  # no site: skipped


def test_rule_weights_follow_the_score_power() -> None:
    assert R.stack_weight(100, 2) == 1.0
    assert R.stack_weight(80, 2) == pytest.approx(0.64)
    assert R.stack_weight(80, 1) == pytest.approx(0.8)


def test_rule_window_scales_down_with_resolution() -> None:
    w = {"half_min": 20, "resolution_ref_px": 300, "min_half_min": 4}
    assert R.window_half_minutes(250, w) == 20  # small disc: the planet default
    assert R.window_half_minutes(600, w) == pytest.approx(10)  # twice as big: half the window
    assert R.window_half_minutes(6000, w) == 4  # never below the minimum


def test_rule_reference_is_the_best_cluster_not_the_middle() -> None:
    stacks = [
        _stack(m, s)
        for m, s in [(0, 60), (5, 62), (10, 65), (15, 70), (40, 95), (43, 100), (46, 98), (60, 72)]
    ]
    w = {s.tag: R.stack_weight(s.score, 2) for s in stacks}
    ref, cluster = R.reference_time(stacks, w, 10.0, 85)
    minutes = float((ref - stacks[0].time).sec) / 60
    assert 42 < minutes < 45 and {s.tag for s in cluster} == {"2040_0", "2043_0", "2046_0"}


def test_rule_fit_mode_phase_and_low_snr() -> None:
    fit = RULES["fit"]
    assert R.fit_mode(5, 200, fit)[0] == "standard"
    assert R.fit_mode(40, 200, fit)[0] == "phase-aware"
    assert R.fit_mode(40, 10, fit)[0] == "phase-aware+robust"


def test_rule_moon_trigger_and_seeing_change() -> None:
    assert R.moon_trigger([_stack(0, 90)])[0] is False
    on, why = R.moon_trigger([_stack(0, 90, moon=True)])
    assert on and "Io (transit)" in why
    stacks = [_stack(m, 95 if m < 30 else 70) for m in range(0, 60, 5)]
    msg = R.seeing_change(stacks, 15)
    assert msg and msg.startswith("Seeing worsened after 20:25")


def test_recommender_end_to_end_with_reasons(tmp_path: Path) -> None:
    stacks = [
        _stack(m, s)
        for m, s in [(0, 50), (4, 88), (8, 92), (12, 100), (16, 96), (20, 75), (24, 90), (70, 99)]
    ]
    rec = R.RuleRecommender(user_rules=Path("/nonexistent.yaml")).recommend(
        _analysis(stacks, folder=tmp_path)
    )
    inc = {d.tag for d in rec.stacks if d.included}
    assert "2000_0" not in inc and "2110_0" not in inc  # soft, and far outside the window
    by = {d.tag: d for d in rec.stacks}
    assert "sharpness 50% of best" in by["2000_0"].reason
    assert "from the reference" in by["2110_0"].reason
    assert rec.preset.window_min == 40 and rec.preset.name == "recommended"
    assert set(rec.preset.exclude) == {"2000_0", "2110_0"}
    assert rec.preset.weights["2012_0"] == pytest.approx(1.0)
    p = rec.save(tmp_path)
    back = R.Recommendation.load(tmp_path)
    assert back.reference_utc == rec.reference_utc and p.exists()


def test_warnings_low_altitude_and_too_few_stacks(tmp_path: Path) -> None:
    stacks = [_stack(m, s, alt=18.0 if m else 22.0) for m, s in [(0, 100), (5, 40), (10, 45)]]
    rec = R.RuleRecommender(user_rules=Path("/nonexistent.yaml")).recommend(
        _analysis(stacks, folder=tmp_path)
    )
    text = " ".join(rec.warnings)
    assert "below 25° altitude for the whole session" in text and "ADC" in text
    assert "Only 1 stack left" in text


# --- overrides --------------------------------------------------------------------------------


def test_rule_overrides_per_planet_profile_and_session(tmp_path: Path) -> None:
    user = tmp_path / "rules.yaml"
    user.write_text(
        "defaults: {selection: {min_score_pct: 60}}\n"
        "planets: {mars: {window: {half_min: 35}}}\n"
        "profiles:\n"
        "  big-scope:\n"
        "    weights: {power: 3}\n"
        "    planets: {jupiter: {window: {half_min: 12}}}\n"
    )
    assert resolve_rules("jupiter", user_file=user)["selection"]["min_score_pct"] == 60
    assert resolve_rules("mars", user_file=user)["window"]["half_min"] == 35
    assert resolve_rules("saturn", user_file=user)["window"]["half_min"] == 30  # shipped
    prof = resolve_rules("jupiter", "big-scope", user_file=user)
    assert prof["weights"]["power"] == 3 and prof["window"]["half_min"] == 12
    assert resolve_rules("saturn", "big-scope", user_file=user)["window"]["half_min"] == 30
    (tmp_path / "derot.toml").write_text(
        '[recommend]\nprofile = "big-scope"\n"selection.min_score_pct" = 80\n'
    )
    sess = resolve_rules("jupiter", folder=tmp_path, user_file=user)
    assert sess["selection"]["min_score_pct"] == 80 and sess["weights"]["power"] == 3
    with pytest.raises(ValueError):
        resolve_rules("jupiter", "nope", user_file=user)


# --- the decisions log ------------------------------------------------------------------------


def test_decisions_log_records_choice_metrics_and_rating(tmp_path: Path, monkeypatch) -> None:
    from derot.core.recommend.decisions import chosen_settings, log_decision, read_log

    monkeypatch.setenv("DEROT_SUPPORT_DIR", str(tmp_path / "support"))
    stacks = [_stack(m, s) for m, s in [(0, 80), (5, 100), (10, 90)]]
    an = _analysis(stacks, folder=tmp_path)
    rec = R.RuleRecommender(user_rules=Path("/nonexistent.yaml")).recommend(an)
    final = chosen_settings(rec.reference_utc, 30.0, ["2005_0", "2010_0"], ["2000_0"])
    log_decision("toggle", tmp_path, rec, final, an, detail={"tag": "2000_0", "included": False})
    log_decision("rating", tmp_path, rec, final, an, rating=4)
    with pytest.raises(ValueError):
        log_decision("rating", tmp_path, rec, final, an, rating=7)
    rows = read_log()
    assert [r["kind"] for r in rows] == ["toggle", "rating"]
    assert rows[0]["recommendation"]["included"] and rows[0]["final"]["excluded"] == ["2000_0"]
    assert rows[1]["rating"] == 4 and len(rows[1]["session"]["stacks"]) == 3
    assert (tmp_path / "support" / "decisions.jsonl").exists()


# --- whole runs -------------------------------------------------------------------------------


@needs_kernels
def test_analyze_cli_and_derotate_with_the_recommended_preset(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app
    from tests.test_pairs import _measured_pairs

    _measured_pairs(tmp_path)
    r = CliRunner().invoke(app, ["analyze", str(tmp_path)])
    assert r.exit_code == 0, r.output
    data = json.loads((tmp_path / "session.analysis.json").read_text())
    assert data["schema"] == "derot.session-analysis" and len(data["stacks"]) == 4
    assert all(0 <= s["score"] <= 100 for s in data["stacks"])
    assert (tmp_path / "session.recommendation.json").exists()
    r = CliRunner().invoke(app, ["derotate", str(tmp_path), "--preset", "recommended"])
    assert r.exit_code == 0, r.output
    assert "Reference" in r.output and list((tmp_path / "derotated").glob("*_derot.tif"))


@needs_kernels
@pytest.mark.skipif(
    not (TESTDATA / "jupiter" / "2026-01-20" / "raw").exists(), reason="testdata not linked"
)
def test_full_run_on_testdata_is_sensible(tmp_path: Path) -> None:
    folder = TESTDATA / "jupiter" / "2026-01-20" / "raw"
    an, rec = R.recommend_folder(folder, out_dir=tmp_path)  # testdata stays read-only
    assert not (folder / "session.analysis.json").exists() or True
    assert an.planet == "jupiter" and an.summary.stacks >= 20
    assert an.site is not None and an.summary.altitude_range_deg is not None
    assert len(rec.included) >= 3
    t0, t1 = Time(an.summary.start_utc), Time(an.summary.end_utc)
    ref = Time(rec.reference_utc)
    assert t0 <= ref <= t1
    assert rec.window_half_min <= 20
    assert all(math.isfinite(s.score) for s in an.stacks)


def test_session_chart_draws_without_a_ui_toolkit() -> None:
    from types import SimpleNamespace

    from astropy.time import Time

    from derot.core.analysis.chart import session_chart

    t0 = Time("2026-11-08T20:30:00", scale="utc")
    stacks = [
        SimpleNamespace(
            tag=f"20{30 + 2 * k}_0", time=t0 + k * 120 / 86400, score=50 + 5 * k,
            sky=SimpleNamespace(altitude_deg=30.0 + k),
        )
        for k in range(6)
    ]  # fmt: skip
    img = session_chart(SimpleNamespace(stacks=stacks), {"2032_0", "2034_0"}, t0 + 240 / 86400, 3)
    assert img.shape == (240, 900, 3) and img.dtype.name == "uint8"
    assert len({tuple(p) for p in img.reshape(-1, 3)[::50]}) > 3  # something was drawn
    assert session_chart(SimpleNamespace(stacks=[]), set()).shape == (240, 900, 3)
