"""Phase 6b: frame quality grading and frame selection."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
from scipy.stats import spearmanr

from derot.core.stack.ingest import IngestOptions, ingest
from derot.core.stack.quality import GradeOptions, choose_keep, frame_quality, grade
from tests.test_ingest import planet_frames, write_avi

RULES = {"keep_pct": 25, "poor_median_pct": 55, "poor_keep_pct": 15, "good_median_pct": 80,
         "good_keep_pct": 35, "min_frames": 10, "max_frames": 3000, "noise_robust": 6}  # fmt: skip


def test_score_falls_with_blur_and_ignores_noise() -> None:
    frames, _ = planet_frames(1, size=200, r=40)
    base = frames[0]
    sigmas = [0.0, 0.8, 1.5, 2.5, 4.0]
    scores = [frame_quality(cv2.GaussianBlur(base, (0, 0), s) if s else base)[0] for s in sigmas]
    assert spearmanr(sigmas, scores)[0] == pytest.approx(-1.0)
    rng = np.random.default_rng(1)
    noisy = np.clip(base + rng.normal(0, 6, base.shape), 0, 255).astype(np.uint8)
    assert frame_quality(noisy)[0] < 1.5 * frame_quality(base)[0]  # noise is not detail
    assert frame_quality(np.full_like(base, 8))[0] == 0.0


def test_dim_frames_rank_lower_within_a_capture(tmp_path: Path) -> None:
    """Thin cloud: the same detail at half the light is a worse frame (regression: per-frame
    brightness normalisation ranked faint frames' noise as detail)."""
    frames, _ = planet_frames(40, size=160)
    rng = np.random.default_rng(2)
    for i in range(0, 40, 4):
        f = frames[i].astype(np.float32) * 0.55 + rng.normal(0, 2, frames[i].shape)
        frames[i] = np.clip(f, 0, 255).astype(np.uint8)
    p = write_avi(tmp_path / "2026-11-27-2008_6-Saturn.AVI", frames)
    ing = ingest(p, IngestOptions(cloud_drop=0.0, cloud_global=0.0))  # keep them in for grading
    g = grade(ing, rules=RULES)
    s = g.score_of()
    dim = [s[i] for i in range(0, 40, 4)]
    clear = [s[i] for i in range(40) if i % 4]
    assert max(dim) < np.median(clear)


def test_choose_keep_rules_and_explicit() -> None:
    flat = list(np.linspace(0.85, 1.0, 1000))
    steep = list(np.linspace(0.1, 1.0, 1000) ** 3)
    mid = list(np.linspace(0.5, 1.0, 1000))
    assert choose_keep(flat, RULES)[1] == 35 and "flat" in choose_keep(flat, RULES)[2]
    assert choose_keep(steep, RULES)[1] == 15 and "falls fast" in choose_keep(steep, RULES)[2]
    assert choose_keep(mid, RULES)[:2] == (250, 25.0)
    assert choose_keep(mid, RULES, GradeOptions(keep_pct=10))[0] == 100
    assert choose_keep(mid, RULES, GradeOptions(keep_frames=42))[0] == 42
    assert choose_keep(mid[:20], RULES)[0] == 10 and "minimum" in choose_keep(mid[:20], RULES)[2]
    assert choose_keep([], RULES)[0] == 0


def test_grade_end_to_end_and_cli(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app
    from derot.core.stack.quality import GradeResult

    frames, _ = planet_frames(60, size=160)
    for i in range(0, 60, 3):  # every third frame soft
        frames[i] = cv2.GaussianBlur(frames[i], (0, 0), 2.0)
    p = write_avi(tmp_path / "2026-11-27-2008_6-Saturn.AVI", frames)
    g = grade(ingest(p), GradeOptions(keep_pct=50), rules=RULES)
    soft = {i for i in range(0, 60, 3)}
    assert not soft & set(g.keep)  # the soft frames are the ones left out
    assert g.mid_utc is not None and g.curve[0] == 100 and len(g.keep) == 30
    back = GradeResult.load(g.save(tmp_path / "g.json"))
    assert back.keep == g.keep
    res = CliRunner().invoke(app, ["grade", str(p), "--keep", "40%", "--out", str(tmp_path / "o")])
    assert res.exit_code == 0, res.output
    assert "keep 24 (40 %)" in res.output and (tmp_path / "o" / f"{p.name}.grade.json").exists()
    assert CliRunner().invoke(app, ["grade", str(p), "--keep", "lots"]).exit_code != 0
