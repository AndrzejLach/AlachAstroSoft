"""Annotated map pictures: the cylindrical map and the polar views with a title, a description,
a coordinate grid and degree labels (``<map>_annotated.png``, ``<map>_north_annotated.png``,
``<map>_south_annotated.png``), beside the plain PNGs that the globe and processing use.

Text is drawn with Pillow in the app's Geist font (SIL OFL, src/derot/resources/fonts). The
grid follows the map's own conventions: longitudes in its system increasing to the left like
the disc (or to the right), planetographic latitudes, polar views seen from above / below the
pole with longitude 0 at the bottom (core/maps.py polar_view).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw, ImageFont

from derot.core.ephem.bodies import PLANETS

FONTS = Path(__file__).resolve().parents[1] / "resources" / "fonts"
BG = (13, 15, 18)
INK = (231, 234, 236)
MUTED = (147, 160, 168)
GRID = (255, 255, 255, 58)
EDGE = (120, 130, 138)
BRAND = "AlachAstroSoft"
DASH = "\u2013"


@cache
def font(size: int, weight: str = "Regular") -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"Geist-{weight}.ttf"), size)


@dataclass
class MapFacts:
    """What the description says: planet, longitude system, time span and image count."""

    planet: str
    system: str
    first: str = ""  # UT "YYYY-MM-DD HH:MM"
    last: str = ""
    images: int = 0
    covered_pct: float | None = None
    processed: bool = False

    @property
    def system_label(self) -> str:
        if self.system == "IAU":
            return "IAU system"
        if self.system == "Clouds":
            return "cloud-top system (4-day rotation)"
        return f"System {self.system}"

    def span(self) -> str:
        if not self.first:
            return ""
        if self.first == self.last or not self.last:
            return f"{self.first} UT"
        if self.first[:10] == self.last[:10]:
            return f"{self.first} {DASH} {self.last[11:]} UT"
        return f"{self.first} {DASH} {self.last} UT"

    def summary(self) -> str:
        parts = [self.span()]
        if self.images:
            parts.append(f"{self.images} image{'s' if self.images != 1 else ''}")
        if self.covered_pct is not None:
            parts.append(f"{self.covered_pct:.0f} % of longitudes seen")
        if self.processed:
            parts.append("processed")
        return "  ·  ".join(p for p in parts if p)


def facts_from_log(log: dict[str, Any], processed: bool = False) -> MapFacts:
    times = sorted(str(f.get("time", ""))[:16].replace("T", " ") for f in log.get("frames", []))
    times = [t for t in times if t]
    cov = log.get("longitude_covered_pct")
    return MapFacts(
        planet=str(log.get("planet", "")).capitalize(),
        system=str(log.get("system", "")),
        first=times[0] if times else "",
        last=times[-1] if times else "",
        images=len(log.get("frames", [])),
        covered_pct=float(cov) if cov is not None else None,
        processed=processed,
    )


def _to_pil(bgr: NDArray[np.uint8]) -> Image.Image:
    a = np.asarray(bgr, np.uint8)
    if a.ndim == 2:
        a = np.repeat(a[..., None], 3, axis=2)
    return Image.fromarray(np.ascontiguousarray(a[..., ::-1]), "RGB")


def _to_bgr(img: Image.Image) -> NDArray[np.uint8]:
    out: NDArray[np.uint8] = np.ascontiguousarray(np.asarray(img.convert("RGB"))[..., ::-1])
    return out


def _deg(v: float, signed: bool = False) -> str:
    n = round(v)
    return f"{n:+d}°" if signed and n else f"{n}°"


def _text(d: ImageDraw.ImageDraw, xy: tuple[float, float], s: str, f: Any, fill: Any,
          anchor: str = "la") -> None:  # fmt: skip
    d.text(xy, s, font=f, fill=fill, anchor=anchor)


def _steps(px_per_deg: float, min_px: float, options: tuple[int, ...]) -> int:
    return next((s for s in options if s * px_per_deg >= min_px), options[-1])


def annotate_cylindrical(disp: NDArray[np.uint8], lon: NDArray[Any], lat: NDArray[Any],
                         facts: MapFacts, seen: NDArray[np.bool_] | None = None,
                         scale: float | None = None) -> NDArray[np.uint8]:  # fmt: skip
    """The cylindrical map (an 8-bit BGR picture without grid) on a dark sheet: title, the time
    span, a grid with longitude labels above and below and latitude labels on both sides, and
    a caption naming the system, the latitudes and the projection. With ``seen``, the sheet is
    cropped to the seen latitudes (rounded out to 10 degrees)."""
    lat = np.asarray(lat, float)
    if seen is not None and seen.any():
        rows = np.flatnonzero(seen.any(axis=1))
        half = abs(float(lat[0] - lat[1])) / 2
        hi_lat = min(float(lat[0]) + half, math.ceil(float(lat[rows[0]]) / 10 - 1e-6) * 10)
        lo_lat = max(float(lat[-1]) - half, math.floor(float(lat[rows[-1]]) / 10 + 1e-6) * 10)
        keep = (lat <= hi_lat) & (lat >= lo_lat)
        disp, lat = disp[keep], lat[keep]
    h0, w0 = disp.shape[:2]
    k = scale or max(1.0, 1400.0 / w0)
    w, h = round(w0 * k), round(h0 * k)
    u = w / 1400.0  # type scale: sizes below are for a 1400 px wide map
    fs, ft, fsub = (max(10, round(x * u)) for x in (15, 30, 17))
    pad_x, top, bottom = round(70 * u), round(118 * u), round(96 * u)
    sheet = Image.new("RGB", (w + 2 * pad_x, h + top + bottom), BG)
    sheet.paste(_to_pil(disp).resize((w, h), Image.Resampling.LANCZOS), (pad_x, top))
    over = Image.new("RGBA", sheet.size, (0, 0, 0, 0))
    g = ImageDraw.Draw(over)
    d = ImageDraw.Draw(sheet)
    left = bool(lon[0] > lon[-1])
    step = 360.0 / len(lon)
    half_row = float(lat[0] - lat[1]) / 2
    lat_top, lat_bot = float(lat[0]) + half_row, float(lat[-1]) - half_row

    def x_of(lv: float) -> float:
        return float(pad_x + (((360.0 - lv) % 360.0 if left else lv % 360.0) / step) * k)

    def y_of(la: float) -> float:
        return float(top + (lat_top - la) / (lat_top - lat_bot) * h)

    lon_step = _steps(w / 360.0, 34 * u, (10, 15, 30, 45, 90))
    lat_step = _steps(h / (lat_top - lat_bot), 26 * u, (10, 15, 20, 30))
    small = font(fs)
    for lv in range(0, 360, lon_step):
        x = x_of(lv)
        g.line([(x, top), (x, top + h)], fill=GRID, width=1)
        for y, anchor in ((top - 6 * u, "md"), (top + h + 6 * u, "ma")):
            _text(d, (x, y), _deg(lv), small, MUTED, anchor)
    la = math.ceil((lat_bot - 1e-6) / lat_step) * lat_step
    while la <= lat_top + 1e-6:
        y = y_of(la)
        if min(abs(la - lat_top), abs(la - lat_bot)) > 0.5:
            g.line([(pad_x, y), (pad_x + w, y)], fill=GRID, width=1)
        _text(d, (pad_x - 8 * u, y), _deg(la, True), small, MUTED, "rm")
        _text(d, (pad_x + w + 8 * u, y), _deg(la, True), small, MUTED, "lm")
        la += lat_step
    sheet = Image.alpha_composite(sheet.convert("RGBA"), over).convert("RGB")
    d = ImageDraw.Draw(sheet)
    d.rectangle([pad_x - 1, top - 1, pad_x + w, top + h], outline=EDGE, width=1)
    cx = sheet.width / 2
    _text(d, (cx, 22 * u), f"{facts.planet}  ·  map  ·  {facts.system_label}",
          font(ft, "Medium"), INK, "ma")  # fmt: skip
    _text(d, (cx, 62 * u), facts.summary(), font(fsub), MUTED, "ma")
    direction = "increasing to the left, as on the disc" if left else "increasing to the right"
    cap_y = top + h + 34 * u
    _text(d, (cx, cap_y), f"Longitudes in {facts.system_label}, {direction}",
          small, MUTED, "ma")  # fmt: skip
    _text(d, (cx, cap_y + 21 * u),
          "Planetographic latitudes  ·  equirectangular (plate carrée) projection",
          small, MUTED, "ma")  # fmt: skip
    _text(d, (sheet.width - pad_x, sheet.height - 14 * u), BRAND, font(max(9, round(12 * u))),
          (90, 98, 104), "rd")  # fmt: skip
    return _to_bgr(sheet)


def annotate_polar(
    disp: NDArray[np.uint8],
    planet: Any,
    pole: str,
    facts: MapFacts,
    edge_lat: float = 0.0,
    scale: float | None = None,
) -> NDArray[np.uint8]:
    """A polar view (8-bit BGR, the disc filling the square, from core.maps.polar_view) on a dark
    sheet: title, time span, "seen from above the north pole" / "below the south pole",
    latitude circles with their labels on the 180° meridian, meridians and longitude labels
    around the rim."""
    n0 = disp.shape[0]
    k = scale or max(1.0, 760.0 / n0)
    n = round(n0 * k)
    u = n / 760.0
    fs, ft, fsub = (max(10, round(x * u)) for x in (15, 22, 15))
    ring = round(46 * u)  # room for the longitude labels around the disc
    top = round(150 * u)
    side = ring + round(20 * u)
    sheet = Image.new("RGB", (n + 2 * side, n + top + ring + round(40 * u)), BG)
    ox, oy = side, top
    disc = Image.new("L", (n, n), 0)
    ImageDraw.Draw(disc).ellipse([0, 0, n - 1, n - 1], fill=255)
    sheet.paste(_to_pil(disp).resize((n, n), Image.Resampling.LANCZOS), (ox, oy), disc)
    over = Image.new("RGBA", sheet.size, (0, 0, 0, 0))
    g = ImageDraw.Draw(over)
    d = ImageDraw.Draw(sheet)
    c = (ox + (n - 1) / 2.0, oy + (n - 1) / 2.0)
    rad = (n - 1) / 2.0
    north = pole == "north"
    east_pos = PLANETS[planet].east_positive if planet is not None else True
    span = 90.0 - abs(edge_lat)

    def xy(lon_deg: float, lat_abs: float) -> tuple[float, float]:
        east_ccw = lon_deg if east_pos else -lon_deg
        ang = math.radians(east_ccw if north else -east_ccw)  # 0 = down, counter-clockwise
        r = (90.0 - lat_abs) / span * rad
        return c[0] + r * math.sin(ang), c[1] + r * math.cos(ang)

    small = font(fs)
    lat_step = 10 if span <= 90 else 15
    for la in range(90 - lat_step, int(abs(edge_lat)), -lat_step):
        r = (90.0 - la) / span * rad
        g.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], outline=GRID, width=1)
    lon_step = 10 if n >= 500 else 30
    for lv in range(0, 360, lon_step):
        x1, y1 = xy(lv, 90.0 if lv % 30 == 0 else 90.0 - lat_step)
        x2, y2 = xy(lv, abs(edge_lat))
        g.line([(x1, y1), (x2, y2)], fill=GRID, width=1)
    sheet = Image.alpha_composite(sheet.convert("RGBA"), over).convert("RGB")
    d = ImageDraw.Draw(sheet)
    d.ellipse([c[0] - rad, c[1] - rad, c[0] + rad, c[1] + rad], outline=EDGE, width=1)
    for lv in range(0, 360, lon_step):
        east_ccw = lv if east_pos else -lv
        ang = math.radians(east_ccw if north else -east_ccw)
        r = rad + 20 * u
        _text(d, (c[0] + r * math.sin(ang), c[1] + r * math.cos(ang)), _deg(lv), small, MUTED,
              "mm")  # fmt: skip
    sign = 1 if north else -1
    for la in range(90 - 2 * lat_step, int(abs(edge_lat)), -2 * lat_step):
        x, y = xy(180.0, la)
        d.text(
            (x + 4 * u, y),
            _deg(sign * la, True),
            font=font(max(9, round(12 * u))),
            fill=INK,
            anchor="lm",
            stroke_width=max(1, round(1.4 * u)),
            stroke_fill=(20, 22, 25),
        )
    seen = "Seen from above the north pole" if north else "Seen from below the south pole"
    head = f"{facts.planet}  ·  polar ({pole})  ·  {facts.system_label}"
    _text(d, (side - ring + 8 * u, 18 * u), head, font(ft, "Medium"), INK)
    _text(d, (side - ring + 8 * u, 52 * u), facts.summary(), font(fsub), MUTED)
    desc = f"{seen}  ·  planetographic latitudes  ·  azimuthal equidistant"
    _text(d, (side - ring + 8 * u, 74 * u), desc, font(fsub), MUTED)
    _text(d, (sheet.width - 14 * u, sheet.height - 12 * u), BRAND,
          font(max(9, round(12 * u))), (90, 98, 104), "rd")  # fmt: skip
    return _to_bgr(sheet)


def annotated_name(png: Path) -> Path:
    return png.with_name(png.name.removesuffix(".png") + "_annotated.png")


__all__ = [
    "MapFacts",
    "annotate_cylindrical",
    "annotate_polar",
    "annotated_name",
    "facts_from_log",
    "font",
]
