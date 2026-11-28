"""Read WinJUPOS image-measurement files, used only as reference values for validation.

* ``.ims.xml``: WinJUPOS XML export (``ImageMeasurementSettings``).
* ``.ims``: binary measurement file. Field offsets were worked out only by comparing data
  files with their XML exports; see ``docs/formats/winjupos-ims.md``. We never write these files.

All centres are returned in **our** convention: 0-based pixel-centre origin (the centre of the
top-left pixel is (0, 0)), which matches the XML. The binary file stores corner-origin values,
so 0.5 px is subtracted.
"""

from __future__ import annotations

import math
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from astropy.time import Time

IMS_MAGIC = b"\x07**IMS**"


@dataclass(frozen=True)
class WinJuposMeasurement:
    path: Path
    time: Time  # UTC
    center_x: float  # px, 0-based pixel-centre origin
    center_y: float
    equatorial_radius: float  # px
    rotation_deg: float
    geo_lon_deg: float
    geo_lat_deg: float
    mirrored: bool | None = None  # None = unknown
    body: str | None = None
    cm_deg: tuple[float | None, float | None, float | None] = (None, None, None)  # CM I, II, III
    de_deg: float | None = None
    image_path: str | None = None  # Windows path of the measured image, as WinJUPOS stored it


def read_ims_xml(path: str | Path) -> WinJuposMeasurement:
    path = Path(path)
    root = ET.parse(path).getroot()
    node = root.find("ImageMeasurementSettings")
    if node is None:
        raise ValueError(f"{path}: no ImageMeasurementSettings element")

    def text(tag: str) -> str | None:
        value = node.findtext(tag)
        return value.strip() if value is not None else None

    def num(tag: str) -> float:
        value = text(tag)
        if value is None:
            raise ValueError(f"{path}: missing <{tag}>")
        return float(value)

    def opt(tag: str) -> float | None:
        value = text(tag)
        return float(value) if value else None

    mirrored_text = text("MirroredInvertedImage")
    return WinJuposMeasurement(
        path=path,
        time=Time(num("JulianDateUT"), format="jd", scale="utc"),
        center_x=num("CenterXPixel"),
        center_y=num("CenterYPixel"),
        equatorial_radius=num("EquatorialRadiusPixel"),
        rotation_deg=num("RotationAngleDeg"),
        geo_lon_deg=num("GeoLongDeg"),
        geo_lat_deg=num("GeoLatDeg"),
        mirrored=None if mirrored_text is None else mirrored_text.lower() == "true",
        body=text("Body"),
        cm_deg=(opt("CM1Deg"), opt("CM2Deg"), opt("CM3Deg")),
        de_deg=opt("DeclinationOfEarthOnPlanetDeg"),
        image_path=text("FileName"),
    )


def read_ims(path: str | Path) -> WinJuposMeasurement:
    """Read the fields of a binary ``.ims`` file that we could map with confidence."""
    path = Path(path)
    raw = path.read_bytes()
    if not raw.startswith(IMS_MAGIC) or len(raw) < 160:
        raise ValueError(f"{path}: not a WinJUPOS .ims file")

    def d(offset: int) -> float:
        value: float = struct.unpack_from("<d", raw, offset)[0]
        return value

    return WinJuposMeasurement(
        path=path,
        time=Time(d(16), format="jd", scale="utc"),
        geo_lon_deg=d(24),
        geo_lat_deg=d(32),
        center_x=d(100) - 0.5,
        center_y=d(108) - 0.5,
        equatorial_radius=d(116),
        rotation_deg=math.degrees(d(124)),
        # Bytes 145-147: all 0xFF in measurements of the owner's (mirrored) stacks, all 0 in the
        # non-mirrored derotated outputs (XML: MirroredInvertedImage False). Mirroring of the
        # stacks is independently confirmed by the ephemeris (Titan's position, 2026-11-08).
        mirrored=raw[145:148] != b"\x00\x00\x00",
        image_path=_ims_image_path(raw),
    )


def _ims_image_path(raw: bytes) -> str | None:
    marker = raw.find(b"*WS*")
    if marker < 0 or marker + 8 > len(raw):
        return None
    (length,) = struct.unpack_from("<i", raw, marker + 4)
    start = marker + 8
    if length <= 0 or start + length > len(raw):
        return None
    return raw[start : start + length].decode("utf-16-le", errors="replace")
