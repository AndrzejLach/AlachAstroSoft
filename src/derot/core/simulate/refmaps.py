"""Public reference maps, downloaded on request (docs/design/simulation.md, S6).

Nothing is bundled. One pinned catalogue (``refmaps.json`` beside this module) lists each map's URL,
SHA-256, size, epoch, the source's conventions, credit and licence. An entry can be downloaded only
once it is pinned: its terms read, its checksum and conventions checked (``pinned: true``). A
downloaded map is checked against the SHA-256, converted once to the project's map convention
(16-bit TIFF + ``.map.json``: planetographic latitude, -90..90, longitude increasing to the
left, the planet's own longitude numbers) and kept in
Application Support/AlachAstroSoft/ReferenceMaps/<planet>/, so ``load_map`` and the simulation
read it like any ``derot map`` output. The converted file's
SHA-256 is stored and checked before every use. Users can add their own equirectangular maps the
same way (``add_map``).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from derot.core.ephem.bodies import PLANETS, Planet
from derot.core.maps.build import MapOptions, PlanetMap, graphic_to_centric, map_grid

CATALOGUE = Path(__file__).with_name("refmaps.json")
DIR_NAME = "ReferenceMaps"
DEFAULT_RES_DEG = 0.1  # converted maps: 3600 x 1800 px, finer than any amateur disc needs
_CHUNK = 1 << 20

Arr = NDArray[np.float64]


@dataclass(frozen=True)
class SourceConvention:
    """How the source picture is laid out."""

    system: str  # longitude system of its numbers (e.g. "III")
    lon_positive: str  # "west" | "east": the sign convention of its longitude numbers
    lon_increasing: str  # "right" | "left": the way its longitudes grow across the picture
    lon_left_edge: float  # longitude at the left edge of the first column
    lat_type: str  # "planetographic" | "planetocentric"
    lat_top: float  # latitude at the top edge of the first row
    lat_bottom: float  # latitude at the bottom edge of the last row
    # True: the first and last pixel centres sit ON lon_left_edge / lat_top and on the far edges
    # (721 x 361 at 0.5 deg: 0..360 and 90..-90 inclusive; the last column repeats the first)
    centres_on_edges: bool = False
    # only these source latitudes are trusted (limb streaks at the edge of the seen hemisphere)
    lat_valid_min: float = -90.0
    lat_valid_max: float = 90.0


@dataclass(frozen=True)
class RefMapEntry:
    id: str
    planet: Planet
    title: str
    source: str
    page: str  # where the terms were read
    url: str
    credit: str
    licence: str
    pinned: bool = False
    sha256: str | None = None
    size: int | None = None
    epoch: str | None = None  # UTC of the observations (ISO)
    convention: SourceConvention | None = None
    notes: str = ""
    static: bool = False  # an undated composite (albedo map, illustration): no epoch

    def problems(self) -> list[str]:
        """Why this entry cannot be downloaded (empty: it can)."""
        out = []
        if not self.pinned:
            out.append("not pinned yet (terms, checksum and conventions not checked)")
        for name in ("sha256", "size", "epoch", "convention"):
            if name == "epoch" and self.static:
                continue
            if getattr(self, name) in (None, ""):
                out.append(f"no {name}")
        return out


def _entry(d: dict[str, Any]) -> RefMapEntry:
    conv = d.get("convention")
    return RefMapEntry(
        id=str(d["id"]),
        planet=Planet.parse(str(d["planet"])),
        title=str(d["title"]),
        source=str(d["source"]),
        page=str(d["page"]),
        url=str(d["url"]),
        credit=str(d["credit"]),
        licence=str(d["licence"]),
        pinned=bool(d.get("pinned", False)),
        sha256=d.get("sha256"),
        size=d.get("size"),
        epoch=d.get("epoch"),
        convention=SourceConvention(**conv) if conv else None,
        notes=str(d.get("notes", "")),
        static=bool(d.get("static", False)),
    )


def catalogue(path: Path | None = None) -> list[RefMapEntry]:
    data = json.loads((path or CATALOGUE).read_text())
    return [_entry(d) for d in data["maps"]]


def entries_for(planet: Planet, path: Path | None = None) -> list[RefMapEntry]:
    return [e for e in catalogue(path) if e.planet is planet]


def store_dir() -> Path:
    from derot.core.appdirs import support_dir

    return support_dir() / DIR_NAME


# -- conversion ---------------------------------------------------------------------------


def read_picture(path: Path) -> NDArray[np.float32]:
    """A map picture as float32 H x W (x 3): TIFF, PNG/JPEG or FITS (first image HDU)."""
    suffix = path.suffix.lower()
    if suffix in (".fits", ".fit", ".fts"):
        from astropy.io import fits

        with fits.open(path) as hdul:
            for h in hdul:
                if h.data is not None and np.ndim(h.data) >= 2:
                    a = np.asarray(h.data, np.float32)
                    break
            else:
                raise ValueError(f"{path.name}: no image in the FITS file")
        a = np.moveaxis(a, 0, -1) if a.ndim == 3 and a.shape[0] in (3, 4) else a
        a = a[::-1]  # FITS rows run bottom-up
    elif suffix in (".tif", ".tiff"):
        import tifffile

        a = np.asarray(tifffile.imread(path), np.float32)
        if a.ndim == 3 and a.shape[0] in (3, 4) and a.shape[2] not in (3, 4):
            a = np.moveaxis(a, 0, -1)  # planar (channels first)
    else:
        import cv2

        raw = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if raw is None:
            raise ValueError(f"{path.name}: not a picture")
        a = np.asarray(raw, np.float32)
        if a.ndim == 3:
            a = a[..., 2::-1] if a.shape[2] >= 3 else a[..., 0]
    if a.ndim == 3 and a.shape[2] == 4:
        a = a[..., :3]
    if a.ndim == 3 and a.shape[2] == 1:
        a = a[..., 0]
    return np.nan_to_num(a, nan=0.0, posinf=0.0, neginf=0.0)


def _planet_lon(lon: Arr, positive: str, planet: Planet) -> Arr:
    """Source longitude numbers -> the planet's own convention (east- or west-positive)."""
    east = PLANETS[planet].east_positive
    same = (positive == "east") == east
    out: Arr = np.asarray(lon if same else -lon, np.float64) % 360.0
    return out


