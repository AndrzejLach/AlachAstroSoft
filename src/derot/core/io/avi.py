"""Uncompressed AVI captures (ASICap, SharpCap, FireCapture "DIB " / Y800), streamed.

The file is memory-mapped; frames are located by walking the RIFF chunks of every ``movi`` list
(``00db``/``00dc``), so OpenDML files with ``AVIX`` extensions beyond 4 GB work too and nothing is
read until a frame is asked for. Supported: 8-bit (mono or raw Bayer; the Bayer pattern comes
from the caller, e.g. the ASICap log) and 24-bit BGR (returned as RGB). DIB rows are stored
bottom-up when the header height is positive; frames are returned top-down.

AVI has no per-frame timestamps: times come from the capture log (core/io/capture_log).
"""

from __future__ import annotations

import os
import struct
from collections.abc import Iterator
from pathlib import Path
from types import TracebackType
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from derot.core.io.frames import ColorLayout, Frame, ImageMeta

_BAYER = {
    "RGGB": ColorLayout.BAYER_RGGB,
    "GRBG": ColorLayout.BAYER_GRBG,
    "GBRG": ColorLayout.BAYER_GBRG,
    "BGGR": ColorLayout.BAYER_BGGR,
}


class AviError(ValueError):
    pass


def _chunks(buf: Any, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """(fourcc, data offset, data size) of the chunks in buf[start:end] (word-aligned)."""
    pos = start
    while pos + 8 <= end:
        fcc = bytes(buf[pos : pos + 4])
        size = struct.unpack("<I", bytes(buf[pos + 4 : pos + 8]))[0]
        yield fcc, pos + 8, size
        pos += 8 + size + (size & 1)


class AviReader:
    def __init__(self, path: str | Path, bayer: str | None = None) -> None:
        self.path = Path(path)
        self._fd: int | None = os.open(self.path, os.O_RDONLY)  # frames: one pread each
        self._mm: np.memmap[Any, np.dtype[np.uint8]] = np.memmap(
            self.path, dtype=np.uint8, mode="r"
        )
        mm = self._mm
        if bytes(mm[0:4]) != b"RIFF" or bytes(mm[8:12]) != b"AVI ":
            raise AviError(f"{self.path.name}: not an AVI file")
        self.fps: float | None = None
        width = height = bitcount = compression = 0
        n = len(mm)
        riff_size = struct.unpack("<I", bytes(mm[4:8]))[0]
        movi_data = -1
        for fcc, off, size in _chunks(mm, 12, min(n, 8 + riff_size)):
            if fcc != b"LIST":
                continue
            kind = bytes(mm[off : off + 4])
            if kind == b"hdrl":
                for f2, o2, s2 in _chunks(mm, off + 4, off + size):
                    if f2 == b"avih":
                        us = struct.unpack("<I", bytes(mm[o2 : o2 + 4]))[0]
                        self.fps = 1e6 / us if us else None
                    elif f2 == b"LIST" and bytes(mm[o2 : o2 + 4]) == b"strl":
                        for f3, o3, _s3 in _chunks(mm, o2 + 4, o2 + s2):
                            if f3 == b"strf" and not width:
                                _sz, width, height, _pl, bitcount, compression = struct.unpack(
                                    "<IiiHHI", bytes(mm[o3 : o3 + 20])
                                )
            elif kind == b"movi":
                movi_data = off + 4
                break
        if not width or movi_data < 0:
            raise AviError(f"{self.path.name}: no video stream")
        stride = ((width * bitcount + 31) // 32) * 4
        self.offsets = self._walk(movi_data, stride * abs(height))
        if not width or not self.offsets:
            raise AviError(f"{self.path.name}: no video stream or no frames")
        fourcc = compression.to_bytes(4, "little")
        if compression not in (0, 3) and fourcc not in (b"Y800", b"Y8  ", b"GREY", b"RGB "):
            raise AviError(f"{self.path.name}: compressed video ({fourcc!r}) is not supported")
        if bitcount not in (8, 24):
            raise AviError(f"{self.path.name}: {bitcount}-bit frames are not supported")
        self.bottom_up = height > 0 and compression == 0
        self.width, self.height = width, abs(height)
        self.bitcount = bitcount
        self.stride = ((width * bitcount + 31) // 32) * 4
        self.frame_size = self.stride * self.height
        if bitcount == 24:
            layout = ColorLayout.RGB
        else:
            layout = _BAYER.get((bayer or "").upper(), ColorLayout.MONO)
        self.meta = ImageMeta(
            self.path,
            self.width,
            self.height,
            8,
            layout,
            frame_count=len(self.offsets),
            header={"fps": self.fps, "bitcount": bitcount, "fourcc": fourcc.decode("latin-1")},
        )

    def _walk(self, pos: int, frame_size: int) -> list[int]:
        """Frame offsets from the first ``movi`` to the end of the file, chunk by chunk.

        RIFF/LIST sizes are not trusted: ASICap writes files over 2 GB whose third part lacks
        its ``RIFF`` header (``AVIX LIST ...`` directly) and whose first ``movi`` size can be
        wrong. So: frame chunks (``##db``/``##dc`` of the expected size) are taken, RIFF and
        LIST headers are stepped into, a bare ``AVIX`` is stepped over, index chunks skipped."""
        mm = self._mm
        n = len(mm)
        out: list[int] = []
        while pos + 8 <= n:
            fcc = bytes(mm[pos : pos + 4])
            size = struct.unpack("<I", bytes(mm[pos + 4 : pos + 8]))[0]
            if fcc[2:] in (b"db", b"dc") and fcc[:2].isdigit():
                if size == frame_size and pos + 8 + size <= n:
                    out.append(pos + 8)
                elif pos + 8 + size > n:
                    break  # a truncated last frame
                pos += 8 + size + (size & 1)
            elif fcc in (b"RIFF", b"LIST"):
                pos += 12  # step into the list
            elif fcc == b"AVIX":
                pos += 4  # a part without its RIFF header
            elif fcc in (b"idx1", b"indx", b"JUNK") or (fcc[:2] == b"ix" and fcc[2:].isdigit()):
                if pos + 8 + size > n:
                    break
                pos += 8 + size + (size & 1)
            else:
                break  # unknown data: stop rather than guess
        return out

    def __len__(self) -> int:
        return len(self.offsets)

    def raw(self, index: int) -> NDArray[np.uint8]:
        """Frame ``index`` top-down, RGB for 24-bit; a fresh array.

        One pread per frame: streaming through the memory map faulted page by page (~0.45 GB/s
        on an internal SSD that reads the same file at 4.3 GB/s)."""
        if self._fd is None:
            raise ValueError("reader is closed")
        buf = os.pread(self._fd, self.frame_size, self.offsets[index])
        a = np.frombuffer(buf, np.uint8).reshape(self.height, self.stride)
        bpp = self.bitcount // 8
        a = a[:, : self.width * bpp]
        if bpp == 3:
            img: NDArray[np.uint8] = a.reshape(self.height, self.width, 3)
            if self.bottom_up:
                img = np.asarray(cv2.flip(img, 0), dtype=np.uint8)
            return np.asarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB), dtype=np.uint8)
        return np.asarray(cv2.flip(a, 0)) if self.bottom_up else np.array(a)

    def frame(self, index: int) -> Frame:
        return Frame(self.raw(index), self.meta, index)

    def __iter__(self) -> Iterator[Frame]:
        for i in range(len(self)):
            yield self.frame(i)

    def close(self) -> None:
        if getattr(self, "_fd", None) is not None:
            os.close(self._fd)  # type: ignore[arg-type]
            self._fd = None
        mm = getattr(self, "_mm", None)
        if mm is not None and getattr(mm, "_mmap", None) is not None:
            mm._mmap.close()

    def __enter__(self) -> AviReader:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


# --- writing (tests, self-test sessions) ----------------------------------------------------------


def _chunk(fcc: bytes, data: bytes) -> bytes:
    return fcc + struct.pack("<I", len(data)) + data + (b"\0" if len(data) & 1 else b"")


def _list(kind: bytes, body: bytes) -> bytes:
    return b"LIST" + struct.pack("<I", len(body) + 4) + kind + body


def write_avi(
    path: Path, frames: list[np.ndarray], fps: float = 50.0, asicap_bug: bool = False
) -> Path:
    """frames: H x W (8-bit, grey palette) or H x W x 3 RGB (24-bit). Stored bottom-up (DIB).
    ``asicap_bug``: split into RIFF 'AVI ' + RIFF 'AVIX' + a part without its RIFF header,
    with a wrong first movi size - the layout ASICap writes for files over 2 GB."""
    h, w = frames[0].shape[:2]
    bits = 24 if frames[0].ndim == 3 else 8
    stride = ((w * bits + 31) // 32) * 4

    def payload(f: np.ndarray) -> bytes:
        a = f[..., ::-1] if f.ndim == 3 else f  # BGR on disk
        a = a[::-1].reshape(h, -1)  # bottom-up
        out = np.zeros((h, stride), np.uint8)
        out[:, : a.shape[1]] = a
        return out.tobytes()

    avih = struct.pack("<10I", int(1e6 / fps), 0, 0, 0x10, len(frames), 0, 1, 0, w, h) + bytes(16)
    strh = b"vids" + b"DIB " + bytes(48)
    strf = struct.pack("<IiiHHIIiiII", 40, w, h, 1, bits, 0, stride * h, 0, 0, 0, 0)
    if bits == 8:
        strf += bytes(b for i in range(256) for b in (i, i, i, 0))
    hdrl = _list(
        b"hdrl",
        _chunk(b"avih", avih) + _list(b"strl", _chunk(b"strh", strh) + _chunk(b"strf", strf)),
    )
    chunks = [_chunk(b"00db", payload(f)) for f in frames]
    if not asicap_bug:
        movi = _list(b"movi", b"".join(chunks))
        body = b"AVI " + hdrl + movi
        path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
        return path
    a, b = len(chunks) // 3, 2 * len(chunks) // 3
    movi1 = b"LIST" + struct.pack("<I", 4) + b"movi" + b"".join(chunks[:a])  # wrong size
    part1 = b"AVI " + hdrl + movi1
    movi2 = _list(b"movi", b"".join(chunks[a:b]))
    part2 = b"AVIX" + movi2
    part3 = b"AVIX" + _list(b"movi", b"".join(chunks[b:]))  # no 'RIFF' + size before it
    path.write_bytes(
        b"RIFF" + struct.pack("<I", len(part1)) + part1
        + b"RIFF" + struct.pack("<I", len(part2)) + part2 + part3
    )  # fmt: skip
    return path
