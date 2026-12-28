"""Phase 6d: captures -> stacks pipeline, `derot stack`, night presets, measuring our stacks raw."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import tifffile

from derot.core.io.pairs import measure_setting, pair_stacks
from tests.test_ingest import write_avi
from tests.test_night import HAVE_KERNELS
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
    raw = tifffile.imread(next((tmp_path / "n" / "stacks").glob("AS_P*/*_ap[0-9]*[0-9].tif")))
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


AS3_PAIR = (
    Path(__file__).parent.parent
    / "testdata/saturn/2026-11-27/references/as3/AS_P25/2026-11-27-1958_2-Saturn_lapl6_ap32.tif"
)


def test_conv_sharpen_is_as3s_kernel() -> None:
    """_conv = every channel convolved with AS!3's fixed 5x5 kernel (edges replicated): levels
    x0.8, a point becomes the kernel, ``blend`` mixes the raw back in."""
    from derot.core.stack.stack import CONV_KERNEL, conv_sharpen

    assert float(CONV_KERNEL.sum()) == pytest.approx(0.8)
    flat = np.full((32, 32, 3), 30000, np.uint16)
    assert (conv_sharpen(flat) == 24000).all()  # edges replicated: no border change
    pt = np.full((21, 21), 2000, np.uint16)
    pt[10, 10] = 3000
    out = conv_sharpen(pt).astype(np.float64)
    assert np.allclose(out[8:13, 8:13] - 1600, 1000 * CONV_KERNEL, atol=0.5)
    assert out[0, 0] == 1600
    half = conv_sharpen(pt, blend=0.5).astype(np.float64)
    assert half[10, 10] == pytest.approx(0.5 * out[10, 10] + 0.5 * 3000, abs=1)
    assert conv_sharpen(np.full((8, 8), 65000, np.uint16)).max() <= 65535


@pytest.mark.skipif(not AS3_PAIR.exists(), reason="AS!3 reference stacks not linked")
def test_conv_sharpen_reproduces_as3() -> None:
    """On AS!3's own raw stack our _conv equals AS!3's to its rounding (<= 12 of 65535)."""
    import tifffile

    from derot.core.stack.stack import conv_sharpen

    raw = tifffile.imread(AS3_PAIR)
    want = tifffile.imread(AS3_PAIR.with_name(AS3_PAIR.stem + "_conv.tif")).astype(np.int32)
    diff = np.abs(conv_sharpen(raw).astype(np.int32) - want)
    assert diff.max() <= 12 and np.mean(diff == 0) > 0.6


class _Job:
    """The service's job object, as far as night_api.run_job uses it."""

    def __init__(self, **params: object) -> None:
        import threading

        self.params, self.cancel, self.events = params, threading.Event(), []  # type: ignore[var-annotated]

    def emit(self, kind: str, **ev: object) -> None:
        self.events.append(ev)

    def check(self) -> None:
        pass


@pytest.mark.skipif(not HAVE_KERNELS, reason="JPL kernels not downloaded")
def test_night_job_stacks_a_captures_only_folder(tmp_path: Path) -> None:
    """The app's Process night on a folder with nothing but videos (it used to refuse: "no stack
    groups found"), with one of the two captures ticked."""
    from derot.service.api import ApiError
    from derot.service.night_api import build_plan, run_job

    caps = _night(tmp_path / "n")
    folder = str(tmp_path / "n")
    _, info = build_plan([folder], "stack-and-derotate")
    assert info["groups"] == [] and [c["path"] for c in info["captures"]] == [str(c) for c in caps]
    assert not any(c["stacked"] for c in info["captures"])
    with pytest.raises(ApiError, match="ticked"):
        run_job(_Job(folders=[folder], preset="stack-and-derotate", captures=[]))

    job = _Job(
        folders=[folder], preset="stack-and-derotate", captures=[str(caps[1])], postprocess="auto"
    )
    res = run_job(job)
    raws = [f for f in (tmp_path / "n" / "stacks").glob("AS_*/*.tif.stack.json")]
    assert len(raws) == 1 and "2012" in raws[0].name  # only the ticked capture was stacked
    assert res["groups_done"] == 1 and len(res["results"][0]["processed"]) == 1
    assert Path(res["results"][0]["processed"][0]).exists()  # one stack: processed itself
    fr = [float(e["fraction"]) for e in job.events if "fraction" in e]  # type: ignore[arg-type]
    assert fr == sorted(fr) and fr[-1] == pytest.approx(1.0)

    stamp = raws[0].stat().st_mtime
    run_job(job)  # again: the current stack is reused
    assert raws[0].stat().st_mtime == stamp
    _, info = build_plan([folder], "stack-and-derotate")
    assert [c["stacked"] for c in info["captures"]] == [False, True]


@pytest.mark.skipif(not HAVE_KERNELS, reason="JPL kernels not downloaded")
def test_night_derotates_two_captures_only_the_ticked_stacks(tmp_path: Path) -> None:
    from derot.core.batch import presets as P
    from derot.core.batch.night import process_night

    caps = _night(tmp_path / "n", 3)
    preset = P.BUILTIN["stack-and-derotate"]
    process_night([tmp_path / "n"], preset, captures=caps[:1])
    rep = process_night([tmp_path / "n"], preset, captures=caps[1:])
    assert not rep.errors, rep.errors
    assert sum(g["frames"] for g in rep.groups) == 2  # the first capture's stack is left out
