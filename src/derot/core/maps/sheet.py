"""Annotated map pictures: the cylindrical map and the polar views on a dark sheet with a header,
a coordinate grid, degree labels, a key of the belts and zones (cylindrical map) and a footer
(``<map>_annotated.png``, ``<map>_north_annotated.png``, ``<map>_south_annotated.png``), beside
the plain PNGs that the globe and processing use.

Look (owner, 2026-12-07, after the mockups in out/compare/annotated-v2):
- header in one size: the planet in the app's accent, then kind and longitude system; a facts
  line below (time span, nights, stacks, longitude coverage, processed);
- unseen parts fade into the sheet instead of a grey block;
- the grid is antialiased (drawn at up to 4x and scaled down) and takes its colour from the
  picture under it, like a printed atlas: dark on bright cloud, light on dark ground. Main lines
  (where the labels are: every 30 deg of longitude, 20 deg of latitude) are solid, sub lines
  every 5 deg fainter and dashed; the equator is in the accent;
- labels outside the map only: longitudes every 30 deg with ticks every 10 deg, latitudes every
  20 deg; the polar views carry no numbers on the planet;
- the cylindrical map's right margin names the belts and zones found on it (core/maps/features.py);
- footer: projection and system, and the brand ("Alach" white, "AstroSoft" in the accent).

Text is drawn with Pillow in the app's Geist font (SIL OFL, src/derot/resources/fonts). The grid
follows the map's conventions: longitudes in its system increasing to the left like the disc (or
to the right), planetographic latitudes, polar views seen from above / below the pole with
longitude 0 at the bottom (core/maps/build.py polar_view).
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from derot.core.ephem.bodies import PLANETS

FONTS = Path(__file__).resolve().parents[2] / "resources" / "fonts"
BG = (13, 15, 18)
INK = (231, 234, 236)
MUTED = (147, 160, 168)
FAINT = (92, 100, 108)
TICK = (120, 130, 138)
EDGE = (120, 130, 138)
ACCENT = (255, 122, 89)  # the app's accent, "Mars rust" #FF7A59
GRID_DARK = (16, 18, 22)  # grid ink on bright ground
GRID_LIGHT = (236, 240, 242)  # grid ink on dark ground
MAIN_ALPHA = (120, 95)  # main lines: alpha on bright ground, on dark ground
SUB_ALPHA = (70, 55)  # sub lines
EQUATOR = (*ACCENT, 200)
BRAND = "AlachAstroSoft"
DASH = "\u2013"
NIGHT_GAP_H = 8.0  # stacks further apart than this belong to different nights
SUB_STEP = 5  # degrees between sub grid lines


@cache
def font(size: int, weight: str = "Regular") -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"Geist-{weight}.ttf"), size)


@dataclass
class MapFacts:
    """What the header says: planet, longitude system, time span, nights and stack count."""

    planet: str
    system: str
    first: str = ""  # UT "YYYY-MM-DD HH:MM"
    last: str = ""
    images: int = 0
    covered_pct: float | None = None
    processed: bool = False
    nights: int = 1

    @property
    def system_label(self) -> str:
        if self.system == "IAU":
            return "IAU system"
        if self.system == "Clouds":
            return "cloud-top system (4-day rotation)"
        return f"System {self.system}"

    def span(self) -> str:
        """``8 Mar 2026, 20:02-20:31 UT``, ``4 Mar - 9 Mar 2026`` (en dashes), else in full."""
        if not self.first:
            return ""
        a = datetime.fromisoformat(self.first)
        b = datetime.fromisoformat(self.last or self.first)
        day = f"{a.day} {a:%b %Y}"
        if a.date() == b.date():
            return f"{day}, {a:%H:%M} UT" if a == b else f"{day}, {a:%H:%M}{DASH}{b:%H:%M} UT"
        if a.year == b.year:
            return f"{a.day} {a:%b} {DASH} {b.day} {b:%b %Y}"
        return f"{day} {DASH} {b.day} {b:%b %Y}"

    def summary(self) -> str:
        parts = [self.span()]
        if self.nights > 1:
            parts.append(f"{self.nights} nights")
        if self.images:
            parts.append(f"{self.images} stack{'s' if self.images != 1 else ''}")
        if self.covered_pct is not None:
            parts.append(f"{self.covered_pct:.0f} % of longitudes")
        if self.processed:
            parts.append("processed")
        return "  ·  ".join(p for p in parts if p)


def facts_from_log(log: dict[str, Any], processed: bool = False) -> MapFacts:
    stamps = sorted(str(f.get("time", ""))[:19] for f in log.get("frames", []) if f.get("time"))
    times = [datetime.fromisoformat(s) for s in stamps]
    nights = 1 + sum(
        (b - a).total_seconds() > NIGHT_GAP_H * 3600 for a, b in itertools.pairwise(times)
    )
    cov = log.get("longitude_covered_pct")
    return MapFacts(
        planet=str(log.get("planet", "")).capitalize(),
        system=str(log.get("system", "")),
        first=f"{times[0]:%Y-%m-%d %H:%M}" if times else "",
        last=f"{times[-1]:%Y-%m-%d %H:%M}" if times else "",
        images=len(log.get("frames", [])),
        covered_pct=float(cov) if cov is not None else None,
        processed=processed or bool(log.get("processed")),
        nights=nights if times else 1,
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


def _fade(img: Image.Image, seen: NDArray[np.bool_] | None, px: float) -> Image.Image:
    """Unseen parts melt into the sheet instead of a grey block."""
    if seen is None:
        return img
    m = Image.fromarray((seen * 255).astype(np.uint8)).resize(img.size, Image.Resampling.BILINEAR)
    m = m.filter(ImageFilter.GaussianBlur(px))
    m = Image.fromarray(np.clip((np.asarray(m, float) - 40) * 255 / 215, 0, 255).astype(np.uint8))
    return Image.composite(img, Image.new("RGB", img.size, BG), m)


class Grid:
    """Grid lines drawn as masks at ``S`` times the size and scaled down (antialiased), then
    inked by the ground under them: dark on bright cloud, light on dark belts, sky and unseen
    parts. Kinds: "main" (solid), "sub" (dashed, fainter), "eq" (the equator, accent)."""

    def __init__(self, size: tuple[int, int], u: float) -> None:
        self.size = size
        px = size[0] * size[1]
        self.S = int(max(2, min(4, math.sqrt(3.2e7 / max(px, 1)))))  # memory stays bounded
        big = (size[0] * self.S, size[1] * self.S)
        self.masks = {k: Image.new("L", big, 0) for k in ("main", "sub", "eq")}
        self.draw = {k: ImageDraw.Draw(m) for k, m in self.masks.items()}
        self.dash = 2.5 * u

    def _p(self, pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [(x * self.S, y * self.S) for x, y in pts]

    def line(self, pts: list[tuple[float, float]], kind: str = "main", width: float = 1) -> None:
        if kind == "sub":
            self._dashed(pts[0], pts[1])
            return
        self.draw[kind].line(self._p(pts), fill=255, width=max(1, round(width * self.S)))

    def circle(self, c: tuple[float, float], r: float, kind: str = "main") -> None:
        box = [(c[0] - r) * self.S, (c[1] - r) * self.S, (c[0] + r) * self.S, (c[1] + r) * self.S]
        if kind != "sub":
            self.draw[kind].ellipse(box, outline=255, width=self.S)
            return
        on = math.degrees(self.dash / max(r, 1e-6))
        a, wd = 0.0, max(1, round(0.85 * self.S))
        while a < 360:
            self.draw["sub"].arc(box, a, min(a + on, 360), fill=255, width=wd)
            a += 2 * on

    def _dashed(self, p0: tuple[float, float], p1: tuple[float, float]) -> None:
        (x0, y0), (x1, y1) = p0, p1
        n = math.hypot(x1 - x0, y1 - y0)
        t, wd = 0.0, max(1, round(0.85 * self.S))
        while t < n:
            a, b = t / n, min(t + self.dash, n) / n
            seg = [
                (x0 + a * (x1 - x0), y0 + a * (y1 - y0)),
                (x0 + b * (x1 - x0), y0 + b * (y1 - y0)),
            ]
            self.draw["sub"].line(self._p(seg), fill=255, width=wd)
            t += 2 * self.dash

    def onto(self, sheet: Image.Image) -> Image.Image:
        cover = {
            k: np.asarray(m.resize(self.size, Image.Resampling.BOX), np.float32) / 255.0
            for k, m in self.masks.items()
        }
        rgb = np.asarray(sheet.convert("RGB"), np.float32)
        lum = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
        lum = cv2.GaussianBlur(lum, (0, 0), 2.0)  # the ground around a line, not the line
        t = np.clip((lum - 70.0) / 60.0, 0.0, 1.0)  # 0 = dark ground, 1 = bright ground
        ink = (1 - t[..., None]) * np.array(GRID_LIGHT, np.float32) + t[..., None] * np.array(
            GRID_DARK, np.float32
        )
        out = rgb
        for kind, (on_bright, on_dark) in (("sub", SUB_ALPHA), ("main", MAIN_ALPHA)):
            a = cover[kind] * ((1 - t) * on_dark + t * on_bright) / 255.0
            out = out * (1 - a[..., None]) + ink * a[..., None]
        a = cover["eq"] * EQUATOR[3] / 255.0
        out = out * (1 - a[..., None]) + np.array(EQUATOR[:3], np.float32) * a[..., None]
        return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8), "RGB")


def _spaced(text: str, fnt: ImageFont.FreeTypeFont, fill: tuple[int, ...],
            tracking: float) -> Image.Image:  # fmt: skip
    """Letter-spaced text on a transparent tile (small-capitals look for the band key)."""
    gaps = tracking * fnt.size
    widths = [fnt.getlength(c) for c in text]
    asc, desc = fnt.getmetrics()
    tile = Image.new("RGBA", (int(sum(widths) + gaps * (len(text) - 1)) + 4, asc + desc + 4))
    d = ImageDraw.Draw(tile)
    x = 2.0
    for c, cw in zip(text, widths, strict=True):
        d.text((x, 2), c, font=fnt, fill=fill)
        x += cw + gaps
    return tile


def _header(d: ImageDraw.ImageDraw, x: float, y: float, u: float, facts: MapFacts,
            kind: str) -> None:  # fmt: skip
    size = max(11, round(22 * u))
    name = font(size, "SemiBold")
    d.text((x, y), facts.planet, font=name, fill=ACCENT, anchor="ls")
    w = d.textlength(facts.planet, font=name)
    rest = f"  ·  {kind}  ·  {facts.system_label}"
    d.text((x + w, y), rest, font=font(size, "Medium"), fill=INK, anchor="ls")
    d.text((x, y + 28 * u), facts.summary(), font=font(max(9, round(16 * u))), fill=MUTED,
           anchor="ls")  # fmt: skip


def _footer(d: ImageDraw.ImageDraw, x0: float, x1: float, y: float, u: float,
            lines: list[str]) -> None:  # fmt: skip
    f = font(max(9, round(14 * u)))
    for i, s in enumerate(lines):
        d.text((x0, y + i * 20 * u), s, font=f, fill=FAINT, anchor="ls")
    fb = font(max(9, round(14 * u)), "Medium")  # the brand as on the app's page
    yb = y + (len(lines) - 1) * 20 * u
    d.text((x1, yb), "AstroSoft", font=fb, fill=ACCENT, anchor="rs")
    d.text((x1 - d.textlength("AstroSoft", font=fb), yb), "Alach", font=fb, fill=(255, 255, 255),
           anchor="rs")  # fmt: skip


def annotate_cylindrical(disp: NDArray[np.uint8], lon: NDArray[Any], lat: NDArray[Any],
                         facts: MapFacts, seen: NDArray[np.bool_] | None = None,
                         scale: float | None = None,
                         key: bool = True) -> NDArray[np.uint8]:  # fmt: skip
    """The cylindrical map (an 8-bit BGR picture without grid) on a dark sheet: header, grid,
    longitude labels above and below, latitude labels on the left, the belts and zones found
    on the map named on the right (``key``) and a footer. With ``seen``, the sheet is cropped
    to the seen latitudes (rounded out to 10 degrees) and unseen parts fade into the sheet."""
    from derot.core.maps.features import bands

    lat = np.asarray(lat, float)
    if seen is not None and seen.any():
        rows = np.flatnonzero(seen.mean(axis=1) > 0.02)
        rows = rows if rows.size else np.flatnonzero(seen.any(axis=1))
        half = abs(float(lat[0] - lat[1])) / 2
        hi_lat = min(float(lat[0]) + half, math.ceil(float(lat[rows[0]]) / 10 - 1e-6) * 10)
        lo_lat = max(float(lat[-1]) - half, math.floor(float(lat[rows[-1]]) / 10 + 1e-6) * 10)
        keep = (lat <= hi_lat) & (lat >= lo_lat)
        disp, lat, seen = disp[keep], lat[keep], seen[keep]
    h0, w0 = disp.shape[:2]
    k = scale or max(1.0, 1600.0 / w0)
    w, h = round(w0 * k), round(h0 * k)
    u = w / 1400.0  # type scale: sizes below are for a 1400 px wide map
    pad_l, pad_r, top, bottom = round(78 * u), round(78 * u), round(132 * u), round(104 * u)
    sheet = Image.new("RGB", (w + pad_l + pad_r, h + top + bottom), BG)
    pic = _to_pil(disp).resize((w, h), Image.Resampling.LANCZOS)
    sheet.paste(_fade(pic, seen, 5 * k), (pad_l, top))
    left = bool(lon[0] > lon[-1])
    step = 360.0 / len(lon)
    half_row = float(lat[0] - lat[1]) / 2
    lat_top, lat_bot = float(lat[0]) + half_row, float(lat[-1]) - half_row

    def x_of(lv: float) -> float:
        return float(pad_l + (((360.0 - lv) % 360.0 if left else lv % 360.0) / step) * k)

    def y_of(la: float) -> float:
        return float(top + (lat_top - la) / (lat_top - lat_bot) * h)

    grid = Grid(sheet.size, u)
    for lv in range(0, 360, SUB_STEP):
        x = x_of(lv)
        grid.line([(x, top), (x, top + h)], "sub" if lv % 30 else "main")
    lo, hi = math.ceil(lat_bot), math.floor(lat_top)
    for la in range(lo - lo % SUB_STEP, hi + 1, SUB_STEP):
        if not (lat_bot + 0.5 < la < lat_top - 0.5):
            continue
        y = y_of(la)
        kind = "eq" if la == 0 else ("sub" if la % 20 else "main")
        grid.line([(pad_l, y), (pad_l + w, y)], kind, max(1.0, u) if la == 0 else 1)
    sheet = grid.onto(sheet)
    d = ImageDraw.Draw(sheet)
    d.rectangle([pad_l - 1, top - 1, pad_l + w, top + h], outline=EDGE, width=1)
    small = font(max(9, round(15 * u)))
    for lv in range(0, 360, 10):
        x = x_of(lv)
        ln = (9 if lv % 30 == 0 else 5) * u
        d.line([(x, top - 1), (x, top - 1 - ln)], fill=TICK, width=1)
        d.line([(x, top + h), (x, top + h + ln)], fill=TICK, width=1)
        if lv % 30 == 0:
            d.text((x, top - 14 * u), _deg(lv), font=small, fill=MUTED, anchor="md")
            d.text((x, top + h + 14 * u), _deg(lv), font=small, fill=MUTED, anchor="ma")
    for la in range(lo - lo % 10, hi + 1, 10):
        if not (lat_bot - 1e-6 <= la <= lat_top + 1e-6):
            continue
        y = y_of(la)
        ln = (9 if la % 20 == 0 else 5) * u
        d.line([(pad_l - 1, y), (pad_l - 1 - ln, y)], fill=TICK, width=1)
        d.line([(pad_l + w, y), (pad_l + w + ln, y)], fill=TICK, width=1)
        if la % 20 == 0:
            d.text((pad_l - 14 * u, y), _deg(la, True), font=small,
                   fill=ACCENT if la == 0 else MUTED, anchor="rm")  # fmt: skip
    if key and seen is not None:
        rank = {"belt": 0, "region": 1, "zone": 2}
        placed: list[float] = []
        for b in sorted(bands(disp, seen, lat, facts.planet), key=lambda q: rank[q.kind]):
            y = y_of(b.lat)
            if not (top + 6 * u <= y <= top + h - 6 * u) or any(
                abs(y - q) < 15 * u for q in placed
            ):
                continue  # off the sheet or too close to a more important name
            placed.append(y)
            belt = b.kind == "belt"
            tile = _spaced(b.name, font(max(9, round(12 * u)), "SemiBold" if belt else "Medium"),
                           INK if belt else MUTED, 0.12)  # fmt: skip
            sheet.paste(tile, (round(pad_l + w + 14 * u), round(y - tile.height / 2)), tile)
        d = ImageDraw.Draw(sheet)
    _header(d, pad_l, 54 * u, u, facts, "cylindrical map")
    direction = "increasing to the left, as on the disc" if left else "increasing to the right"
    _footer(d, pad_l, pad_l + w, top + h + 62 * u, u, [
        f"Longitude: {facts.system_label}, {direction}",
        "Latitude: planetographic  ·  equirectangular projection",
    ])  # fmt: skip
    return _to_bgr(sheet)


def annotate_polar(
    disp: NDArray[np.uint8],
    planet: Any,
    pole: str,
    facts: MapFacts,
    edge_lat: float = 0.0,
    scale: float | None = None,
    seen: NDArray[np.bool_] | None = None,
) -> NDArray[np.uint8]:
    """A polar view (8-bit BGR, the disc filling the square, from maps.build.polar_view) on a dark
    sheet: header, latitude circles every 5 deg (solid every 20), meridians every 10 deg (solid
    every 30), longitude labels round the rim and a footer saying from where it is seen. No
    numbers on the planet. With ``seen``, unseen parts fade into the sheet."""
    n0 = disp.shape[0]
    yy, xx = np.mgrid[0:n0, 0:n0]
    inside = (xx - (n0 - 1) / 2) ** 2 + (yy - (n0 - 1) / 2) ** 2 <= ((n0 - 1) / 2) ** 2
    shown = inside if seen is None else (seen & inside)
    k = scale or max(1.0, 820.0 / n0)
    n = round(n0 * k)
    u = n / 760.0
    ring = round(52 * u)  # room for the longitude labels around the disc
    top = round(150 * u)
    side = ring + round(28 * u)
    sheet = Image.new("RGB", (n + 2 * side, n + top + ring + round(96 * u)), BG)
    ox, oy = side, top
    sheet.paste(
        _fade(_to_pil(disp).resize((n, n), Image.Resampling.LANCZOS), shown, 5 * k), (ox, oy)
    )
    c = (ox + (n - 1) / 2.0, oy + (n - 1) / 2.0)
    rad = (n - 1) / 2.0
    north = pole == "north"
    east_pos = PLANETS[planet].east_positive if planet is not None else True
    edge = abs(edge_lat)
    span = 90.0 - edge

    def xy(lon_deg: float, lat_abs: float, extra: float = 0.0) -> tuple[float, float]:
        east_ccw = lon_deg if east_pos else -lon_deg
        ang = math.radians(east_ccw if north else -east_ccw)  # 0 = down, counter-clockwise
        r = (90.0 - lat_abs) / span * rad + extra
        return c[0] + r * math.sin(ang), c[1] + r * math.cos(ang)

    grid = Grid(sheet.size, u)
    for la in range(SUB_STEP, 90, SUB_STEP):
        if la > edge + 0.5:
            grid.circle(c, (90.0 - la) / span * rad, "sub" if la % 20 else "main")
    for lv in range(0, 360, 10):
        if lv % 30:
            grid.line([xy(lv, 70.0), xy(lv, edge)], "sub")
        else:
            grid.line([xy(lv, 80.0 if lv % 90 else 90.0), xy(lv, edge)], "main")
    sheet = grid.onto(sheet)
    d = ImageDraw.Draw(sheet)
    d.ellipse([c[0] - rad, c[1] - rad, c[0] + rad, c[1] + rad], outline=EDGE, width=1)
    small = font(max(9, round(15 * u)))
    for lv in range(0, 360, 10):
        ln = (9 if lv % 30 == 0 else 5) * u
        d.line([xy(lv, edge, 1), xy(lv, edge, 1 + ln)], fill=TICK, width=1)
        if lv % 30 == 0:
            d.text(xy(lv, edge, 26 * u), _deg(lv), font=small, fill=MUTED, anchor="mm")
    hole = inside & ~shown
    r = max(3, n0 // 40)
    mid = n0 // 2
    if hole[mid - r : mid + r + 1, mid - 3 * r : mid + 3 * r + 1].all():
        d.text(c, "not seen", font=font(max(9, round(13 * u))), fill=FAINT, anchor="mm")
    x0 = side - ring + 10 * u
    _header(d, x0, 54 * u, u, facts, f"{pole} polar view")
    seen_from = "Seen from above the north pole" if north else "Seen from below the south pole"
    _footer(d, x0, sheet.width - x0, sheet.height - 52 * u, u, [
        f"{seen_from}  ·  longitude: {facts.system_label}",
        "Latitude circles every 5°, solid every 20° (planetographic)  ·  azimuthal equidistant",
    ])  # fmt: skip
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
