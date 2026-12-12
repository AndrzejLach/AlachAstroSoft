"""Phase 6c: alignment points, warp, weighted stack, drizzle, outputs."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import tifffile

from derot.core.stack.ingest import IngestOptions, ingest
from derot.core.stack.quality import GradeOptions, grade
from derot.core.stack.stack import (
    StackOptions,
    ap_grid,
    build_reference,
    luminance,
    phase_shift,
    stack_capture,
)
from tests.test_ingest import write_avi

RULES = {"keep_pct": 50, "min_frames": 5, "max_frames": 3000, "noise_robust": 6}


def textured_planet(size: int = 200, r: float = 60, seed: int = 0) -> np.ndarray:
    """A disc with belts and small spots (structure for the APs)."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    c = size / 2
    disc = np.clip(r + 0.5 - np.hypot(xx - c, yy - c), 0, 1)
    tex = 150 + 40 * np.sin(yy / 4.0) + 20 * np.sin(xx / 6.0 + yy / 9.0)
    for _ in range(25):
        sx, sy = rng.uniform(c - r * 0.7, c + r * 0.7, 2)
        tex -= 50 * np.exp(-((xx - sx) ** 2 + (yy - sy) ** 2) / 8.0)
    return (8 + disc * tex).astype(np.float32)


def seeing_frames(n: int = 30, seed: int = 1) -> tuple[list[np.ndarray], np.ndarray]:
    """Frames of one planet with a global jitter, a smooth local distortion (seeing), blur and
    noise; returns 8-bit RGB frames and the truth."""
    rng = np.random.default_rng(seed)
    truth = textured_planet()
    h, w = truth.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    frames = []
    for i in range(n):
        gx, gy = rng.normal(0, 2, 2)
        ax, ay = rng.normal(0, 1.5, 2)  # local distortion (seeing): ~40 px scale, px
        px, py = rng.uniform(0, 6.28, 2)
        mx = xx + gx + ax * np.sin(yy / 7.0 + px) * np.cos(xx / 9.0)
        my = yy + gy + ay * np.sin(xx / 6.0 + py) * np.cos(yy / 8.0)
        f = cv2.remap(truth, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_CUBIC)
        f = cv2.GaussianBlur(f, (0, 0), 0.8 + 0.6 * (i % 3))
        f = f + rng.normal(0, 2, f.shape)
        g = np.clip(f, 0, 255).astype(np.uint8)
        frames.append(np.stack([g, g, (g * 0.9).astype(np.uint8)], -1))
    return frames, truth


def _err(img: np.ndarray, truth: np.ndarray) -> float:
    lum = luminance(img)
    win = np.asarray(cv2.createHanningWindow(truth.shape[::-1], cv2.CV_32F), np.float32)
    a = lum / lum.max()
    b = truth / truth.max()
    h, w = b.shape
    hh, ww = a.shape
    y0, x0 = (hh - h) // 2, (ww - w) // 2
    if y0 < 0:
        pad = np.zeros_like(b)
        pad[-y0 : -y0 + hh, -x0 : -x0 + ww] = a
        a = pad
    else:
        a = a[y0 : y0 + h, x0 : x0 + w]
    dx, dy, _ = phase_shift(b.astype(np.float32), a.astype(np.float32), win)
    a = cv2.warpAffine(a, np.float32([[1, 0, -dx], [0, 1, -dy]]), (w, h), flags=cv2.INTER_CUBIC)
    m = b > 0.2
    return float(np.sqrt(((a - b)[m] ** 2).mean()))


def test_ap_grid_covers_the_planet_with_structure() -> None:
    ref = textured_planet()
    grid = ap_grid(ref, StackOptions())
    assert 24 <= grid.size <= 96 and grid.spacing == grid.size // 2 and grid.count >= 4
    for cx, cy in grid.centres:
        assert np.hypot(cx - 100, cy - 100) < 60 + grid.size / 2  # the box overlaps the disc
    assert ap_grid(ref, StackOptions(ap_size=32)).size == 32


