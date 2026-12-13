"""Apply to folder speed: the seeing fit only when an auto step needs it, images in parallel
processes with the same outputs as one at a time."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import tifffile

from derot.core.postprocess import recipe as R
from derot.core.postprocess.run import process_files


def _disc(seed: int, size: int = 96) -> np.ndarray:
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[:size, :size]
    d = np.hypot(xx - size / 2, yy - size / 2) < size * 0.3
    img = np.zeros((size, size, 3), np.float32)
    img[d] = (0.8, 0.7, 0.6)
    img += rng.normal(0, 0.01, img.shape).astype(np.float32)
    return (np.clip(img, 0, 1) * 65535).astype(np.uint16)


def _fixed_recipe() -> R.Recipe:
    r = R.Recipe.neutral()
    r.levels.enabled = r.levels.auto = True
    r.color.enabled = r.color.auto = True
    r.deconv.enabled, r.deconv.psf, r.deconv.iterations = True, "gaussian", 5
    return r


def test_seeing_is_fitted_only_when_an_auto_step_needs_it(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def fake(img: object, m: object) -> float:
        calls.append(1)
        return 1.5

    monkeypatch.setattr(R, "_seeing_sigma", fake)
    img = _disc(0).astype(np.float32) / 65535
    _, facts = R.resolve(_fixed_recipe(), img)
    assert calls == [] and "seeing_sigma_px" not in facts
    auto = _fixed_recipe()
    auto.deconv.auto = True
    resolved, facts = R.resolve(auto, img)
    assert calls == [1] and facts["seeing_sigma_px"] == 1.5
    assert resolved.deconv.sigma == pytest.approx(0.9)


def test_folder_in_parallel_matches_one_at_a_time(tmp_path: Path) -> None:
    src = tmp_path / "in"
    src.mkdir()
    for i in range(5):
        tifffile.imwrite(src / f"img{i}.tif", _disc(i), photometric="rgb")
    r = _fixed_recipe()
    one = process_files([src], r, tmp_path / "w1", workers=1)
    many = process_files([src], r, tmp_path / "w3", workers=3)
    assert [p.name for p in one] == [p.name for p in many] and len(one) == 5
    for a, b in zip(one, many, strict=True):
        assert np.array_equal(tifffile.imread(a), tifffile.imread(b))


def test_animation_centres_odd_sized_frames() -> None:
    from derot.core.postprocess.animate import same_size

    a = np.full((40, 40, 3), 9, np.uint8)
    wide = np.zeros((40, 100, 3), np.uint8)
    wide[:, 30:70] = 5  # the planet in the middle of a wide frame
    tall = np.full((20, 20, 3), 7, np.uint8)
    out = same_size([a, a, wide, tall])
    assert {f.shape for f in out} == {(40, 40, 3)}
    assert (out[2] == 5).all()  # cropped round the middle
    assert out[3][10:30, 10:30].min() == 7 and out[3][0, 0].max() == 0  # padded round it


def test_derotation_outputs_share_the_sessions_size() -> None:
    from types import SimpleNamespace

    from derot.core.derotate.engine import DerotateOptions
    from derot.core.derotate.session import one_size

    def mi(w: int, h: int) -> object:
        return SimpleNamespace(meas=SimpleNamespace(image_size=(w, h)))

    images = [mi(480, 480)] * 5 + [mi(2552, 480), mi(1936, 1096)]
    assert one_size(DerotateOptions(), images).size == (480, 480)  # type: ignore[arg-type]
    kept = one_size(DerotateOptions(view="captured"), images)  # type: ignore[arg-type]
    assert kept.size is None


def test_rolling_batches_stay_within_a_night() -> None:
    from types import SimpleNamespace

    from astropy.time import Time

    from derot.core.derotate.session import rolling_batches

    def mi(iso: str) -> object:
        return SimpleNamespace(selected=True, meas=SimpleNamespace(time=Time(iso)))

    night1 = [mi(f"2026-01-06T20:{m:02d}:00") for m in (0, 2, 4)]
    lone = [mi("2026-01-20T20:00:00")]
    night2 = [mi(f"2026-02-01T19:{m:02d}:00") for m in (0, 2)]
    batches = rolling_batches(night1 + lone + night2, 2)  # type: ignore[arg-type]
    assert [len(b) for b in batches] == [2, 2, 2]
    assert all(b[-1].meas.time.jd - b[0].meas.time.jd < 0.01 for b in batches)  # type: ignore[attr-defined]
