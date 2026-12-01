"""Frames for collimation: image files, short SER/AVI captures, and a folder watcher that picks up
new snapshots (ASICap, FireCapture) as they are saved."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from numpy.typing import NDArray

from derot.core.io.frames import ColorLayout
from derot.core.io.images import IMAGE_SUFFIXES, read_image
from derot.core.io.video import VIDEO_SUFFIXES, open_video

FRAME_SUFFIXES = IMAGE_SUFFIXES | VIDEO_SUFFIXES | {".jpg", ".jpeg", ".bmp"}
SKIP_DIRS = {"collimation", "stacks", "measurements", "derotated"}


def _is_bayer(layout: ColorLayout) -> bool:
    return layout not in (ColorLayout.MONO, ColorLayout.RGB)


def read_frames(path: Path, max_frames: int = 30) -> Iterator[tuple[NDArray[Any], bool, float]]:
    """(pixels, is Bayer mosaic, unix time) for an image, or up to ``max_frames`` evenly spread
    frames of a capture (times spread over the file's last ``n/fps`` seconds when unknown)."""
    suf = path.suffix.lower()
    mtime = path.stat().st_mtime
    if suf in VIDEO_SUFFIXES:
        src = open_video(path)
        try:
            n = len(src)
            k = min(n, max_frames)
            for j in range(k):
                i = round(j * (n - 1) / max(k - 1, 1))
                fr = src.frame(i)
                yield fr.data, _is_bayer(src.meta.layout), mtime - (k - 1 - j) * 0.01
        finally:
            src.close()
        return
    if suf in (".jpg", ".jpeg", ".bmp"):
        import cv2

        img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if img is None:
            raise ValueError(f"{path.name}: cannot read")
        yield img, False, mtime
        return
    fr = read_image(path)
    yield fr.data, _is_bayer(fr.meta.layout), mtime


@dataclass
class FolderWatcher:
    """New frame files under ``folder`` (two levels deep: ASICap makes target/date folders),
    reported once their size has stopped changing. Files present at start are ignored unless
    ``include_existing``."""

    folder: Path
    include_existing: bool = False
    depth: int = 2
    _seen: set[Path] = field(default_factory=set)
    _sizes: dict[Path, int] = field(default_factory=dict)
    _started: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        if not self.include_existing:
            self._seen = set(self._scan())

    def _scan(self) -> Iterator[Path]:
        def walk(d: Path, level: int) -> Iterator[Path]:
            try:
                entries = list(d.iterdir())
            except OSError:
                return
            for e in entries:
                if e.name.startswith("."):
                    continue
                if e.is_dir():
                    if level < self.depth and e.name not in SKIP_DIRS:
                        yield from walk(e, level + 1)
                elif e.suffix.lower() in FRAME_SUFFIXES:
                    yield e

        yield from walk(self.folder, 0)

    def poll(self) -> list[Path]:
        """Files that appeared and are complete (same size on two polls), oldest first."""
        ready = []
        for p in self._scan():
            if p in self._seen:
                continue
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if size > 0 and self._sizes.get(p) == size:
                ready.append(p)
                self._seen.add(p)
                self._sizes.pop(p, None)
            else:
                self._sizes[p] = size
        return sorted(ready, key=lambda q: q.stat().st_mtime)
