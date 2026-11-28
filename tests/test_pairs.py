"""Raw + sharpened stack pairs: pairing, measuring on the twin, derotating both."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
import tifffile
from astropy.io import fits
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.io.pairs import conv_suffix, pair_stacks
from derot.core.measure.model import Measurement, load_sidecar, save_sidecar, sidecar_path

try:
    kernels.load_planetary()
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
needs_kernels = pytest.mark.skipif(not HAVE_KERNELS, reason="kernels missing")


def _tif(path: Path, w: int = 64, h: int = 48) -> Path:
    tifffile.imwrite(path, np.zeros((h, w), np.uint16))
    return path


# --- pairing ----------------------------------------------------------------------------------


def test_pairing_matches_names_suffixes_sizes_and_reports_orphans(tmp_path: Path) -> None:
    a, a_c = _tif(tmp_path / "a.tif"), _tif(tmp_path / "a_conv.tif")
    cv2.imwrite(str(tmp_path / "b.png"), np.zeros((30, 40), np.uint8))
    cv2.imwrite(str(tmp_path / "b_conv.png"), np.zeros((30, 40), np.uint8))
    fits.writeto(tmp_path / "f.fits", np.zeros((20, 25), np.float32))
    fits.writeto(tmp_path / "f_conv.fits", np.zeros((20, 25), np.float32))
    c, c_c = _tif(tmp_path / "c.tif"), _tif(tmp_path / "c_conv.tif", w=60)  # cropped differently
    d = _tif(tmp_path / "d.tif")  # raw without twin
    e_c = _tif(tmp_path / "e_conv.tif")  # twin without raw
    _tif(tmp_path / "a_derot.tif")  # our own output: ignored
    files = sorted(tmp_path.iterdir())
    res = pair_stacks(files)
    by_badge = {
        (p.raw.name if p.raw else None, p.conv.name if p.conv else None): p.badge for p in res.pairs
    }
    assert by_badge[("a.tif", "a_conv.tif")] == "raw + conv"
    assert by_badge[("b.png", "b_conv.png")] == "raw + conv"
    assert by_badge[("f.fits", "f_conv.fits")] == "raw + conv"
    # size mismatch: refused, both kept as orphans, and said so
    assert by_badge[("c.tif", None)] == "raw only" and by_badge[(None, "c_conv.tif")] == "conv only"
    assert any("sizes differ" in n and "c.tif" in n for n in res.notes)
    # orphans in both directions are reported
    assert by_badge[("d.tif", None)] == "raw only" and by_badge[(None, "e_conv.tif")] == "conv only"
    assert any(d.name in n for n in res.notes) and any(e_c.name in n for n in res.notes)
    assert not any("derot" in str(p.primary) for p in res.pairs)
    pa = next(p for p in res.pairs if p.raw == a)
    assert pa.measure_path == a_c and pa.primary == a and pa.size == (64, 48)
    assert c_c and c  # (kept for readability)


def test_pairing_with_a_custom_suffix(tmp_path: Path) -> None:
    raw, sharp = _tif(tmp_path / "x.tif"), _tif(tmp_path / "x_ws.tif")
    assert pair_stacks([raw, sharp]).pairs[0].badge != "raw + conv"  # default _conv: no pair
    (tmp_path / "derot.toml").write_text('[pairing]\nsuffix = "_ws"\n')
    suffix = conv_suffix(tmp_path)
    assert suffix == "_ws" and conv_suffix(tmp_path, "_sharp") == "_sharp"
    res = pair_stacks([raw, sharp], suffix)
    assert len(res.pairs) == 1 and res.pairs[0].raw == raw and res.pairs[0].conv == sharp


def test_old_sidecars_still_load(tmp_path: Path) -> None:
    m = Measurement(
        Planet.JUPITER,
        Time("2026-11-08T20:00:00", scale="utc"),
        "x",
        10,
        10,
        5,
        0.0,
        False,
        0.065,
        0.0,
    )
    d = m.to_json()
    d.pop("measured_on"), d.pop("pair")
    d["version"] = 1
    p = tmp_path / "old.derot.json"
    p.write_text(json.dumps(d))
    back = load_sidecar(p)
    assert back.measured_on is None and back.pair is None


# --- measuring on the sharpened twin ------------------------------------------------------------


def _night_pairs(folder: Path, minutes: tuple[int, ...] = (40, 44, 48)) -> list[Measurement]:
    """Raw stacks blurred, their _conv twins sharpened (unsharp mask): same planet, same crop."""
    from derot.core.ephem.geometry import planet_geometry
    from derot.core.measure.synth import SynthOptions, render

    truths = []
    for k, minute in enumerate(minutes):
        t = Time(f"2026-11-08T20:{minute}:00", scale="utc")
        g = planet_geometry(Planet.JUPITER, t)
        truth = Measurement(
            Planet.JUPITER,
            t,
            "x",
            240.3 + k,
            236.6 - k,
            120.0,
            4.0,
            True,
            g.apparent_flattening,
            g.pole_pa_deg,
        )
        raw = render(
            truth,
            SynthOptions(width=480, height=480, bands=6, blur_sigma_px=3.0, noise=0.004, seed=k),
        )
        soft = raw.astype(np.float32)
        conv = np.clip(soft + 1.5 * (soft - cv2.GaussianBlur(soft, (0, 0), 2.0)), 0, 65535)
        stem = f"2026-11-08-20{minute}_0-Jupiter"
        tifffile.imwrite(folder / f"{stem}.tif", raw, photometric="rgb")
        tifffile.imwrite(folder / f"{stem}_conv.tif", conv.astype(np.uint16), photometric="rgb")
        truths.append(truth)
    (folder / "derot.toml").write_text("mirrored = true\n")
    return truths


@needs_kernels
def test_measure_on_conv_applies_to_raw_pixel_for_pixel(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app
    from derot.core.measure.batch import measure_session
    from derot.core.measure.pairing import pair_jobs

    truths = _night_pairs(tmp_path)
    r = CliRunner().invoke(app, ["measure", str(tmp_path)])
    assert r.exit_code == 0, r.output
    raws = sorted(f for f in tmp_path.glob("*-Jupiter.tif"))
    assert len(raws) == 3
    for raw, truth in zip(raws, truths, strict=True):
        conv = raw.with_name(raw.stem + "_conv.tif")
        mr, mc = load_sidecar(sidecar_path(raw)), load_sidecar(sidecar_path(conv))
        assert mr.measured_on == conv.name and mr.pair == conv.name and mr.image == raw.name
        assert mc.measured_on is None and mc.pair == raw.name
        # same frame on both files, and it sits on the true planet within 0.5 px
        assert (mr.center_x, mr.center_y, mr.eq_radius_px) == (
            mc.center_x,
            mc.center_y,
            mc.eq_radius_px,
        )
        assert abs(mc.center_x - truth.center_x) < 0.5
        assert abs(mc.center_y - truth.center_y) < 0.5
        assert mr.time.isot == mc.time.isot and not mc.fit.get("time_mismatch_s")
    # the blurred raw stacks measured on their own: the same planet, within 0.5 px too
    pairs = list(pair_stacks(raws).pairs)
    jobs, _ = pair_jobs(pairs, Planet.JUPITER, lambda p: None)
    alone = measure_session(jobs)
    for raw, truth in zip(raws, truths, strict=True):
        ma = alone.measurements[raw]
        assert abs(ma.center_x - truth.center_x) < 0.5 and abs(ma.center_y - truth.center_y) < 0.5


def test_time_mismatch_between_twins_is_flagged(tmp_path: Path) -> None:
    import dataclasses
    from unittest import mock

    from astropy.time import TimeDelta

    from derot.core.io.timestamps import capture_time
    from derot.core.measure.batch import SessionResult
    from derot.core.measure.pairing import transfer_to_raw

    raw = _tif(tmp_path / "2026-11-08-2040_0-Jupiter.tif")
    conv = _tif(tmp_path / "2026-11-08-2040_0-Jupiter_conv.tif")
    pr = pair_stacks([raw, conv]).pairs[0]

    def meas() -> Measurement:
        return Measurement(
            Planet.JUPITER,
            Time("2026-11-08T20:40:00", scale="utc"),
            "filename",
            30,
            20,
            10,
            0.0,
            False,
            0.065,
            0.0,
        )

    res = SessionResult(measurements={conv: meas()})
    assert transfer_to_raw(res, [pr]) == [] and not res.measurements[raw].needs_review

    def later_twin(p: Path):  # e.g. the twin's time came from another source
        ts = capture_time(p)
        return (
            dataclasses.replace(ts, time=ts.time + TimeDelta(30, format="sec")) if p == conv else ts
        )

    res2 = SessionResult(measurements={conv: meas()})
    with mock.patch("derot.core.measure.pairing.capture_time", later_twin):
        notes = transfer_to_raw(res2, [pr])
    assert notes and res2.measurements[conv].needs_review and res2.measurements[raw].needs_review
    assert res2.measurements[conv].fit["time_mismatch_s"] == pytest.approx(30.0)


# --- derotating both ----------------------------------------------------------------------------


def _measured_pairs(folder: Path, raw: bool = True, conv: bool = True) -> None:
    """Synthetic measured night: raw stacks and/or sharpened twins with sidecars."""
    from derot.core.ephem.rotation import JUPITER_II
    from tests.test_derotate import synth_frames

    for k, fr in enumerate(synth_frames(Planet.JUPITER, JUPITER_II, n=4, step_s=180.0)):
        stem = f"2026-11-08-20{30 + 3 * k}_0-Jupiter"
        data = fr.data.astype(np.float32)
        sharp = np.clip(data + 1.2 * (data - cv2.GaussianBlur(data, (0, 0), 2.0)), 0, 65535)
        if raw:
            tifffile.imwrite(folder / f"{stem}.tif", fr.data, photometric="rgb")
        if conv:
            p = folder / f"{stem}_conv.tif"
            tifffile.imwrite(p, sharp.astype(fr.data.dtype), photometric="rgb")
            save_sidecar(fr.meas, p)
        else:
            save_sidecar(fr.meas, folder / f"{stem}.tif")


@needs_kernels
def test_both_outputs_share_the_geometry(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app

    _measured_pairs(tmp_path)
    r = CliRunner().invoke(app, ["derotate", str(tmp_path), "--outputs", "raw,preview"])
    assert r.exit_code == 0, r.output
    out = tmp_path / "derotated"
    mains = sorted(out.glob("*_derot.tif"))
    previews = sorted(out.glob("*_derot_preview.tif"))
    assert len(mains) == 1 and len(previews) == 1
    assert previews[0].with_suffix(".png").exists()
    a, b = tifffile.imread(mains[0]), tifffile.imread(previews[0])
    assert a.shape == b.shape and a.dtype == b.dtype == np.uint16
    ma, mb = load_sidecar(sidecar_path(mains[0])), load_sidecar(sidecar_path(previews[0]))
    for f in ("center_x", "center_y", "eq_radius_px", "rotation_deg", "mirrored", "pole_pa_deg"):
        assert getattr(ma, f) == getattr(mb, f), f
    la = json.loads(mains[0].with_name(mains[0].name + ".derot-log.json").read_text())
    lb = json.loads(previews[0].with_name(previews[0].name + ".derot-log.json").read_text())
    assert la["reference_frame"] == lb["reference_frame"]
    assert la["limb_darkening_k"] == lb["limb_darkening_k"]  # fitted once, on the raw stacks
    assert [f["gain"] for f in la["frames"]] == [f["gain"] for f in lb["frames"]]
    assert [f["mean_weight"] for f in la["frames"]] == [f["mean_weight"] for f in lb["frames"]]

    # the preview is sharper only because its inputs are: no sharpening inside derotation
    def detail(x: np.ndarray) -> float:
        g = x.astype(np.float32).mean(axis=2)
        return float(np.std(g - cv2.GaussianBlur(g, (0, 0), 2.0)))

    assert detail(b) > 1.3 * detail(a)


@needs_kernels
@pytest.mark.parametrize("which", ["raw", "preview"])
def test_outputs_option_picks_one(tmp_path: Path, which: str) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app

    _measured_pairs(tmp_path)
    r = CliRunner().invoke(app, ["derotate", str(tmp_path), "--outputs", which])
    assert r.exit_code == 0, r.output
    out = tmp_path / "derotated"
    assert bool(list(out.glob("*_derot.tif"))) == (which == "raw")
    assert bool(list(out.glob("*_derot_preview.tif"))) == (which == "preview")


@needs_kernels
def test_missing_raw_gives_preview_only_and_warns(tmp_path: Path) -> None:
    from derot.core.derotate.engine import DerotateOptions
    from derot.core.derotate.session import find_measured, parse_reference, run_derotation

    _measured_pairs(tmp_path, raw=False)
    images, _ = find_measured([tmp_path])
    assert [mi.badge for mi in images] == ["conv only"] * 4
    r = run_derotation(
        images, parse_reference("mid", images), DerotateOptions(), tmp_path / "derotated"
    )
    assert r.main is None and r.preview is not None and r.preview.exists()
    assert any("main output missing" in w for w in r.warnings)


@needs_kernels
def test_missing_conv_gives_raw_only(tmp_path: Path) -> None:
    from derot.core.derotate.engine import DerotateOptions
    from derot.core.derotate.session import find_measured, parse_reference, run_derotation

    _measured_pairs(tmp_path, conv=False)
    images, _ = find_measured([tmp_path])
    assert [mi.badge for mi in images] == ["raw only"] * 4
    r = run_derotation(
        images, parse_reference("mid", images), DerotateOptions(), tmp_path / "derotated"
    )
    assert r.main is not None and r.main.exists() and r.preview is None
    assert not list((tmp_path / "derotated").glob("*preview*"))


@needs_kernels
def test_night_pipeline_derotates_pairs_and_reports_orphans(tmp_path: Path) -> None:
    from derot.core.batch.night import discover, process_night
    from derot.core.batch.presets import BUILTIN

    night = tmp_path / "night" / "jupiter"
    night.mkdir(parents=True)
    _night_pairs(night, minutes=(40, 42, 44, 46, 48))
    _tif(night / "2026-11-08-2050_0-Jupiter_conv.tif", 480, 480)  # orphan twin
    preset = BUILTIN["single-mid"]
    groups, notes = discover([tmp_path / "night"], preset)
    assert len(groups) == 1 and len(groups[0].files) == 6
    assert sum(p.paired for p in groups[0].stack_pairs()) == 5
    assert any("without its raw twin" in n for n in notes)
    report = process_night([tmp_path / "night"], preset)
    entry = report.groups[0]
    assert entry["stacks"]["raw + conv"] == 5 and entry["unpaired"]
    names = [Path(o).name for o in entry["outputs"]]
    assert any(n.endswith("_derot.tif") for n in names)
    assert any(n.endswith("_derot_preview.tif") for n in names)
    assert sidecar_path(night / "2026-11-08-2040_0-Jupiter.tif").exists()


# --- raw twins in a sibling folder (saturnRaw/ next to saturnConv/) -------------------------------


def test_raw_twins_found_in_a_sibling_folder(tmp_path: Path) -> None:
    conv_dir, raw_dir, other = tmp_path / "saturnConv", tmp_path / "saturnRaw", tmp_path / "x"
    for d in (conv_dir, raw_dir, other):
        d.mkdir()
    for k in range(3):
        _tif(conv_dir / f"s{k}_conv.tif")
        _tif(raw_dir / f"s{k}.tif")
    _tif(other / "unrelated.tif")
    res = pair_stacks(sorted(conv_dir.iterdir()))
    assert [p.badge for p in res.pairs] == ["raw + conv"] * 3
    assert all(p.raw is not None and p.raw.parent == raw_dir for p in res.pairs)
    assert res.twin_dirs == [raw_dir] and not res.notes
    assert all(
        p.badge == "conv only" for p in pair_stacks(sorted(conv_dir.iterdir()), raw_dirs=[]).pairs
    )


def test_raw_dir_setting_wins_over_siblings(tmp_path: Path) -> None:
    conv_dir, a, b = tmp_path / "conv", tmp_path / "rawA", tmp_path / "rawB"
    for d in (conv_dir, a, b):
        d.mkdir()
    _tif(conv_dir / "s_conv.tif")
    _tif(a / "s.tif")
    _tif(b / "s.tif")
    (conv_dir / "derot.toml").write_text('[pairing]\nraw_dir = "../rawB"\n')
    res = pair_stacks([conv_dir / "s_conv.tif"])
    assert res.pairs[0].raw == b / "s.tif"


def test_night_discovery_does_not_double_count_borrowed_twins(tmp_path: Path) -> None:
    from derot.core.batch.night import discover
    from derot.core.batch.presets import BUILTIN

    night = tmp_path / "night"
    conv_dir, raw_dir = night / "saturnConv", night / "saturnRaw"
    conv_dir.mkdir(parents=True)
    raw_dir.mkdir()
    for k in range(5):
        stem = f"2026-11-08-20{30 + 2 * k}_0-Saturn_pipp"
        _tif(conv_dir / f"{stem}_conv.tif")
        _tif(raw_dir / f"{stem}.tif")
    groups, notes = discover([night], BUILTIN["single-mid"])
    assert len(groups) == 1 and groups[0].folder == conv_dir
    assert sum(p.paired for p in groups[0].stack_pairs()) == 5
    assert any("raw twins of another folder" in n for n in notes)


@needs_kernels
def test_derotate_writes_both_versions_into_the_named_folder(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app

    conv_dir, raw_dir = tmp_path / "saturnConv", tmp_path / "saturnRaw"
    conv_dir.mkdir()
    raw_dir.mkdir()
    _measured_pairs(conv_dir)  # raw + conv side by side, measured on conv
    for f in sorted(conv_dir.glob("*-Jupiter.tif")):  # move the raw stacks next door
        f.rename(raw_dir / f.name)
    r = CliRunner().invoke(app, ["derotate", str(conv_dir)])
    assert r.exit_code == 0, r.output
    out = conv_dir / "derotated"
    assert (
        len(list(out.glob("*_derot.tif"))) == 1 and len(list(out.glob("*_derot_preview.tif"))) == 1
    )
    assert not (raw_dir / "derotated").exists()