def test_ap_grid_lays_three_sizes_like_as3() -> None:
    ref = luminance(textured_planet(size=320, r=110))
    assert ap_grid(ref, StackOptions()).size == 24  # ~12 % of the planet's extent, >= 24 px
    grid = ap_grid(ref, StackOptions(ap_size=32))
    base = grid.size
    assert sorted(set(grid.sizes)) == [base, 48, 96]
    assert grid.sizes.count(base) > grid.sizes.count(48) > grid.sizes.count(96) >= 1
    one = ap_grid(ref, StackOptions(ap_size=32, ap_scales=(1.0,)))
    assert one.sizes == [] and one.count == grid.sizes.count(base)


def test_reference_registers_shifted_frames() -> None:
    base = textured_planet()
    shifted = [
        cv2.warpAffine(base, np.float32([[1, 0, d], [0, 1, -d]]), (200, 200))
        for d in (0, 1.5, -2.3)
    ]
    ref_lum, _ = build_reference(shifted)
    win = np.asarray(cv2.createHanningWindow((200, 200), cv2.CV_32F), np.float32)
    dx, dy, _ = phase_shift(base, ref_lum, win)
    assert abs(dx) < 0.3 and abs(dy) < 0.3  # aligned to the first (best) frame


def test_stack_beats_frames_and_global_alignment(tmp_path: Path) -> None:
    frames, truth = seeing_frames(30)
    p = write_avi(tmp_path / "2026-11-27-2008_6-Saturn.AVI", frames)
    ing = ingest(p, IngestOptions(crop=192))
    g = grade(ing, GradeOptions(keep_pct=50), rules=RULES)
    log = stack_capture(ing, g, tmp_path / "out", StackOptions(), planet="saturn")
    one = stack_capture(
        ing, g, tmp_path / "one", StackOptions(ap_scales=(1.0,), conv=False), planet="saturn"
    )
    raw = tifffile.imread(log.raw)
    single = min(_err(frames[i], truth) for i in g.keep)
    glob = stack_capture(
        ing, g, tmp_path / "glob", StackOptions(min_bright=99.0, conv=False), planet="saturn"
    )
    e_ap, e_glob = _err(raw, truth), _err(tifffile.imread(glob.raw), truth)
    assert e_ap < single  # stacking beats the best single frame
    # multi-point alignment must not hurt; its gain shows on real data (docs/validation/phase-6.md:
    # 2003_3 +15 % vs AS!3 with APs, +1 % with global alignment only)
    assert e_ap < 1.03 * e_glob
    assert e_ap < 1.03 * _err(tifffile.imread(one.raw), truth)  # extra AP sizes never hurt
    assert len(log.ap_grid["sizes"]) == log.ap_grid["count"]
    assert log.ap_dropped_share < 0.3
    # outputs: AS!3-style names, raw + conv, same crop, 16 bit, the log
    name = Path(log.raw).name
    assert name.startswith("2026-11-27-20") and "-Saturn_lapl6_ap" in name and name.endswith(".tif")
    assert Path(log.raw).parent.name == "AS_P50"
    conv = tifffile.imread(log.conv)
    assert conv.shape == raw.shape and raw.dtype == np.uint16
    stored = json.loads(Path(log.raw + ".stack.json").read_text())
    assert stored["frames"] == sorted(g.keep) and stored["ap_grid"]["count"] == log.ap_grid["count"]
    lum = luminance(raw)
    assert 0.6 * 65535 < np.percentile(lum[lum > lum.max() * 0.2], 99.9) < 0.8 * 65535


