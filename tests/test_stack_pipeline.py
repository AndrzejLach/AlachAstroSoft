"""Phase 6d: captures -> stacks pipeline, `derot stack`, night presets, measuring our stacks raw."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import tifffile

from derot.core.io.pairs import measure_setting, pair_stacks
from tests.test_ingest import write_avi
from tests.test_stack import seeing_frames


def _night(folder: Path, n: int = 2) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    frames, _ = seeing_frames(24)
    caps = []
    for i in range(n):
        caps.append(write_avi(folder / f"2026-11-27-20{10 + 2 * i:02d}_0-Saturn.AVI", frames))
    (folder / "stacks").mkdir(exist_ok=True)
    (folder / "stacks" / "old.AVI").write_bytes(b"not a capture of this night")  # an output dir
    (folder / ".hidden.AVI").write_bytes(b"x")
    return caps


def test_find_captures_skips_outputs_and_hidden(tmp_path: Path) -> None:
    from derot.core.stack.pipeline import find_captures

    caps = _night(tmp_path / "n")
    assert find_captures([tmp_path / "n"]) == caps
    assert find_captures([tmp_path], recursive=True) == caps


def test_run_many_stacks_and_reuses_ingest(tmp_path: Path) -> None:
    from derot.core.stack.ingest import IngestResult
    from derot.core.stack.pipeline import StackJob, run_many
    from derot.core.stack.quality import GradeOptions

    caps = _night(tmp_path / "n")
    jobs = [StackJob(c, grade=GradeOptions(keep_pct=50)) for c in caps]
    res = run_many(jobs, workers=1)
    assert all(r.ok for r in res), [r.error for r in res]
    root = tmp_path / "n" / "stacks"
    stacks = sorted((root / "AS_P50").glob("*_ap*.tif"))
    assert len(stacks) == 4  # 2 raw + 2 _conv
    assert measure_setting(root / "AS_P50") == "raw"  # our stacks are measured raw
    pairs = pair_stacks(stacks).pairs
    assert all(p.paired and p.measure_path == p.raw and p.twin == p.conv for p in pairs)
    saved = root / "ingest" / f"{caps[0].name}.ingest.json"
    before = saved.stat().st_mtime
    run_many(jobs[:1], workers=1)  # second run reuses the saved ingest
    assert saved.stat().st_mtime == before and IngestResult.load(saved).version >= 2
    bad = run_many([StackJob(tmp_path / "n" / ".hidden.AVI")], workers=1)
    assert not bad[0].ok and bad[0].error  # a broken capture is reported, not raised


def test_run_many_parallel_processes_same_stacks(tmp_path: Path) -> None:
    """Captures in parallel processes (threads shared): the same files as one at a time."""
    import shutil

    from derot.core.stack.pipeline import StackJob, run_many
    from derot.core.stack.quality import GradeOptions

    caps = _night(tmp_path / "a")
    shutil.copytree(tmp_path / "a", tmp_path / "b")
    one = run_many([StackJob(c, grade=GradeOptions(keep_pct=37.5)) for c in caps], workers=1)
    caps_b = [tmp_path / "b" / c.name for c in caps]
    two = run_many([StackJob(c, grade=GradeOptions(keep_pct=37.5)) for c in caps_b], workers=2)
    assert all(r.ok for r in one + two), [r.error for r in one + two]
    for x, y in zip(one, two, strict=True):
        assert x.stack and y.stack and Path(x.stack["raw"]).parent.name == "AS_P37.5"
        assert Path(x.stack["raw"]).read_bytes() == Path(y.stack["raw"]).read_bytes()


def test_stack_cli_and_stack_only_night(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app

    _night(tmp_path / "n")
    r = CliRunner().invoke(app, ["stack", str(tmp_path / "n"), "--keep", "50%", "--workers", "1"])
    assert r.exit_code == 0, r.output
    assert r.output.count("_lapl6_ap") == 2
    bad = CliRunner().invoke(app, ["stack", str(tmp_path / "n"), "--keep", "150%"])
    assert bad.exit_code == 1 and "at most 100" in bad.output
    r = CliRunner().invoke(app, ["night", str(tmp_path / "n"), "--preset", "stack-only"])
    assert r.exit_code == 0, r.output
    assert "capture  2026-11-27-2010_0-Saturn.AVI" in r.output and "stack (2)" in r.output
    raw = tifffile.imread(next((tmp_path / "n" / "stacks").glob("AS_P*/*_ap??.tif")))
    assert raw.dtype == np.uint16


def test_measure_setting_default_and_raw(tmp_path: Path) -> None:
    a = tmp_path / "x.tif"
    b = tmp_path / "x_conv.tif"
    for f in (a, b):
        tifffile.imwrite(f, np.zeros((8, 8), np.uint16))
    assert pair_stacks([a, b]).pairs[0].measure_path == b  # default: the sharpened twin
    (tmp_path / "derot.toml").write_text('[pairing]\nmeasure = "raw"\n')
    pr = pair_stacks([a, b]).pairs[0]
    assert pr.measure_path == a and pr.twin == b


def test_conv_sharpen_follows_the_response_and_levels() -> None:
    """_conv = the raw stack's brightness filtered with CONV_RESPONSE (AS!3's measured gain per
    frequency and levels); colour ratios kept."""
    from derot.core.stack.stack import CONV_RESPONSE, conv_sharpen

    rng = np.random.default_rng(3)
    n = 256
    base = 0.4 + 0.005 * rng.standard_normal((n, n))  # no clipping after x14
    raw = np.clip(np.stack([base * 0.9, base, base * 0.7], -1) * 65535, 0, 65535).astype(np.uint16)
    out = conv_sharpen(raw).astype(np.float64)
    r = raw.astype(np.float64)
    assert out.mean() / r.mean() == pytest.approx(CONV_RESPONSE[0][1], abs=0.01)  # levels
    # gain at a band: ratio of spectra of the green channel (the detail is added to every channel)
    f = np.hypot(*np.meshgrid(np.fft.fftfreq(n), np.fft.fftfreq(n)))
    po, pr = (
        np.abs(np.fft.fft2(out[..., 1] - out[..., 1].mean())),
        np.abs(np.fft.fft2(r[..., 1] - r[..., 1].mean())),
    )
    for lo, hi in ((0.03, 0.045), (0.13, 0.16), (0.26, 0.31)):
        sel = (f >= lo) & (f < hi)
        want = np.interp((lo + hi) / 2, *zip(*CONV_RESPONSE, strict=True))
        assert np.median(po[sel] / pr[sel]) == pytest.approx(want, rel=0.15), (lo, hi)
    assert out[..., 0].mean() / out[..., 1].mean() == pytest.approx(0.9, abs=0.02)