def convert(
    picture: NDArray[Any], planet: Planet, conv: SourceConvention, res_deg: float = DEFAULT_RES_DEG
) -> PlanetMap:
    """Resample a source picture onto the project's map grid (bilinear, longitude wraps)."""
    src = np.asarray(picture, np.float32)
    h, w = src.shape[:2]
    lon_t, lat_t = map_grid(MapOptions(res_deg=res_deg, lat_limit=90.0, lon_increasing="left"))
    data = PLANETS[planet]
    k = data.polar_radius_km / data.equatorial_radius_km
    lat_src = graphic_to_centric(lat_t, k) if conv.lat_type == "planetocentric" else lat_t
    # target longitudes (planet convention) -> source longitude numbers
    east = data.east_positive
    same = (conv.lon_positive == "east") == east
    lon_src = (lon_t if same else -lon_t) % 360.0
    if conv.centres_on_edges:
        src = src[:, :-1]  # the last column repeats the first
        w -= 1
        rows = h - 1
        half = 0.0
    else:
        rows = h
        half = 0.5
    step = 360.0 / w * (1.0 if conv.lon_increasing == "right" else -1.0)
    x = ((lon_src - conv.lon_left_edge) / step - half) % w  # column; pixel centres at integers
    y = (conv.lat_top - lat_src) / (conv.lat_top - conv.lat_bottom) * rows - half
    inside = (lat_src <= min(max(conv.lat_top, conv.lat_bottom), conv.lat_valid_max)) & (
        lat_src >= max(min(conv.lat_top, conv.lat_bottom), conv.lat_valid_min)
    )
    xx, yy = np.meshgrid(x, y)
    x0 = np.floor(xx).astype(int)
    y0 = np.clip(np.floor(yy).astype(int), 0, h - 1)
    y1 = np.clip(y0 + 1, 0, h - 1)
    fx = (xx - x0).astype(np.float32)
    fy = np.clip(yy - np.floor(yy), 0, 1).astype(np.float32)
    x0w, x1w = x0 % w, (x0 + 1) % w
    if src.ndim == 3:
        fx, fy = fx[..., None], fy[..., None]
    top = src[y0, x0w] * (1 - fx) + src[y0, x1w] * fx
    bot = src[y1, x0w] * (1 - fx) + src[y1, x1w] * fx
    out = (top * (1 - fy) + bot * fy).astype(np.float32)
    row_ok = inside[:, None] * np.ones((1, len(lon_t)), bool)
    lum = out if out.ndim == 2 else out.max(axis=2)
    seen = row_ok & (lum > 0)
    out[~seen] = 0.0
    return PlanetMap(out, seen.astype(np.float32), lon_t, lat_t, conv.system, planet, {})


