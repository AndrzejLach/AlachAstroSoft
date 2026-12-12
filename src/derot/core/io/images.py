"""Still-image readers: TIFF, PNG, FITS. All return a Frame in RGB channel order."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np
import tifffile
from astropy.io import fits
from numpy.typing import NDArray

from derot.core.io.frames import ColorLayout, Frame, ImageMeta

TIFF_SUFFIXES = {".tif", ".tiff"}
PNG_SUFFIXES = {".png"}
FITS_SUFFIXES = {".fits", ".fit", ".fts"}
IMAGE_SUFFIXES = TIFF_SUFFIXES | PNG_SUFFIXES | FITS_SUFFIXES


class UnsupportedFormat(ValueError):
    pass


def read_image(path: str | Path) -> Frame:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in TIFF_SUFFIXES:
        return _read_tiff(path)
    if suffix in PNG_SUFFIXES:
        return _read_png(path)
    if suffix in FITS_SUFFIXES:
        return _read_fits(path)
    raise UnsupportedFormat(f"{path}: unsupported image type {suffix!r}")


def image_info(path: str | Path) -> tuple[int, int, str]:
    """(width, height, dtype) of an image as ``read_image`` would return it, from the file header
    where the format allows (TIFF, PNG); FITS and anything unusual are read in full."""
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        if suffix in TIFF_SUFFIXES:
            with tifffile.TiffFile(path) as tif:
                page = tif.pages.first
                kind = np.dtype(page.dtype).kind if page.dtype is not None else ""
                spp = int(page.samplesperpixel)
                if kind in "uif" and spp in (1, 3, 4) and int(page.imagedepth) == 1:
                    return int(page.imagewidth), int(page.imagelength), str(np.dtype(page.dtype))
        elif suffix in PNG_SUFFIXES:
            with path.open("rb") as fh:
                head = fh.read(26)
            if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
                depth, colour = head[24], head[25]
                if colour != 3:  # palette PNGs decode to 8-bit colour: read them
                    dtype = "uint16" if depth == 16 else "uint8"
                    w = int.from_bytes(head[16:20], "big")
                    return w, int.from_bytes(head[20:24], "big"), dtype
    except (OSError, ValueError, tifffile.TiffFileError):
        pass
    meta = read_image(path)
    h, w = meta.data.shape[:2]
    return int(w), int(h), str(meta.data.dtype)


def _layout_for(data: NDArray[Any], path: Path) -> tuple[NDArray[Any], ColorLayout]:
    if data.ndim == 2:
        return data, ColorLayout.MONO
    if data.ndim == 3 and data.shape[2] == 4:  # drop alpha
        data = data[..., :3]
    if data.ndim == 3 and data.shape[2] == 3:
        return data, ColorLayout.RGB
    if data.ndim == 3 and data.shape[2] == 1:
        return data[..., 0], ColorLayout.MONO
    raise UnsupportedFormat(f"{path}: unexpected image shape {data.shape}")


def _bit_depth(data: NDArray[Any]) -> int:
    if data.dtype == np.uint8:
        return 8
    if data.dtype == np.uint16:
        return 16
    return 32  # float FITS data


def _make_frame(data: NDArray[Any], path: Path, header: dict[str, Any]) -> Frame:
    data, layout = _layout_for(data, path)
    data = np.ascontiguousarray(data)
    meta = ImageMeta(
        path=path,
        width=int(data.shape[1]),
        height=int(data.shape[0]),
        bit_depth=_bit_depth(data),
        layout=layout,
        header=header,
    )
    return Frame(data=data, meta=meta)


def _read_tiff(path: Path) -> Frame:
    with tifffile.TiffFile(path) as tif:
        page = tif.pages.first
        data = np.asarray(page.asarray())
        header: dict[str, Any] = {}
        for name in ("DateTime", "ImageDescription", "Software"):
            tag = page.tags.get(name)
            if tag is not None:
                header[name] = tag.value
    return _make_frame(data, path, header)


def _read_png(path: Path) -> Frame:
    data = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if data is None:
        raise UnsupportedFormat(f"{path}: could not decode PNG")
    if data.ndim == 3 and data.shape[2] == 3:
        data = cv2.cvtColor(data, cv2.COLOR_BGR2RGB)
    elif data.ndim == 3 and data.shape[2] == 4:
        data = cv2.cvtColor(data, cv2.COLOR_BGRA2RGB)
    return _make_frame(np.asarray(data), path, {})


def _read_fits(path: Path) -> Frame:
    with fits.open(path, memmap=False) as hdul:
        hdu = next((h for h in hdul if h.data is not None), None)
        if hdu is None:
            raise UnsupportedFormat(f"{path}: FITS file has no image data")
        data = np.asarray(hdu.data)
        header = {k: v for k, v in hdu.header.items() if k}
    if data.ndim == 3 and data.shape[0] == 3:  # FITS colour is stored plane-first
        data = np.moveaxis(data, 0, -1)
    if data.dtype.kind == "f":
        data = data.astype(np.float32)
    elif data.dtype.kind in "iu" and data.dtype.itemsize == 2:
        data = data.astype(np.uint16)  # astropy applies BZERO; normalise to uint16
    elif data.dtype.kind in "iu" and data.dtype.itemsize == 1:
        data = data.astype(np.uint8)
    # Standard FITS row 0 is the bottom of the image; flip so row 0 is the top like every other
    # format. Capture software that writes top-down rows says so with ROWORDER = 'TOP-DOWN'.
    if str(header.get("ROWORDER", "BOTTOM-UP")).strip().upper() != "TOP-DOWN":
        data = data[::-1]
    return _make_frame(data, path, header)
