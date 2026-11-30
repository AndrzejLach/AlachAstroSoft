"""One interface for video captures (SER and AVI) and the UTC time of every frame.

Frame times, in order of trust:
1. SER per-frame timestamps;
2. the ASICap capture log next to the file (start/end, see core/io/capture_log);
3. the file name's UT stamp + the frame rate (flagged uncertain: the stamp is to 6 s);
4. none.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import astropy.units as u
import numpy as np
from astropy.time import Time

from derot.core.io.avi import AviReader
from derot.core.io.capture_log import CaptureLog, capture_times, log_for
from derot.core.io.frames import Frame, ImageMeta
from derot.core.io.ser import SerReader
from derot.core.io.timestamps import time_from_filename

VIDEO_SUFFIXES = {".ser", ".avi"}


class VideoSource(Protocol):
    path: Path
    meta: ImageMeta

    def __len__(self) -> int: ...
    def frame(self, index: int) -> Frame: ...
    def close(self) -> None: ...


def bayer_override(capture: Path) -> str | None:
    """derot.toml ``[ingest] bayer = "RGGB"`` in the capture's folder (or its parent)."""
    for folder in (capture.parent, capture.parent.parent):
        cfg = folder / "derot.toml"
        if cfg.exists():
            try:
                b = tomllib.loads(cfg.read_text()).get("ingest", {}).get("bayer")
            except (tomllib.TOMLDecodeError, OSError):
                b = None
            if isinstance(b, str) and b:
                return b.upper()
    return None


def open_video(path: str | Path, bayer: str | None = None) -> VideoSource:
    """SER or AVI. Bayer pattern: ``bayer``, else derot.toml, else the ASICap log (AVI) or the
    SER header."""
    p = Path(path)
    suf = p.suffix.lower()
    if suf == ".ser":
        return SerReader(p)
    if suf == ".avi":
        log = log_for(p)
        return AviReader(p, bayer=bayer or bayer_override(p) or (log.bayer if log else None))
    raise ValueError(f"{p.name}: not a SER or AVI capture")


@dataclass
class FrameTimes:
    times: Time | None  # one per frame (UTC)
    source: str  # ser | log | filename | none
    note: str
    uncertain: bool = False


def frame_times(src: VideoSource) -> FrameTimes:
    n = len(src)
    if isinstance(src, SerReader) and src.has_frame_timestamps:
        t = src.frame_times()
        if t is not None:
            return FrameTimes(t, "ser", "SER per-frame timestamps")
    log: CaptureLog | None = log_for(src.path)
    if log is not None:
        ct = capture_times(log, src.path)
        if ct is not None:
            return FrameTimes(ct.frame_times(n), "log", ct.note)
    stamp = time_from_filename(src.path)
    fps: Any = src.meta.header.get("fps")
    if stamp is not None and fps:
        t = stamp.time + (np.arange(n) + 0.5) / float(fps) * u.s
        return FrameTimes(t, "filename", "file-name UT stamp + frame rate", uncertain=True)
    return FrameTimes(None, "none", "no frame times")
