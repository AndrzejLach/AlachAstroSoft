"""Common in-memory image types shared by all readers."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray


class ColorLayout(Enum):
    """How the samples of one frame are arranged."""

    MONO = "mono"
    RGB = "rgb"  # H x W x 3, channel order R, G, B
    BAYER_RGGB = "bayer_rggb"
    BAYER_GRBG = "bayer_grbg"
    BAYER_GBRG = "bayer_gbrg"
    BAYER_BGGR = "bayer_bggr"

    @property
    def is_bayer(self) -> bool:
        return self.value.startswith("bayer_")

    @property
    def planes(self) -> int:
        return 3 if self is ColorLayout.RGB else 1


@dataclass(frozen=True)
class ImageMeta:
    """Static description of an image or of every frame in a video."""

    path: Path
    width: int
    height: int
    bit_depth: int  # significant bits per sample (e.g. 12 for 12-bit data in uint16)
    layout: ColorLayout
    frame_count: int = 1
    header: dict[str, Any] = field(default_factory=dict)  # raw format-specific header fields

    @property
    def dtype(self) -> np.dtype[Any]:
        return np.dtype(np.uint8) if self.bit_depth <= 8 else np.dtype(np.uint16)


@dataclass(frozen=True)
class Frame:
    """One image: pixel data plus its description.

    ``data`` is H x W (mono / Bayer) or H x W x 3 (RGB order), dtype uint8 or uint16
    (float32 for FITS files that store floating-point data).
    """

    data: NDArray[Any]
    meta: ImageMeta
    index: int = 0  # frame index within a video, 0 for still images
