"""Service caches (performance step 5): image size from the header, folder pairing and
preview PNGs, each invalidated when a file they were made from changes."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np
import pytest
import tifffile

from derot.core.io.images import image_info, read_image
from derot.core.measure.model import sidecar_write_path
from derot.core.measure.review import display_levels, to_display
from derot.service import api
from derot.service.cache import LRU, caches

RAW = "2026-11-08-2045_0-Saturn.tif"
CONV = "2026-11-08-2045_0-Saturn_conv.tif"


@pytest.fixture(autouse=True)
def _fresh_caches() -> Iterator[None]:
    for c in caches():
        c.clear()
    yield
    for c in caches():
        c.clear()


def _disc(w: int = 160, h: int = 120, level: int = 30000, cx: int = 80) -> np.ndarray:
    yy, xx = np.mgrid[:h, :w]
    disc = ((xx - cx) ** 2 + (yy - h / 2) ** 2 < 30**2).astype(np.uint16) * level
    return np.stack([disc, disc // 2, disc // 3], axis=-1).astype(np.uint16)


def _touch_later(p: Path) -> None:
    """Make sure a rewrite shows in the mtime even on a coarse clock."""
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))


# --- image size from the header -------------------------------------------------------------


@pytest.mark.parametrize(
    "kind", ["tif-rgb16", "tif-mono8", "tif-float32", "png-rgb16", "png-mono8", "png-rgba8", "fits"]
)
def test_image_info_matches_read_image(tmp_path: Path, kind: str) -> None:
    rgb = _disc(97, 53)
    if kind == "tif-rgb16":
        p = tmp_path / "a.tif"
        tifffile.imwrite(p, rgb, photometric="rgb")
    elif kind == "tif-mono8":
        p = tmp_path / "a.tif"
        tifffile.imwrite(p, (rgb[..., 0] >> 8).astype(np.uint8))
    elif kind == "tif-float32":
        p = tmp_path / "a.tiff"
        tifffile.imwrite(p, rgb.astype(np.float32) / 65535, photometric="rgb")
    elif kind == "png-rgb16":
        p = tmp_path / "a.png"
        cv2.imwrite(str(p), rgb)
    elif kind == "png-mono8":
        p = tmp_path / "a.png"
        cv2.imwrite(str(p), (rgb[..., 0] >> 8).astype(np.uint8))
    elif kind == "png-rgba8":
        p = tmp_path / "a.png"
        alpha = np.full((53, 97), 255, np.uint8)
        cv2.imwrite(str(p), np.dstack([(rgb >> 8).astype(np.uint8), alpha]))
    else:
        from astropy.io import fits

        p = tmp_path / "a.fits"
        fits.PrimaryHDU(rgb[..., 0].astype(np.int16)).writeto(p)
    data = read_image(p).data
    assert image_info(p) == (data.shape[1], data.shape[0], str(data.dtype))


def test_frame_reads_only_the_header(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path / "2026-11-08-2050_0-Saturn.tif"
    tifffile.imwrite(p, _disc(), photometric="rgb")

    def no_pixels(*_: object, **__: object) -> None:
        raise AssertionError("frame() decoded the image")

    monkeypatch.setattr(api, "read_image", no_pixels)
    d = api.frame(str(p))
    assert (d["width"], d["height"], d["dtype"]) == (160, 120, "uint16")
    assert d["measurement"] is None


# --- folder pairing -------------------------------------------------------------------------


def test_folder_pairs_cached_until_the_folder_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []
    real = api._pairs_uncached
    monkeypatch.setattr(api, "_pairs_uncached", lambda d: calls.append(d) or real(d))
    tifffile.imwrite(tmp_path / RAW, _disc(), photometric="rgb")
    tifffile.imwrite(tmp_path / CONV, _disc(), photometric="rgb")

    first = api.folder_pairs(tmp_path)
    assert [(p.raw.name if p.raw else None, p.conv.name if p.conv else None) for p in first] == [
        (RAW, CONV)
    ]
    assert api.folder_pairs(tmp_path) == first and len(calls) == 1  # cached
    first[0].measure_on = "changed by a caller"
    assert api.folder_pairs(tmp_path)[0].measure_on != "changed by a caller"  # copies

    # a new file -> paired again
    tifffile.imwrite(tmp_path / "2026-11-08-2050_0-Saturn.tif", _disc(), photometric="rgb")
    assert len(api.folder_pairs(tmp_path)) == 2 and len(calls) == 2

    # a twin rewritten in place at another size (folder mtime may not change) -> not paired
    tifffile.imwrite(tmp_path / CONV, _disc(200, 120), photometric="rgb")
    _touch_later(tmp_path / CONV)
    pairs = api.folder_pairs(tmp_path)
    assert len(calls) == 3 and not any(p.paired for p in pairs)

    # derot.toml changes the suffix -> paired again with the new one
    tifffile.imwrite(tmp_path / CONV, _disc(), photometric="rgb")
    (tmp_path / "derot.toml").write_text('[pairing]\nsuffix = "_ws"\n')
    pairs = api.folder_pairs(tmp_path)
    assert len(calls) == 4 and not any(p.paired for p in pairs)

    # a file removed
    (tmp_path / "derot.toml").unlink()
    (tmp_path / CONV).unlink()
    assert [p.raw.name for p in api.folder_pairs(tmp_path) if p.raw] == [
        RAW,
        "2026-11-08-2050_0-Saturn.tif",
    ]


def test_folder_pairs_sees_raw_twins_in_a_sibling_folder(tmp_path: Path) -> None:
    conv_dir, raw_dir = tmp_path / "saturnConv", tmp_path / "saturnRaw"
    conv_dir.mkdir()
    tifffile.imwrite(conv_dir / CONV, _disc(), photometric="rgb")
    assert not api.folder_pairs(conv_dir)[0].paired
    raw_dir.mkdir()  # the sibling appears: the parent's folders changed
    tifffile.imwrite(raw_dir / RAW, _disc(), photometric="rgb")
    pr = api.folder_pairs(conv_dir)[0]
    assert pr.paired and pr.raw == raw_dir / RAW
    # the raw twin rewritten at another size inside the twin folder -> unpaired
    tifffile.imwrite(raw_dir / RAW, _disc(200, 120), photometric="rgb")
    _touch_later(raw_dir / RAW)
    assert not api.folder_pairs(conv_dir)[0].paired


# --- preview PNGs ---------------------------------------------------------------------------


def _decode(png: bytes) -> np.ndarray:
    return np.asarray(cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED))


def test_preview_cached_and_remade_when_the_image_changes(tmp_path: Path) -> None:
    p = tmp_path / "2026-11-08-2050_0-Saturn.tif"
    tifffile.imwrite(p, _disc(cx=60), photometric="rgb")
    a = api.preview_png(str(p))
    assert api.preview_png(str(p)) is a  # same bytes object: from the cache
    assert api.preview_png(str(p), max_size=80) is not a  # size is part of the key
    assert api.preview_png(str(p), edges=True) is not a  # so is the mode

    tifffile.imwrite(p, _disc(cx=100), photometric="rgb")  # the disc moved
    _touch_later(p)
    b = api.preview_png(str(p))
    assert b != a
    img = _decode(b)
    assert img[60, 100].max() > 0 and img[60, 60].max() == 0
    # the stale versions of that file are gone
    assert all(k[1] == api.file_sig(p) for k in api.PREVIEW_CACHE.keys() if k[0] == str(p))


def test_preview_moons_follows_the_sidecar(tmp_path: Path) -> None:
    p = tmp_path / "2026-11-08-2050_0-Saturn.tif"
    tifffile.imwrite(p, _disc(), photometric="rgb")
    api.preview_png(str(p), moons=True)
    misses = api.PREVIEW_CACHE.misses
    api.preview_png(str(p), moons=True)
    assert api.PREVIEW_CACHE.misses == misses  # hit
    sc = sidecar_write_path(p)
    sc.parent.mkdir()
    sc.write_text("{}")  # a (bad) sidecar appears: the key changes
    api.preview_png(str(p), moons=True)
    assert api.PREVIEW_CACHE.misses == misses + 1


def test_lru_limits() -> None:
    c: LRU[bytes] = LRU(3, max_bytes=10, sizeof=len)
    for k in "abc":
        c.put(k, b"xxx")
    assert c.get("a") == b"xxx"  # a is now the newest
    c.put("d", b"xxx")  # 12 bytes > 10: the oldest (b) goes
    assert c.get("b") is None and c.get("a") is not None and len(c) == 3
    c.put("big", b"x" * 11)  # larger than the budget: never stored
    assert c.get("big") is None


# --- display levels -------------------------------------------------------------------------


def test_display_levels_subsample_close_to_full() -> None:
    rng = np.random.default_rng(1)
    big = rng.normal(1000, 50, (2400, 2400)).astype(np.float32)
    big[1000:1400, 1000:1400] += 20000
    lo, hi = display_levels(big)
    flo, fhi = np.percentile(big, [1, 99.95])
    assert lo == pytest.approx(flo, rel=0.01) and hi == pytest.approx(fhi, rel=0.01)
    small = _disc().astype(np.float32)  # small images: every value
    assert display_levels(small) == tuple(float(v) for v in np.percentile(small, [1, 99.95]))


def test_to_display_unchanged_on_small_images() -> None:
    data = _disc()
    a = data.astype(np.float64)[..., ::-1]
    lo, hi = np.percentile(a, 1), np.percentile(a, 99.95)
    ref = (np.clip((a - lo) / max(hi - lo, 1e-9), 0, 1) ** 0.8 * 255).astype(np.uint8)
    out = to_display(data)
    assert np.abs(out.astype(int) - ref.astype(int)).max() <= 1


def test_preview_speed_from_cache(tmp_path: Path) -> None:
    p = tmp_path / "2026-11-08-2050_0-Saturn.tif"
    tifffile.imwrite(p, _disc(1200, 1200, cx=600), photometric="rgb")
    t0 = time.perf_counter()
    api.preview_png(str(p))
    first = time.perf_counter() - t0
    t0 = time.perf_counter()
    api.preview_png(str(p))
    again = time.perf_counter() - t0
    assert again < first / 5
