"""Service endpoints of the frame preview (Stack tab, "All frames"): slide through a capture.

    GET  /api/video/info?path=                    frames, size, fps, per-frame times, and after
                                                  Analyse each frame's quality / why it was rejected
    GET  /api/video/frame?path=&index=[&centre=1]  PNG of one frame, whole or centred on the planet

The capture stays open between requests (finding the frames of a multi-GB AVI means walking the
whole file) and is closed after ``IDLE_S`` without one, so a disk can be ejected. Every frame of a
capture is shown at the same levels: clouds and seeing must look like what they are.
"""

from __future__ import annotations

import threading
from bisect import bisect_right
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from derot.service.api import ApiError
from derot.service.cache import file_sig

IDLE_S = 20.0  # the capture file is closed this long after the last request
LEVEL_SAMPLES = 9  # frames looked at for the capture's white level


class _Capture:
    """One open capture with what the preview needs from its analysis."""

    def __init__(self, path: Path) -> None:
        from derot.core.io.video import open_video

        self.src = open_video(path)
        try:
            self.white = self._white()
        except BaseException:
            self.src.close()
            raise
        self.info: dict[str, Any] | None = None
        self.crop = 0
        self.pos_index: list[int] = []  # frames where the planet was found, ascending
        self.pos: list[tuple[float, float]] = []
        self.reasons: dict[int, str] = {}
        self.quality: dict[int, float] = {}
        self.kept: set[int] = set()
        self._analysis(path)

    def _white(self) -> float:
        n = len(self.src)
        idx = sorted({round(i) for i in np.linspace(0, n - 1, min(n, LEVEL_SAMPLES))}) if n else []
        return (
            max((float(np.percentile(self.src.frame(i).data, 99.8)) for i in idx), default=0) or 1
        )

    def _analysis(self, path: Path) -> None:
        from derot.core.stack.ingest import IngestResult
        from derot.core.stack.quality import GradeResult

        ing_p, gr_p = _analysis_files(path)
        if not ing_p.exists():
            return
        r = IngestResult.load(ing_p)
        self.crop = r.crop
        for f in r.frames:
            if f.reason is not None:
                self.reasons[f.index] = f.reason
            if f.reason != "planet missing":
                self.pos_index.append(f.index)
                self.pos.append((f.x, f.y))
        if gr_p.exists():
            g = GradeResult.load(gr_p)
            best = max(g.scores, default=0.0)
            if best > 0:
                self.quality = {i: 100 * s / best for i, s in g.score_of().items()}
            self.kept = set(g.keep)

    def centre(self, index: int) -> tuple[float, float] | None:
        """The planet's place in a frame; where it was last seen when the frame has none."""
        if not self.pos:
            return None
        return self.pos[max(0, bisect_right(self.pos_index, index) - 1)]


def _analysis_files(path: Path) -> tuple[Path, Path]:
    d = path.parent / "stacks" / "ingest"
    return d / f"{path.name}.ingest.json", d / f"{path.name}.grade.json"


_lock = threading.Lock()  # held while reading: one disk, and a reader is not thread-safe
_open: tuple[Any, _Capture] | None = None
_timer: threading.Timer | None = None


def close() -> None:
    """Close the capture kept open."""
    global _open, _timer
    with _lock:
        if _timer is not None:
            _timer.cancel()
            _timer = None
        if _open is not None:
            _open[1].src.close()
            _open = None


def _capture(path: str) -> _Capture:
    """The open capture (call with the lock held); opened again when a file behind it changed."""
    global _open, _timer
    p = Path(path).expanduser()
    if not p.is_file():
        raise ApiError(404, f"no such capture: {p.name}")
    key = (p, file_sig(p), *(file_sig(f) for f in _analysis_files(p)))
    if _open is None or _open[0] != key:
        if _open is not None:
            _open[1].src.close()
            _open = None
        try:
            _open = (key, _Capture(p))
        except (OSError, ValueError) as exc:
            raise ApiError(400, f"cannot read {p.name}: {exc}") from exc
    if _timer is not None:
        _timer.cancel()
    _timer = threading.Timer(IDLE_S, close)
    _timer.daemon = True
    _timer.start()
    return _open[1]


def info(path: str) -> dict[str, Any]:
    with _lock:
        c = _capture(path)
        if c.info is None:
            c.info = _info(c)
        return c.info


def _info(c: _Capture) -> dict[str, Any]:
    from derot.core.io.video import frame_times

    m, n = c.src.meta, len(c.src)
    ft = frame_times(c.src)
    start, offsets, fps = None, None, m.header.get("fps")
    if ft.times is not None and n:
        s = (ft.times.mjd - ft.times[0].mjd) * 86400.0
        start, offsets = ft.times[0].isot, [round(float(x), 3) for x in s]
        if n > 1 and s[-1] > 0:
            fps = (n - 1) / float(s[-1])
    return {
        "frames": n,
        "width": m.width,
        "height": m.height,
        "bit_depth": m.bit_depth,
        "layout": m.layout.value,
        "fps": round(float(fps), 2) if fps else None,
        "start_utc": start,
        "offsets_s": offsets,
        "times_note": ft.note,
        "times_uncertain": ft.uncertain,
        "crop": c.crop if c.pos else None,
        # one entry per frame, null where there is nothing to say
        "quality": [_round(c.quality.get(i)) for i in range(n)] if c.quality else None,
        "rejected": [c.reasons.get(i) for i in range(n)] if c.reasons else None,
        "kept": [i in c.kept for i in range(n)] if c.kept else None,
    }


def _round(v: float | None) -> float | None:
    return None if v is None else round(v, 1)


def frame_png(path: str, index: int, centre: bool = False) -> bytes:
    from derot.core.stack.ingest import crop_frame, debayer

    with _lock:
        c = _capture(path)
        n = len(c.src)
        if not 0 <= index < n:
            raise ApiError(404, f"frame {index} of {n}")
        data, layout, white = c.src.frame(index).data, c.src.meta.layout, c.white
        at, crop = c.centre(index) if centre else None, c.crop
    img = crop_frame(data, layout, *at, crop) if at and crop else debayer(data, layout)
    return _png(img, white)


def _png(img: NDArray[Any], white: float) -> bytes:
    out = cv2.convertScaleAbs(img, alpha=255.0 / white)  # rounds and saturates
    if out.ndim == 3:
        out = np.asarray(cv2.cvtColor(out, cv2.COLOR_RGB2BGR))
    ok, buf = cv2.imencode(".png", out, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    if not ok:
        raise ApiError(500, "PNG encoding failed")
    return bytes(buf)


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "GET" and path == "/api/video/info":
        return info(q["path"])
    if method == "GET" and path == "/api/video/frame":
        return frame_png(q["path"], int(q["index"]), q.get("centre") in ("1", "true"))
    return None
