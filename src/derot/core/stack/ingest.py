"""Phase 6a - capture ingest (what PIPP does): find and centre the planet in every frame, crop a
fixed square around it, reject unusable frames with a reason, and time every frame in UTC.

Pass 1 streams the capture once at half resolution (2x2 cells: also the luminance of raw Bayer
data, no debayering needed to locate the planet):

- background = median of the frame, noise = its MAD; the planet = the largest connected region
  above bg + max(6 noise, 15 % of the bright range) (moons and hot pixels are smaller regions);
- centre = brightness-weighted centroid of that region (full-resolution pixels, pixel centres at
  integer coordinates); flux = its summed brightness above the background;
- quick sharpness = mean |Laplacian| inside the region / its mean brightness (the app's sharpness
  family; 6b grades frames with the full metric).

Rejections, each with its reason, decided after the pass against a centred running median of the
accepted frames (so a slow brightness change over the capture is not a "cloud"):
  "planet missing" - no region of at least ``min_area_px``;
  "planet partly outside the frame" - the region touches the frame edge;
  "brightness drop (clouds?)" - flux below ``cloud_drop`` x the running median, or below
      ``cloud_global`` x the capture's clear-sky level (90th percentile: long clouds);
  "extreme blur" - sharpness below ``blur_floor`` x the running median.

Mid-time = sharpness-weighted mean time of the accepted frames (6b re-weights with the final
quality). The crop side (auto) is 1.5 x the planet's extent + 32 px, rounded up to 16 px.
"""

from __future__ import annotations

import json
import math
import time as _time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.io.frames import ColorLayout
from derot.core.io.video import VideoSource, frame_times, open_video

_DEBAYER = {
    ColorLayout.BAYER_RGGB: cv2.COLOR_BayerRGGB2RGB_EA,
    ColorLayout.BAYER_GRBG: cv2.COLOR_BayerGRBG2RGB_EA,
    ColorLayout.BAYER_GBRG: cv2.COLOR_BayerGBRG2RGB_EA,
    ColorLayout.BAYER_BGGR: cv2.COLOR_BayerBGGR2RGB_EA,
}
# bump when the ingest logic changes: saved results of an older version are made again
INGEST_VERSION = 2
REASONS = (
    "planet missing",
    "planet partly outside the frame",
    "brightness drop (clouds?)",
    "extreme blur",
)


@dataclass
class IngestOptions:
    crop: int | None = None  # square crop side in px; None = auto
    bayer: str | None = None  # override the Bayer pattern (else derot.toml / log / header)
    min_area_px: int = 40  # smallest planet region (full-resolution px)
    cloud_drop: float = 0.7  # flux below this x the running median: brightness drop
    cloud_global: float = 0.5  # flux below this x the capture's clear level (90th pct): too
    blur_floor: float = 0.35  # quick sharpness below this x the running median: extreme blur
    window: int = 51  # running-median window, frames
    max_frames: int | None = None  # only the first N frames (tests, quick looks)


@dataclass
class FrameRecord:
    index: int
    mjd: float | None  # UTC as MJD (None: capture without times)
    x: float  # planet centre, full-resolution px (0-based, pixel centres at integers)
    y: float
    flux: float
    sharpness: float
    area: int  # region size, full-resolution px
    bbox: tuple[int, int, int, int]  # x0, y0, x1, y1 (full-resolution, exclusive end)
    reason: str | None = None  # why the frame was rejected (None = used)


@dataclass
class IngestResult:
    path: str
    layout: str
    width: int
    height: int
    fps: float | None
    frames: list[FrameRecord]
    crop: int
    times_source: str
    times_note: str
    mid_utc: str | None
    seconds: float
    options: dict[str, Any] = field(default_factory=dict)
    version: int = INGEST_VERSION

    @property
    def used(self) -> list[FrameRecord]:
        return [f for f in self.frames if f.reason is None]

    @property
    def rejected_counts(self) -> dict[str, int]:
        out = {r: 0 for r in REASONS}
        for f in self.frames:
            if f.reason:
                out[f.reason] = out.get(f.reason, 0) + 1
        return {k: v for k, v in out.items() if v}

    @property
    def frames_per_s(self) -> float:
        return len(self.frames) / self.seconds if self.seconds > 0 else 0.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["summary"] = {
            "frames": len(self.frames),
            "used": len(self.used),
            "rejected": self.rejected_counts,
            "frames_per_s": round(self.frames_per_s, 1),
        }
        return d

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=1))
        return path

    @classmethod
    def load(cls, path: Path) -> IngestResult:
        d = json.loads(path.read_text())
        d.pop("summary", None)
        d.setdefault("version", 0)
        d["frames"] = [FrameRecord(**{**f, "bbox": tuple(f["bbox"])}) for f in d["frames"]]
        return cls(**d)