def test_drizzle_and_mono(tmp_path: Path) -> None:
    frames, _ = seeing_frames(12)
    mono = [f[..., 1] for f in frames]
    p = write_avi(tmp_path / "2026-11-27-2008_6-Saturn.AVI", mono)
    ing = ingest(p, IngestOptions(crop=160))
    g = grade(ing, GradeOptions(keep_pct=60), rules=RULES)
    log = stack_capture(ing, g, tmp_path / "o", StackOptions(drizzle=1.5), planet="saturn")
    raw = tifffile.imread(log.raw)
    assert raw.shape == (240, 240) and "Drizzle15" in Path(log.raw).name and log.rgb_shift is None


def test_global_shift_on_soft_noisy_frames() -> None:
    """Soft, almost featureless, noisy frames (Saturn 2026-12-03: phase correlation threw 10 %+ of
    them 10-4000 px off): centroid and least squares stay within a few tenths of a px."""
    from derot.core.stack.stack import _hann, global_shift

    rng = np.random.default_rng(5)
    n = 200
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)

    def frame(dx: float, dy: float, noise: float) -> np.ndarray:
        r = np.hypot(xx - 100 - dx, (yy - 100 - dy) / 0.9)
        f = 6 + 120 / (1 + np.exp((r - 45) / 2.5))
        return (f + rng.normal(0, noise, f.shape)).astype(np.float32)

    ref = frame(0, 0, 0.5)
    win = _hann(ref.shape)
    for method in ("centroid", "ls"):
        errs = []
        for _ in range(30):
            d = rng.uniform(-3, 3, 2)
            got = global_shift(ref, frame(d[0], d[1], 6.0), win, method=method)
            errs.append(np.hypot(got[0] - d[0], got[1] - d[1]))
        assert max(errs) < 0.35, (method, max(errs))


def test_threads_give_identical_output(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Ingest, grading and stacking on threads (core/stack/parallel.py): the same bytes with one
    thread and with four, also with drizzle; a frame count lands in AS_F<n>."""
    frames, _ = seeing_frames(16)
    p = write_avi(tmp_path / "2026-11-27-2008_6-Saturn.AVI", frames)
    outs = {}
    for n in (1, 4):
        monkeypatch.setenv("DEROT_THREADS", str(n))
        ing = ingest(p, IngestOptions(crop=160))
        g = grade(ing, GradeOptions(keep_frames=9), rules=RULES)
        a = stack_capture(ing, g, tmp_path / f"t{n}", StackOptions(), planet="saturn")
        b = stack_capture(ing, g, tmp_path / f"d{n}", StackOptions(drizzle=1.5), planet="saturn")
        outs[n] = (ing.frames, g.scores, g.keep, a, b)
    (f1, s1, k1, a1, b1), (f4, s4, k4, a4, b4) = outs[1], outs[4]
    assert f1 == f4 and s1 == s4 and k1 == k4 and len(k1) == 9
    for x, y in ((a1, a4), (b1, b4)):
        assert Path(x.raw).read_bytes() == Path(y.raw).read_bytes()
        assert x.global_shifts == y.global_shifts and x.ap_dropped_share == y.ap_dropped_share
    assert Path(a1.conv).read_bytes() == Path(a4.conv).read_bytes()
    assert Path(a1.raw).parent.name == "AS_F9"


def test_ordered_map_keeps_order_and_stops_early() -> None:
    import time

    from derot.core.stack.parallel import ordered_map

    def slow(i: int) -> int:
        time.sleep(0.002 * (7 - i % 7))  # later items often finish first
        return i * i

    assert list(ordered_map(slow, range(40), threads=4)) == [i * i for i in range(40)]
    assert list(ordered_map(slow, range(5), threads=1)) == [0, 1, 4, 9, 16]
    seen = []

    def items():  # type: ignore[no-untyped-def]
        for i in range(1000):
            seen.append(i)
            yield i

    it = ordered_map(slow, items(), threads=2, prefetch=3)
    assert [next(it) for _ in range(3)] == [0, 1, 4]
    it.close()
    assert len(seen) < 10  # bounded read-ahead