def planet_tint(planet: Planet) -> NDArray[np.float32] | None:
    """RGB gains (max 1) of the planet's colour, from its NASA true-colour palette (median
    brightness rank), for maps taken through one filter; None when there is no palette."""
    import cv2

    from derot.core.postprocess.palette import builtin_palettes

    pal = builtin_palettes().get(planet.value)
    if not pal:
        return None
    levels = pal["levels"]
    _, a, b = levels[len(levels) // 2]
    lab = np.array([[[50.0, a, b], [50.0, 0.0, 0.0]]], np.float32)
    rgb = cv2.cvtColor(lab, cv2.COLOR_Lab2RGB)[0]  # sRGB 0..1
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    g = lin[0] / max(float(lin[1].mean()), 1e-6)
    out: NDArray[np.float32] = (g / g.max()).astype(np.float32)
    return out


def loaded_fixups(m: PlanetMap) -> PlanetMap:
    """A downloaded reference map as the catalogue wants it now (maps converted before a fix need
    no new download): rows outside the trusted latitudes are blanked, and a map taken through one
    filter gets the planet's colour."""
    entry = next((e for e in catalogue() if e.id == m.log.get("refmap_id")), None)
    img = np.asarray(m.image, np.float32)
    cov = np.asarray(m.coverage, np.float32)
    if entry is not None and entry.convention is not None:
        lo, hi = entry.convention.lat_valid_min, entry.convention.lat_valid_max
        bad = (np.asarray(m.lat) < lo) | (np.asarray(m.lat) > hi)
        if bad.any():
            img = img.copy()
            img[bad] = 0.0
            cov = cov.copy()
            cov[bad] = 0.0
    if entry is not None and (img.ndim == 2 or (img.ndim == 3 and img.shape[2] == 1)):
        tint = planet_tint(m.planet)
        if tint is not None:
            grey = img if img.ndim == 2 else img[..., 0]
            img = (grey[..., None] * tint[None, None, :]).astype(np.float32)
            m.log = {**m.log, "tinted": [round(float(t), 4) for t in tint]}
    m.image, m.coverage = img, cov
    return m


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(_CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def write_converted(m: PlanetMap, folder: Path, stem: str, log: dict[str, Any]) -> Path:
    """16-bit TIFF + .map.json (white = the seen 99.9th percentile)."""
    import tifffile

    folder.mkdir(parents=True, exist_ok=True)
    seen = m.coverage > 0
    vals = m.image[seen] if seen.any() else m.image.ravel()
    top = float(np.percentile(vals, 99.9)) if vals.size else 1.0
    scale = 65535.0 / max(top, 1e-12)
    img = np.clip(np.round(m.image * scale), 0, 65535).astype(np.uint16)
    img[~seen] = 0
    tif = folder / f"{stem}_map_{m.system}.tif"
    tifffile.imwrite(tif, img, photometric="rgb" if img.ndim == 3 else "minisblack")
    full = {
        "planet": m.planet.value,
        "system": m.system,
        "lon_increasing": "left",
        "res_deg": 360.0 / img.shape[1],
        "reference": True,
        **log,
        "converted_sha256": _sha256(tif),
    }
    js = tif.with_name(tif.name.removesuffix(".tif") + ".map.json")
    js.write_text(json.dumps(full, indent=1))
    return tif


# -- download -----------------------------------------------------------------------------

Opener = Callable[[str], Any]


def _default_opener(url: str) -> Any:
    import urllib.request

    from derot.core.ephem.kernels import _ssl_context

    req = urllib.request.Request(url, headers={"User-Agent": "derot-refmaps"})
    return urllib.request.urlopen(req, timeout=60, context=_ssl_context())


def fetch(
    entry: RefMapEntry,
    dest: Path | None = None,
    progress: Callable[[str, float | None], None] | None = None,
    opener: Opener | None = None,
    res_deg: float = DEFAULT_RES_DEG,
) -> Path:
    """Download, check (size, SHA-256), convert and store one catalogue map; returns its TIFF.
    A wrong checksum or size keeps nothing. ValueError with the reason."""
    bad = entry.problems()
    if bad:
        raise ValueError(f"{entry.id}: cannot be downloaded: {'; '.join(bad)}")
    assert entry.convention is not None and entry.size is not None
    folder = (dest or store_dir()) / entry.planet.value
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".refmap-", suffix=Path(entry.url).suffix, dir=folder)
    tmp = Path(tmp_name)
    try:
        h = hashlib.sha256()
        got = 0
        with os.fdopen(fd, "wb") as out, (opener or _default_opener)(entry.url) as resp:
            while True:
                block = resp.read(_CHUNK)
                if not block:
                    break
                got += len(block)
                if got > entry.size:
                    raise ValueError(f"{entry.id}: larger than the catalogue's {entry.size} bytes")
                h.update(block)
                out.write(block)
                if progress:
                    mb = f"{got / 1e6:.1f} of {entry.size / 1e6:.1f} MB"
                    progress(f"{entry.title}: {mb}", got / entry.size)
        if got != entry.size:
            raise ValueError(f"{entry.id}: {got} bytes, the catalogue says {entry.size}")
        if h.hexdigest() != entry.sha256:
            raise ValueError(f"{entry.id}: SHA-256 does not match the catalogue: nothing kept")
        if progress:
            progress(f"{entry.title}: converting", None)
        m = convert(read_picture(tmp), entry.planet, entry.convention, res_deg)
        log = {
            "mid_time": entry.epoch,
            "kind": "reference",
            "refmap_id": entry.id,
            "title": entry.title,
            "source": entry.source,
            "url": entry.url,
            "sha256": entry.sha256,
            "credit": entry.credit,
            "licence": entry.licence,
            "source_convention": asdict(entry.convention),
        }
        return write_converted(m, folder, entry.id, log)
    finally:
        tmp.unlink(missing_ok=True)


def add_map(
    picture: Path,
    planet: Planet,
    conv: SourceConvention,
    epoch: str | None,
    title: str | None = None,
    dest: Path | None = None,
    res_deg: float = DEFAULT_RES_DEG,
) -> Path:
    """A user's own equirectangular map, converted and stored like the catalogue's."""
    picture = Path(picture)
    stem = "user-" + "".join(c if c.isalnum() or c in "-_" else "_" for c in picture.stem)[:60]
    m = convert(read_picture(picture), planet, conv, res_deg)
    log = {
        "mid_time": epoch,
        "kind": "user",
        "refmap_id": stem,
        "title": title or picture.name,
        "source": "added by the user",
        "url": str(picture),
        "sha256": _sha256(picture),
        "credit": "",
        "licence": "",
        "source_convention": asdict(conv),
    }
    return write_converted(m, (dest or store_dir()) / planet.value, stem, log)


@dataclass(frozen=True)
class Installed:
    tif: Path
    log: dict[str, Any]
    ok: bool  # converted file matches its stored checksum


def installed(planet: Planet | None = None, dest: Path | None = None) -> list[Installed]:
    """Converted maps on disk (reference and the user's), each checked against its checksum."""
    root = dest or store_dir()
    out: list[Installed] = []
    dirs = [root / planet.value] if planet else sorted(p for p in root.glob("*") if p.is_dir())
    for d in dirs:
        for tif in sorted(d.glob("*_map_*.tif")):
            js = tif.with_name(tif.name.removesuffix(".tif") + ".map.json")
            try:
                log = json.loads(js.read_text())
            except (OSError, ValueError):
                continue
            out.append(Installed(tif, log, log.get("converted_sha256") == _sha256(tif)))
    return out


def remove(what: str, dest: Path | None = None) -> list[Path]:
    """Remove a converted map by its id (or every map of a planet, or "all")."""
    root = dest or store_dir()
    gone: list[Path] = []
    if what == "all":
        if root.exists():
            gone = sorted(root.rglob("*_map_*"))
            shutil.rmtree(root)
        return gone
    for it in installed(None, root):
        if what in (it.log.get("refmap_id"), it.log.get("planet")):
            for f in it.tif.parent.glob(it.tif.name.removesuffix(".tif") + "*"):
                f.unlink()
                gone.append(f)
    return gone


def epoch_days(log: dict[str, Any], when: Any) -> float | None:
    """Days from a map's epoch to ``when`` (astropy Time)."""
    from astropy.time import Time

    mid = log.get("mid_time")
    if not mid:
        return None
    d = float((when - Time(mid, scale="utc")).to_value("day"))
    return d if math.isfinite(d) else None


__all__ = [
    "CATALOGUE",
    "Installed",
    "RefMapEntry",
    "SourceConvention",
    "add_map",
    "catalogue",
    "convert",
    "entries_for",
    "epoch_days",
    "fetch",
    "installed",
    "read_picture",
    "remove",
    "store_dir",
    "write_converted",
]
