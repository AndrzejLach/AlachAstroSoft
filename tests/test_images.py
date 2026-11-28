from pathlib import Path

import cv2
import numpy as np
import pytest
import tifffile
from astropy.io import fits

from derot.core.io.frames import ColorLayout
from derot.core.io.images import UnsupportedFormat, read_image


def _rgb16() -> np.ndarray:
    a = np.zeros((4, 5, 3), np.uint16)
    a[..., 0] = 1000  # R
    a[..., 2] = 3000  # B
    a[0, 0] = (65535, 1, 2)
    return a


def test_tiff_rgb16(tmp_path: Path) -> None:
    p = tmp_path / "a.tif"
    tifffile.imwrite(p, _rgb16(), photometric="rgb")
    f = read_image(p)
    assert f.meta.layout is ColorLayout.RGB and f.meta.bit_depth == 16
    np.testing.assert_array_equal(f.data, _rgb16())


def test_png_rgb16_keeps_depth_and_order(tmp_path: Path) -> None:
    p = tmp_path / "a.png"
    cv2.imwrite(str(p), cv2.cvtColor(_rgb16(), cv2.COLOR_RGB2BGR))
    f = read_image(p)
    assert f.meta.bit_depth == 16
    np.testing.assert_array_equal(f.data, _rgb16())


def test_png_mono8(tmp_path: Path) -> None:
    p = tmp_path / "m.png"
    cv2.imwrite(str(p), np.full((3, 3), 7, np.uint8))
    f = read_image(p)
    assert f.meta.layout is ColorLayout.MONO and f.meta.bit_depth == 8


@pytest.mark.parametrize("roworder", [None, "TOP-DOWN"])
def test_fits_row_order(tmp_path: Path, roworder: str | None) -> None:
    img = np.arange(12, dtype=np.uint16).reshape(3, 4)  # row 0 = top of the picture
    stored = img if roworder == "TOP-DOWN" else img[::-1]
    hdu = fits.PrimaryHDU(stored)
    if roworder:
        hdu.header["ROWORDER"] = roworder
    p = tmp_path / "a.fits"
    hdu.writeto(p)
    f = read_image(p)
    assert f.data.dtype == np.uint16
    np.testing.assert_array_equal(f.data, img)


def test_fits_colour_planes(tmp_path: Path) -> None:
    rgb = _rgb16()
    p = tmp_path / "c.fits"
    fits.PrimaryHDU(np.moveaxis(rgb[::-1], -1, 0)).writeto(p)
    f = read_image(p)
    assert f.meta.layout is ColorLayout.RGB
    np.testing.assert_array_equal(f.data, rgb)


def test_unsupported(tmp_path: Path) -> None:
    with pytest.raises(UnsupportedFormat):
        read_image(tmp_path / "a.jpg")