# --- per frame ------------------------------------------------------------------------------------


def half_luminance(data: NDArray[Any], layout: ColorLayout) -> NDArray[np.float32]:
    """Half-resolution brightness: the mean of every 2x2 cell (all channels). For raw Bayer data
    this is the cell's luminance, so the planet is found without debayering."""
    h, w = (data.shape[0] // 2) * 2, (data.shape[1] // 2) * 2
    a = data[:h, :w]
    if a.ndim == 3:  # channel mean, then 2x2 cell mean (OpenCV: fast on 8/16-bit data)
        a = cv2.transform(a, np.full((1, 3), 1.0 / 3.0, np.float32))
    a = a.astype(np.float32, copy=False)
    return np.asarray(cv2.resize(a, (w // 2, h // 2), interpolation=cv2.INTER_AREA), np.float32)


def detect(lum: NDArray[np.float32], min_area_half: int) -> dict[str, Any] | None:
    """Planet region in a half-resolution frame: centre (full-res px), flux, sharpness, bbox."""
    sample = lum[::3, ::3]  # statistics from a subsample: same answer, much faster
    bg = float(np.median(sample))
    noise = 1.4826 * float(np.median(np.abs(sample - bg))) + 1e-6
    top = (
        float(lum.max())
        if lum.size < 4096
        else float(np.partition(lum.ravel(), -lum.size // 1000)[-lum.size // 1000])
    )
    thr = bg + max(6.0 * noise, 0.15 * (top - bg))
    if top - bg < 3 * noise:
        return None
    mask = (cv2.blur(lum, (3, 3)) > thr).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return None
    k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    area = int(stats[k, cv2.CC_STAT_AREA])
    if area < min_area_half:
        return None
    x0, y0 = int(stats[k, cv2.CC_STAT_LEFT]), int(stats[k, cv2.CC_STAT_TOP])
    w, h = int(stats[k, cv2.CC_STAT_WIDTH]), int(stats[k, cv2.CC_STAT_HEIGHT])
    sl = (slice(y0, y0 + h), slice(x0, x0 + w))
    region = labels[sl] == k
    vals = np.where(region, lum[sl] - bg, 0.0)
    flux = float(vals.sum())
    if flux <= 0:
        return None
    ys, xs = np.mgrid[y0 : y0 + h, x0 : x0 + w]
    cy = float((vals * ys).sum() / flux)
    cx = float((vals * xs).sum() / flux)
    lap = np.abs(cv2.Laplacian(cv2.GaussianBlur(lum[sl], (0, 0), 0.8), cv2.CV_32F))
    mean_b = flux / area + 1e-6
    sharp = float(lap[region].mean()) / mean_b
    lh, lw = lum.shape
    touches = x0 <= 0 or y0 <= 0 or x0 + w >= lw or y0 + h >= lh
    # half-res cell (i, j) covers full-res pixels 2i, 2i+1: its centre is at 2i + 0.5
    return {
        "x": 2 * cx + 0.5,
        "y": 2 * cy + 0.5,
        "flux": flux * 4,
        "sharpness": sharp,
        "area": area * 4,
        "bbox": (2 * x0, 2 * y0, 2 * (x0 + w), 2 * (y0 + h)),
        "touches": touches,
    }


def _running_median(v: NDArray[np.float64], window: int) -> NDArray[np.float64]:
    """Centred running median ignoring NaN (frames already rejected)."""
    n = len(v)
    half = max(1, window // 2)
    out = np.full(n, np.nan)
    for i in range(n):
        seg = v[max(0, i - half) : i + half + 1]
        seg = seg[np.isfinite(seg)]
        if seg.size:
            out[i] = float(np.median(seg))
    return out


# --- a capture ------------------------------------------------------------------------------------


def ingest(
    path: str | Path,
    opts: IngestOptions | None = None,
    progress: Callable[[str], None] | None = None,
    cancel: Any = None,
) -> IngestResult:
    """Pass 1 over a capture (see the module docstring)."""
    o = opts or IngestOptions()
    t0 = _time.perf_counter()
    src = open_video(path, o.bayer)
    try:
        n = len(src) if o.max_frames is None else min(len(src), o.max_frames)
        ft = frame_times(src)
        mjd = ft.times.mjd[:n] if ft.times is not None else None
        layout = src.meta.layout
        recs: list[FrameRecord] = []
        min_half = max(1, o.min_area_px // 4)
        from derot.core.stack.parallel import ordered_map

        def frames() -> Iterator[NDArray[Any]]:  # read here (one reader), detect on threads
            for i in range(n):
                if cancel is not None and cancel.is_set():
                    return
                yield src.frame(i).data

        found = ordered_map(lambda a: detect(half_luminance(a, layout), min_half), frames())
        for i, d in enumerate(found):
            t = float(mjd[i]) if mjd is not None else None
            if d is None:
                recs.append(
                    FrameRecord(i, t, math.nan, math.nan, 0.0, 0.0, 0, (0, 0, 0, 0), REASONS[0])
                )
            else:
                recs.append(
                    FrameRecord(
                        i, t, d["x"], d["y"], d["flux"], d["sharpness"], d["area"], d["bbox"],
                        REASONS[1] if d["touches"] else None,
                    )
                )  # fmt: skip
            if progress and (i + 1) % 500 == 0:
                progress(f"{Path(path).name}: {i + 1}/{n} frames")
        _reject_by_running_median(recs, o)
        crop = o.crop or auto_crop(recs, src.meta.width, src.meta.height)
        used = [r for r in recs if r.reason is None]
        mid = None
        if used and mjd is not None:
            w = np.array([max(r.sharpness, 1e-9) for r in used])
            mid = str(
                Time(float(np.average([r.mjd for r in used], weights=w)), format="mjd").utc.isot
            )
        return IngestResult(
            str(path), layout.value, src.meta.width, src.meta.height,
            src.meta.header.get("fps"), recs, crop, ft.source, ft.note, mid,
            _time.perf_counter() - t0, asdict(o),
        )  # fmt: skip
    finally:
        src.close()


def _reject_by_running_median(recs: list[FrameRecord], o: IngestOptions) -> None:
    # a region much fainter per pixel than the planet is noise or a moon, not the planet - even
    # when it touches the edge (a real planet's sliver at the edge stays bright)
    good = [r.flux / r.area for r in recs if r.reason is None and r.area > 0]
    if good:
        typical = float(np.median(good))
        for r in recs:
            if r.area > 0 and r.flux / r.area < 0.3 * typical:
                r.reason = REASONS[0]
    ok = np.array([r.reason is None for r in recs])
    # long clouds: a running median follows a dip lasting many frames, so also compare each frame
    # with the capture's clear-sky level (90th percentile of the flux)
    fl = [r.flux for i, r in enumerate(recs) if ok[i]]
    if fl:
        clear = float(np.percentile(fl, 90))
        for i, r in enumerate(recs):
            if ok[i] and r.flux < o.cloud_global * clear:
                r.reason = REASONS[2]
                ok[i] = False
    for attr, floor, reason in (
        ("flux", o.cloud_drop, REASONS[2]),
        ("sharpness", o.blur_floor, REASONS[3]),
    ):
        v = np.array([getattr(r, attr) if ok[i] else np.nan for i, r in enumerate(recs)], float)
        med = _running_median(v, o.window)
        for i, r in enumerate(recs):
            if ok[i] and np.isfinite(med[i]) and v[i] < floor * med[i]:
                r.reason = reason
                ok[i] = False


def auto_crop(recs: list[FrameRecord], width: int, height: int) -> int:
    """Square side: 1.5 x the planet's extent (95th percentile, rings included) + 32 px of sky
    and alignment room, a multiple of 16, at most the frame. Each crop is centred on the planet,
    so its drift needs no room. (PIPP/AS!3 on the owner's nights kept the full 480 / 240 px.)"""
    used = [r for r in recs if r.reason is None]
    limit = max(16, max(width, height) // 16 * 16)
    if not used:
        return limit
    ext = float(
        np.percentile([max(r.bbox[2] - r.bbox[0], r.bbox[3] - r.bbox[1]) for r in used], 95)
    )
    return int(min(limit, math.ceil((1.5 * ext + 32) / 16.0) * 16))


def debayer(data: NDArray[Any], layout: ColorLayout) -> NDArray[Any]:
    """A whole frame in colour when it is raw Bayer data, else as it is."""
    if layout in _DEBAYER:
        return np.asarray(cv2.cvtColor(data, _DEBAYER[layout]))
    return data


def crop_frame(
    data: NDArray[Any], layout: ColorLayout, x: float, y: float, size: int
) -> NDArray[Any]:
    """``size`` x ``size`` around (x, y), padded with black outside the frame, debayered for raw
    Bayer data (the window starts on an even pixel so the pattern is kept)."""
    x0 = round(x) - size // 2
    y0 = round(y) - size // 2
    if layout in _DEBAYER:
        x0 -= x0 % 2
        y0 -= y0 % 2
    h, w = data.shape[:2]
    out = np.zeros((size, size, *data.shape[2:]), dtype=data.dtype)
    sx0, sy0 = max(0, x0), max(0, y0)
    sx1, sy1 = min(w, x0 + size), min(h, y0 + size)
    if sx1 > sx0 and sy1 > sy0:
        out[sy0 - y0 : sy1 - y0, sx0 - x0 : sx1 - x0] = data[sy0:sy1, sx0:sx1]
    if layout in _DEBAYER:
        return np.asarray(cv2.cvtColor(out, _DEBAYER[layout]))
    return out


def iter_crops(
    result: IngestResult, used_only: bool = True, bayer: str | None = None
) -> Iterator[tuple[FrameRecord, NDArray[Any]]]:
    """Pass 2: stream the (used) frames of an ingested capture as fixed-size crops (RGB or mono)."""
    src: VideoSource = open_video(result.path, bayer)
    layout = src.meta.layout
    try:
        for r in result.frames:
            if used_only and r.reason is not None:
                continue
            yield r, crop_frame(src.frame(r.index).data, layout, r.x, r.y, result.crop)
    finally:
        src.close()


def map_crops[R](
    result: IngestResult,
    fn: Callable[[FrameRecord, NDArray[Any]], R],
    records: Iterable[FrameRecord] | None = None,
    bayer: str | None = None,
    cancel: Any = None,
    threads: int | None = None,
) -> Iterator[tuple[FrameRecord, R]]:
    """``fn(record, crop)`` for the given records (default: the used frames), in their order, on
    threads (core/stack/parallel.py). Frames are read in the calling thread; cropping, debayering
    and ``fn`` run on the threads. Only the frames asked for are read (``iter_crops`` crops every
    used frame). Stops early when ``cancel`` is set."""
    from derot.core.stack.parallel import ordered_map

    src: VideoSource = open_video(result.path, bayer)
    layout = src.meta.layout
    recs = list(records) if records is not None else result.used
    size = result.crop

    def reads() -> Iterator[tuple[FrameRecord, NDArray[Any]]]:
        for r in recs:
            if cancel is not None and cancel.is_set():
                return
            yield r, src.frame(r.index).data

    def work(item: tuple[FrameRecord, NDArray[Any]]) -> tuple[FrameRecord, R]:
        r, data = item
        return r, fn(r, crop_frame(data, layout, r.x, r.y, size))

    try:
        yield from ordered_map(work, reads(), threads)
    finally:
        src.close()


def write_cropped_ser(result: IngestResult, out: Path, bayer: str | None = None) -> Path:
    """The used frames as a cropped SER with per-frame UTC timestamps (PIPP's output, plus the
    timestamps PIPP leaves out for AVI input) - for AS!3 or other stackers."""
    from datetime import UTC

    from derot.core.io.ser import write_ser

    first = next(iter_crops(result, bayer=bayer), None)
    if first is None:
        raise ValueError("no usable frames")
    data0 = first[1]
    layout = ColorLayout.RGB if data0.ndim == 3 else ColorLayout.MONO
    used = result.used
    stamps = (
        [Time(r.mjd, format="mjd").to_datetime(timezone=UTC) for r in used]
        if all(r.mjd is not None for r in used)
        else None
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    from derot.core.capture.equipment import session_optics

    o = session_optics(Path(result.path).parent)
    write_ser(
        out, (c for _, c in iter_crops(result, bayer=bayer)),
        layout=layout, bit_depth=8, timestamps=stamps,
        instrument=o.camera.name if o else "",
        telescope=(o.scope.name + (f" + {o.barlow:g}x barlow" if o.barlow > 1 else "")
                   + (" + ADC" if o.adc else "")) if o else "",
    )  # fmt: skip
    return out
