"""Animations of processed images (APNG, GIF, WebP) with OpenCV - no extra libraries.

Typical use: Save rolling writes derotated images (raw/ and conv/ folders, no processing),
the owner processes one of them (Process tab: Apply to folder, or ``derot process``) and then
animates the processed images. Animations are made only from processed images (``*_proc*``).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from derot.core.io.images import IMAGE_SUFFIXES
from derot.core.postprocess.run import PROC_SUFFIX

ANIMATION_FORMATS = ("apng", "gif", "webp", "mp4")
ANIMATION_DIR = "animation"
_PROC = re.compile(rf"^(?P<base>.+){PROC_SUFFIX}(?:_v(?P<v>\d+))?$")


def processed_frames(folder: Path) -> list[Path]:
    """The processed images of ``folder`` in name (= time) order. With several versions of one
    source (_proc, _proc_v2, ...) the newest is used; a TIFF wins over its PNG twin."""
    best: dict[str, tuple[int, int, Path]] = {}
    for f in folder.iterdir():
        if f.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        m = _PROC.match(f.stem)
        if m is None:
            continue
        rank = (int(m["v"] or 1), 1 if f.suffix.lower() in (".tif", ".tiff") else 0)
        cur = best.get(m["base"])
        if cur is None or rank > cur[:2]:
            best[m["base"]] = (*rank, f)
    return [best[k][2] for k in sorted(best)]


def sequence(n: int, reverse: bool) -> list[int]:
    """Frame order: 0..n-1, and with ``reverse`` back again without repeating the turning
    frames (0 1 2 3 2 1), so the loop runs smoothly forth and back."""
    fwd = list(range(n))
    return fwd + fwd[-2:0:-1] if reverse and n > 2 else fwd


def _to_bgr8(path: Path) -> NDArray[np.uint8]:
    import cv2
    import tifffile

    if path.suffix.lower() in (".tif", ".tiff"):
        a = np.asarray(tifffile.imread(path))
        if a.dtype == np.uint16:
            a = (a >> 8).astype(np.uint8)
        elif a.dtype != np.uint8:
            a = np.clip(a.astype(np.float32) * (255.0 if a.max() <= 1.0 else 1.0), 0, 255)
            a = a.astype(np.uint8)
        if a.ndim == 2:
            return np.asarray(cv2.cvtColor(a, cv2.COLOR_GRAY2BGR), dtype=np.uint8)
        return np.ascontiguousarray(a[..., 2::-1])
    im = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if im is None:
        raise OSError(f"could not read {path.name}")
    if im.dtype != np.uint8:
        im = (np.asarray(im, dtype=np.uint16) >> 8).astype(np.uint8)
    return np.asarray(im, dtype=np.uint8)


# --- GIF: own palette + encoder (OpenCV re-quantises to a coarse palette: ~17 levels of error
# on Saturn, vs ~2 with a palette fitted to the frames) -------------------------------------------


def gif_palette(frames: list[NDArray[np.uint8]], colours: int = 256) -> NDArray[np.uint8]:
    """One palette for all frames (no flicker), fitted with k-means to the planet's pixels;
    pure black is kept exactly for the sky. Returns ``colours`` x 3 BGR."""
    import cv2

    px = np.concatenate([f.reshape(-1, 3) for f in frames]).astype(np.float32)
    rng = np.random.default_rng(0)
    bright = px.max(axis=1) > 12
    pick = [
        px[bright][rng.choice(int(bright.sum()), min(int(bright.sum()), 200_000), replace=False)]
    ]
    dark = px[~bright]
    if len(dark):
        pick.append(dark[rng.choice(len(dark), min(len(dark), 20_000), replace=False)])
    samp = np.concatenate(pick)
    k = min(colours - 1, max(1, len(np.unique(samp.astype(np.uint8), axis=0))))
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5)
    _, _, cent = cv2.kmeans(samp, k, None, crit, 1, cv2.KMEANS_PP_CENTERS)
    pal = np.vstack([np.zeros((1, 3), np.float32), cent])
    pal = np.vstack([pal, np.zeros((colours - len(pal), 3), np.float32)])
    return np.asarray(np.clip(pal.round(), 0, 255), dtype=np.uint8)


def _palette_lut(pal: NDArray[np.uint8], used: int) -> NDArray[np.uint8]:
    """Nearest palette entry for every colour quantised to 6 bits per channel."""
    from scipy.spatial import cKDTree

    g = np.arange(64, dtype=np.float32) * 4 + 1.5
    grid = np.stack(np.meshgrid(g, g, g, indexing="ij"), axis=-1).reshape(-1, 3)
    _, idx = cKDTree(pal[:used].astype(np.float32)).query(grid)
    return np.asarray(idx, dtype=np.uint8).reshape(64, 64, 64)


def _lzw(data: bytes, min_bits: int = 8) -> bytes:
    """GIF LZW compression of palette indices."""
    clear, eoi = 1 << min_bits, (1 << min_bits) + 1
    out = bytearray()
    acc = nacc = 0
    width = min_bits + 1

    def put(code: int) -> None:
        nonlocal acc, nacc
        acc |= code << nacc
        nacc += width
        while nacc >= 8:
            out.append(acc & 0xFF)
            acc >>= 8
            nacc -= 8

    table: dict[int, int] = {}
    nxt = eoi + 1
    put(clear)
    it = iter(data)
    prefix = next(it, None)
    if prefix is None:
        put(eoi)
        return bytes(out)
    for c in it:
        key = (prefix << 8) | c
        code = table.get(key)
        if code is not None:
            prefix = code
            continue
        put(prefix)
        if nxt < 4096:
            table[key] = nxt
            if nxt == (1 << width) and width < 12:
                width += 1
            nxt += 1
        else:  # table full: start again
            put(clear)
            table.clear()
            nxt = eoi + 1
            width = min_bits + 1
        prefix = c
    put(prefix)
    put(eoi)
    if nacc:
        out.append(acc & 0xFF)
    return bytes(out)


def write_gif(path: Path, frames: list[NDArray[np.uint8]], delay_ms: int) -> Path:
    """Animated GIF (looping) with one fitted palette. Each frame stores only the box that
    changed since the previous one (the sky is identical), which keeps it small and quick."""
    import struct

    h, w = frames[0].shape[:2]
    pal = gif_palette(frames)
    used = len(pal)
    lut = _palette_lut(pal, used)
    idx = [lut[f[..., 0] >> 2, f[..., 1] >> 2, f[..., 2] >> 2] for f in frames]
    cs = max(2, round(delay_ms / 10))  # GIF delays are in 1/100 s (< 2 is played slowly)
    b = bytearray(b"GIF89a")
    b += struct.pack("<HHBBB", w, h, 0xF7, 0, 0)
    b += pal[:, ::-1].tobytes()  # RGB
    b += b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"  # loop forever
    prev: NDArray[np.uint8] | None = None
    for cur in idx:
        if prev is None:
            x0, y0, x1, y1 = 0, 0, w, h
        else:
            diff = np.argwhere(cur != prev)
            if len(diff):
                (y0, x0), (y1, x1) = diff.min(axis=0), diff.max(axis=0) + 1
            else:
                x0, y0, x1, y1 = 0, 0, 1, 1
        b += b"\x21\xf9\x04" + struct.pack("<BHBB", 0x04, cs, 0, 0)  # keep previous frame
        b += b"\x2c" + struct.pack("<HHHHB", x0, y0, x1 - x0, y1 - y0, 0)
        data = _lzw(np.ascontiguousarray(cur[y0:y1, x0:x1]).tobytes())
        b.append(8)
        for i in range(0, len(data), 255):
            chunk = data[i : i + 255]
            b.append(len(chunk))
            b += chunk
        b.append(0)
        prev = cur
    b.append(0x3B)
    path.write_bytes(bytes(b))
    return path


def animation_name(folder: Path) -> str:
    """rolling-N5/raw -> rolling-N5-raw; any other folder: its own name."""
    if folder.name.lower() in ("raw", "conv") and folder.parent.name:
        return f"{folder.parent.name}-{folder.name}"
    return folder.name


def make_animation(
    frames: list[Path],
    out_dir: Path,
    name: str,
    formats: tuple[str, ...] = ("gif",),
    fps: float = 8.0,
    reverse: bool = False,
    progress: Callable[[str], None] | None = None,
) -> list[Path]:
    """Write ``<out_dir>/<name>-<fps>fps[-reverse].<fmt>`` for each format. Frames must share
    one size (rolling outputs do)."""
    bad = [f for f in formats if f not in ANIMATION_FORMATS]
    if bad or not formats:
        raise ValueError(f"animation formats: {', '.join(ANIMATION_FORMATS)} (got {formats})")
    if fps <= 0 or fps > 100:
        raise ValueError("frame rate must be between 0 and 100 fps")
    if len(frames) < 2:
        raise ValueError("an animation needs at least 2 processed images")
    imgs = []
    for i, f in enumerate(frames):
        imgs.append(_to_bgr8(f))
        if progress:
            progress(f"read {i + 1}/{len(frames)} {f.name}")
    imgs = same_size(imgs)  # a few odd-sized images are centred on the common size
    order = sequence(len(imgs), reverse)
    rate = f"{fps:g}".replace(".", "_")
    stem = f"{name}-{rate}fps" + ("-reverse" if reverse else "")
    return write_animation(
        [imgs[i] for i in order], out_dir, stem, formats, fps, progress, stem_has_rate=True
    )


def same_size(frames: list[NDArray[np.uint8]]) -> list[NDArray[np.uint8]]:
    """Frames brought to the size most of them have: others centred on it, padded with black or
    cropped (derotated images have the planet in the middle, so it stays put). Older derotations
    took each batch's reference stack's size and left a few odd-sized images in a series."""
    from collections import Counter

    shapes = Counter(f.shape[:2] for f in frames)
    if len(shapes) == 1:
        return frames
    h, w = shapes.most_common(1)[0][0]
    out = []
    for f in frames:
        fh, fw = f.shape[:2]
        if (fh, fw) == (h, w):
            out.append(f)
            continue
        g = np.zeros((h, w, *f.shape[2:]), np.uint8)
        sy, sx = max(0, (fh - h) // 2), max(0, (fw - w) // 2)  # crop from the source
        ty, tx = max(0, (h - fh) // 2), max(0, (w - fw) // 2)  # place in the frame
        ch, cw = min(h, fh), min(w, fw)
        g[ty : ty + ch, tx : tx + cw] = f[sy : sy + ch, sx : sx + cw]
        out.append(g)
    return out


def write_animation(
    frames: list[NDArray[np.uint8]],
    out_dir: Path,
    stem: str,
    formats: tuple[str, ...] = ("gif",),
    fps: float = 8.0,
    progress: Callable[[str], None] | None = None,
    stem_has_rate: bool = False,
    webp_quality: int | None = None,
) -> list[Path]:
    """Write 8-bit BGR frames (one size) as ``<out_dir>/<stem>[-<fps>fps].<fmt>``, looping.
    ``webp_quality``: None = lossless WebP, else lossy 1-100 (90 is ~10x smaller with about 1
    level of error on a globe turn)."""
    import cv2

    bad = [f for f in formats if f not in ANIMATION_FORMATS]
    if bad or not formats:
        raise ValueError(f"animation formats: {', '.join(ANIMATION_FORMATS)} (got {formats})")
    if fps <= 0 or fps > 100:
        raise ValueError("frame rate must be between 0 and 100 fps")
    if len(frames) < 2:
        raise ValueError("an animation needs at least 2 frames")
    if webp_quality is not None and not 1 <= webp_quality <= 100:
        raise ValueError("WebP quality must be 1-100 (or lossless)")
    frames = same_size(frames)
    if not stem_has_rate:
        stem = f"{stem}-{f'{fps:g}'.replace('.', '_')}fps"
    anim = cv2.Animation()
    frames8: list[NDArray[np.uint8]] = [np.asarray(f, np.uint8) for f in frames]
    anim.frames = frames8
    anim.durations = [max(10, round(1000.0 / fps))] * len(frames)
    anim.loop_count = 0
    out_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for fmt in formats:
        path = out_dir / f"{stem}.{fmt}"
        if progress:
            progress(f"writing {path.name}")
        if fmt == "gif":
            write_gif(path, frames8, anim.durations[0])
        elif fmt == "mp4":
            _write_mp4(path, frames8, fps)
        else:
            # APNG is lossless; WebP lossless too (quality > 100) unless a quality is asked for:
            # OpenCV's default lossy WebP (75) smeared the planet - the quality the owner noticed
            q = 101 if webp_quality is None else int(webp_quality)
            params = [cv2.IMWRITE_WEBP_QUALITY, q] if fmt == "webp" else []
            if not cv2.imwriteanimation(str(path), anim, params):
                raise OSError(f"could not write {path.name}")
        out.append(path)
    return out


def _write_mp4(path: Path, frames: list[NDArray[np.uint8]], fps: float) -> None:
    """H.264 when this OpenCV build can (macOS AVFoundation), else MPEG-4 Part 2."""
    import cv2

    h, w = frames[0].shape[:2]
    if w % 2 or h % 2:  # H.264 wants even sizes
        frames = [f[: h - h % 2, : w - w % 2] for f in frames]
        h, w = h - h % 2, w - w % 2
    for code in ("avc1", "mp4v"):
        fourcc = cv2.VideoWriter_fourcc(*code)  # type: ignore[attr-defined]
        vw = cv2.VideoWriter(str(path), fourcc, float(fps), (w, h))
        if vw.isOpened():
            for f in frames:
                vw.write(np.ascontiguousarray(f))
            vw.release()
            if path.exists() and path.stat().st_size > 0:
                return
    raise OSError(f"could not write {path.name}: no MP4 encoder in this OpenCV")


def animate_folder(
    folder: Path,
    formats: tuple[str, ...] = ("gif",),
    fps: float = 8.0,
    reverse: bool = False,
    progress: Callable[[str], None] | None = None,
) -> tuple[list[Path], list[Path]]:
    """Animate the processed images of ``folder`` into ``folder/animation/``.
    Returns (frames used, animations written)."""
    frames = processed_frames(folder)
    if len(frames) < 2:
        raise ValueError(
            f"{folder.name}: {len(frames)} processed images - process the folder first "
            "(Process tab: Apply to folder, or derot process)"
        )
    anims = make_animation(
        frames, folder / ANIMATION_DIR, animation_name(folder), formats, fps, reverse, progress
    )
    return frames, anims
