"""Assemble the static web page (docs/design/ephemeris-web.md): page files from ``web/``, ephemeris
packs per planet and year, downscaled reference-map textures with their credits, and a manifest.
Also writes the golden values the browser code is tested against (``derot web golden``)."""

from __future__ import annotations

import hashlib
import json
import shutil
import warnings
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.ephem.bodies import Planet
from derot.web.packs import EVENT_PLANETS, MOON_PLANETS, PACK_VERSION, build_pack, year_bounds

PLANET_ORDER = [
    Planet.MERCURY, Planet.VENUS, Planet.MARS, Planet.JUPITER,
    Planet.SATURN, Planet.URANUS, Planet.NEPTUNE,
]  # fmt: skip

# System II longitude of the GRS in a reference map, where it was checked (refmaps.json notes).
TEXTURE_GRS_II = {"opal-jupiter-2025a": 80.0}
TEXTURE_SIZE = (2048, 1024)


def web_source() -> Path:
    """The page's own files (repository ``web/``)."""
    return Path(__file__).resolve().parents[3] / "web"


def _pack_job(args: tuple[str, int, str]) -> str:
    name, year, out = args
    planet = Planet.parse(name)
    a, b = year_bounds(year)
    build_pack(planet, a, b, Path(out), f"{planet.value}-{year}")
    return f"{name} {year}"


def build_packs(
    planets: list[Planet],
    years: list[int],
    data_dir: Path,
    workers: int = 4,
    progress: Callable[[str], None] | None = None,
) -> None:
    jobs = [(p.value, y, str(data_dir)) for p in planets for y in years]
    if workers <= 1:
        for j in jobs:
            done = _pack_job(j)
            if progress:
                progress(done)
        return
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for done in ex.map(_pack_job, jobs):
            if progress:
                progress(done)


# Ice giants: OPAL's filters are not true colour (Uranus is one green filter, Neptune came out
# green), so their mean colour is set to the planet's usual look; the map's detail is kept.
TINT = {"uranus": (0.72, 0.90, 0.95), "neptune": (0.45, 0.62, 1.0), "saturn": (1.0, 0.86, 0.62)}
# Share of the map's own colour (difference from grey) kept around the tint. OPAL Saturn 2026a is
# green and each band has its own hue (rainbow stripes): only a trace is kept, the brightness
# detail stays whole. Planets not listed keep all of it.
CHROMA_KEEP = {"saturn": 0.25}
# Highlights above this share of white are compressed (soft shoulder), so the brightest band
# (Saturn's equatorial zone, clipped at the 99.5th percentile) keeps its detail and does not glare.
KNEE = {"saturn": 0.62}
LOW_CONTRAST = 0.25  # (p99.5 - p0.5) / p99.5 of the seen brightness below this: stretch


EDGE_TRIM_DEG = 3.0  # the last imaged rows next to an unimaged cap are limb streaks
EDGE_FEATHER_DEG = 10.0  # imaged rows fade into the fill over this


def _fill_unseen(img: NDArray[np.float32], seen: NDArray[np.bool_]) -> NDArray[np.float32]:
    """Fill what the map never saw, without a visible edge. Rows partly seen: unseen cells take
    the row's mean. Rows never seen (a polar cap, e.g. Neptune north of +40 in OPAL): the imaged
    rows next to them lose their outer EDGE_TRIM_DEG (limb streaks), the cap takes the mean colour
    of the imaged band next to it, and the imaged rows fade into that colour over
    EDGE_FEATHER_DEG, so the disc shows neither a black cap nor a cut."""
    out = img.copy()
    n = img.shape[0]
    res = 180.0 / n
    any_seen = seen.any(axis=1)
    for r in np.nonzero(any_seen)[0]:
        out[r][~seen[r]] = img[r][seen[r]].mean(axis=0)
    trim, feather = round(EDGE_TRIM_DEG / res), max(1, round(EDGE_FEATHER_DEG / res))
    idx = np.arange(n)
    bad = np.nonzero(~any_seen)[0]
    if not bad.size or bad.size == n:
        return out
    dist = np.min(np.abs(idx[:, None] - bad[None, :]), axis=1)  # rows to the nearest unseen row
    good = dist > trim
    row_mean = out.mean(axis=1)  # (n, C)
    fill = np.empty_like(row_mean)
    g = np.nonzero(good)[0]
    for row in range(n):  # mean colour of the imaged band beside the nearest edge
        edge = int(g[np.argmin(np.abs(g - row))])
        up = edge >= row
        side = np.arange(edge, edge + (feather if up else -feather), 1 if up else -1)
        side = side[(side >= 0) & (side < n)]
        side = side[good[side]]
        fill[row] = row_mean[side].mean(axis=0)
    w = np.clip((dist - trim) / feather, 0.0, 1.0)[:, None, None].astype(np.float32)
    w[~good] = 0.0
    res_img: NDArray[np.float32] = (w * out + (1.0 - w) * fill[:, None, :]).astype(np.float32)
    return res_img


def texture_levels(
    img: NDArray[np.float32],
    seen: NDArray[np.bool_],
    tint: tuple[float, float, float] | None,
    chroma: float = 1.0,
    knee: float | None = None,
) -> NDArray[np.float32]:
    """A reference map as a 0..1 RGB picture for the page: the map's own colours (no grey-world
    balance: these are already true-colour pictures, and the balance turned Neptune grey and
    lifted Mars' white point to its blue polar cap), white at the 99.5th percentile of the seen
    brightness; nearly flat maps (Uranus, Neptune) stretched to 0.45..0.85
    so their bands show and the bright disc centre does not burn out."""
    if img.ndim == 2:
        img = np.repeat(img[:, :, None], 3, axis=2)
    if chroma < 1.0:  # pull each pixel towards its own grey, keeping its brightness
        lum0 = img @ np.asarray([0.2126, 0.7152, 0.0722], np.float32)
        img = (lum0[:, :, None] + chroma * (img - lum0[:, :, None])).astype(np.float32)
    if tint is not None:
        mean = img[seen].mean(axis=0)
        t = np.asarray(tint, np.float32)
        img = img * (t / t.max() * mean.max() / np.maximum(mean, 1e-6)).astype(np.float32)
    img = _fill_unseen(img.astype(np.float32), seen)
    lum = img @ np.asarray([0.2126, 0.7152, 0.0722], np.float32)
    lo, hi = (float(v) for v in np.percentile(lum[seen], [0.5, 99.5]))
    if hi > 0 and (hi - lo) / hi < LOW_CONTRAST:
        v = 0.45 + 0.4 * np.clip((lum - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
        out = img * (v / np.maximum(lum, 1e-6))[:, :, None]
    else:
        out = img / max(hi, 1e-6)
    if knee is not None:  # brightness above the knee eased into the remaining room (1.25 -> ~0.92)
        v = out @ np.asarray([0.2126, 0.7152, 0.0722], np.float32)
        room = 1.0 - knee
        soft = np.where(v > knee, knee + room * 0.85 * (1.0 - np.exp(-(v - knee) / room)), v)
        out = out * (soft / np.maximum(v, 1e-6))[:, :, None]
    res: NDArray[np.float32] = np.clip(out, 0.0, 1.0).astype(np.float32)
    return res


def export_textures(planets: list[Planet], maps_dir: Path) -> dict[str, Any]:
    """Reference maps installed in Application Support, downscaled to JPEG with their credits.
    Jupiter's map also gets its System III -> II offset and GRS longitude, so the page can put the
    map's GRS where the GRS setting says it is now."""
    import cv2

    from derot.core.ephem.geometry import planet_geometry
    from derot.core.maps.globe import load_map
    from derot.core.simulate.refmaps import installed

    out: dict[str, Any] = {}
    maps_dir.mkdir(parents=True, exist_ok=True)
    for planet in planets:
        found = installed(planet)
        if not found:
            continue
        inst = found[0]
        m = load_map(inst.tif)
        img = texture_levels(
            m.image,
            m.seen,
            TINT.get(planet.value),
            CHROMA_KEEP.get(planet.value, 1.0),
            KNEE.get(planet.value),
        )
        small = cv2.resize(img, TEXTURE_SIZE, interpolation=cv2.INTER_AREA)
        bgr = (small[:, :, ::-1] * 255.0 + 0.5).astype(np.uint8)
        name = f"{planet.value}.jpg"
        cv2.imwrite(
            str(maps_dir / name),
            bgr,
            [cv2.IMWRITE_JPEG_QUALITY, 82, cv2.IMWRITE_JPEG_PROGRESSIVE, 1],
        )
        log = m.log
        meta: dict[str, Any] = {
            "file": f"maps/{name}",
            "system": m.system,
            "lon_increasing": log.get("lon_increasing", "left"),
            "title": log.get("title", ""),
            "credit": log.get("credit", ""),
            "licence": log.get("licence", ""),
            "changes": "reprojected, levels adjusted, gaps filled and downscaled"
            + ("; mean colour set to the planet's usual look" if planet.value in TINT else "")
            + ("; band colours toned down" if planet.value in CHROMA_KEEP else ""),
        }
        ref_id = str(log.get("refmap_id", ""))
        if planet is Planet.JUPITER and ref_id in TEXTURE_GRS_II and log.get("mid_time"):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                g = planet_geometry(planet, Time(str(log["mid_time"]), scale="utc"))
            meta["to_ii_offset"] = (g.cm_deg["II"] - g.cm_deg[m.system]) % 360.0
            meta["grs_lon_ii"] = TEXTURE_GRS_II[ref_id]
        out[planet.value] = meta
    return out


def grs_default() -> dict[str, Any] | None:
    from derot.core.ephem.events import grs_from_config

    try:
        g = grs_from_config()
    except Exception:  # no GRS configured: the page asks the visitor
        return None
    return {
        "lon_ii": g.lon_ii_deg,
        "epoch_jd": g.epoch_jd_utc,
        "drift_deg_per_month": g.drift_deg_per_month,
        "source": g.source,
        "checked_jd": _checked_jd(),
    }


def _checked_jd() -> float | None:
    """When the GRS value was last compared with its source (config ``grs_checked``), as a JD."""
    from datetime import date

    from derot.core.config import grs_settings

    try:
        d = date.fromisoformat(grs_settings()["grs_checked"])
    except (KeyError, ValueError):
        return None
    return float(d.toordinal() + 1721424.5)


def observing_defaults() -> dict[str, Any]:
    from derot.core.config import OBSERVING_DEFAULTS, TWILIGHT_PLANETS

    return {
        "sun_limit_deg": float(OBSERVING_DEFAULTS["sun_limit_deg"]),
        "min_altitude_deg": float(OBSERVING_DEFAULTS["min_altitude_deg"]),
        "twilight_planets": sorted(TWILIGHT_PLANETS),
    }


# Code files whose URLs carry ?v=<hash of the code>, so a new build reaches every browser at once
# (the server caches .js/.css for a week); the service worker's cache is renamed with it, dropping
# the old copies.
VERSIONED = ("css/tonight.css", "js/app.js", "js/ephem.js", "js/constellations.js", "js/stars.js")


def stamp_versions(out: Path) -> str:
    """Add ``?v=<hash>`` to the code URLs in the copied page, its import and the service worker."""
    h = hashlib.sha256()
    for rel in (*VERSIONED, "index.html", "sw.js"):
        f = out / rel
        if f.exists():
            h.update(f.read_bytes())
    v = h.hexdigest()[:10]
    page = out / "index.html"
    text = page.read_text()
    for rel in ("css/tonight.css", "js/app.js", "js/constellations.js"):
        text = text.replace(f'"{rel}"', f'"{rel}?v={v}"')
    page.write_text(text)
    app = out / "js" / "app.js"
    text = app.read_text()
    text = text.replace("from './ephem.js'", f"from './ephem.js?v={v}'")
    text = text.replace("'js/stars.js'", f"'js/stars.js?v={v}'")
    app.write_text(text)
    sw = out / "sw.js"
    if sw.exists():
        text = sw.read_text().replace("'alachplanets-v1'", f"'alachplanets-{v}'")
        for rel in VERSIONED:
            text = text.replace(f"'{rel}'", f"'{rel}?v={v}'")
        sw.write_text(text)
    return v


def build_site(
    out: Path,
    planets: list[Planet],
    years: list[int],
    workers: int = 4,
    packs: bool = True,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Copy the page, build packs and textures, write ``data/manifest.json``."""
    src = web_source()
    out.mkdir(parents=True, exist_ok=True)
    for f in src.rglob("*"):
        rel = f.relative_to(src)
        if f.is_dir() or rel.parts[0] in ("tests", "node_modules") or f.name == "package.json":
            continue
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
    stamp_versions(out)
    # fonts: web/fonts holds Geist as WOFF2 (from src/derot/resources/fonts, fonttools) + OFL.txt
    data = out / "data"
    if packs:
        build_packs(planets, years, data, workers, progress)
    textures = export_textures(planets, out / "maps")
    have = sorted(p.stem for p in data.glob("*.json") if p.stem != "manifest")
    manifest = {
        "version": PACK_VERSION,
        "built": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "planets": [p.value for p in PLANET_ORDER if p in planets],
        "moon_planets": [p.value for p in MOON_PLANETS],
        "packs": have,
        "grs": grs_default(),
        "observing": observing_defaults(),
        "textures": textures,
    }
    (data / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return out


# -- golden values for the browser tests ----------------------------------------------------------

GOLDEN_CASES = [
    ("jupiter", "2026-01-18"),
    ("saturn", "2026-11-08"),
    ("venus", "2026-05-09"),
]
GOLDEN_SITES = [(52.0, 20.0, 0.0), (-33.9, 18.4, 0.0), (35.0, -106.0, 1600.0)]
GOLDEN_GRS = {"lon_ii": 80.0, "epoch_jd": 2461040.5, "drift_deg_per_month": 1.5}


def _iso(jd: float | None) -> float | None:
    return None if jd is None else round(float(jd), 7)


def golden(out_dir: Path) -> Path:
    """Short packs around each golden night and the core's answers for them (tests/data/web)."""
    from derot.core.ephem.events import (
        GrsSetting,
        double_shadows,
        grs_transits,
        moon_events,
        moon_offsets,
    )
    from derot.core.ephem.geometry import Site, planet_geometry
    from derot.core.ephem.night import night_plan
    from derot.core.ephem.sky import SUN, altaz
    from derot.web.packs import moon_depth

    packs_dir = out_dir / "packs"
    cases: list[dict[str, Any]] = []
    for name, night in GOLDEN_CASES:
        planet = Planet.parse(name)
        d = date.fromisoformat(night)
        start = float(Time(f"{night}T00:00:00", scale="utc").jd) - 1.0
        end = start + 4.0
        stem = f"{name}-{night}"
        build_pack(planet, start, end, packs_dir, stem)
        rng = np.random.default_rng(7)
        times = np.sort(rng.uniform(start + 0.5, end - 0.5, 12))
        geom = []
        for jd in times:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                g = planet_geometry(planet, Time(float(jd), format="jd", scale="utc"))
            row: dict[str, Any] = {
                "jd": float(jd),
                "ra": g.ra_deg,
                "dec": g.dec_deg,
                "eqd": g.eq_diameter_arcsec,
                "P": g.pole_pa_deg,
                "De": g.de_graphic_deg,
                "phase": g.phase_angle_deg,
                "cm": dict(g.cm_deg),
            }
            if planet in MOON_PLANETS:
                arr = np.array([jd])
                offs = moon_offsets(planet, arr)
                dz = moon_depth(planet, arr)
                row["moons"] = {
                    m: [float(o["x"][0]), float(o["y"][0]), float(dz[m][0])]
                    for m, o in offs.items()
                    if m in dz
                }
            geom.append(row)
        sites = []
        for lat, lon, elev in GOLDEN_SITES:
            site = Site(lat, lon, elev)
            p = night_plan(planet, d, site, sun_limit_deg=-12.0, min_alt_deg=20.0)
            jd = np.linspace(p.start_jd, p.end_jd, 9)
            alt, az = altaz(planet, jd, site)
            salt = altaz(SUN, jd, site)[0]
            sites.append(
                {
                    "site": [lat, lon, elev],
                    "start": p.start_jd,
                    "end": p.end_jd,
                    "sunset": _iso(p.sunset_jd),
                    "sunrise": _iso(p.sunrise_jd),
                    "twilight": {k: [_iso(v[0]), _iso(v[1])] for k, v in p.twilight.items()},
                    "rise": _iso(p.planet_rise_jd),
                    "transit": _iso(p.planet_transit_jd),
                    "set": _iso(p.planet_set_jd),
                    "max_alt": p.max_alt_deg,
                    "observable": [[i.start_jd, i.end_jd] for i in p.observable],
                    "samples": {
                        "jd": jd.tolist(),
                        "alt": alt.tolist(),
                        "az": az.tolist(),
                        "sun_alt": salt.tolist(),
                    },
                }
            )
        case: dict[str, Any] = {"planet": name, "night": night, "pack": stem, "geometry": geom,
                                "sites": sites}  # fmt: skip
        if planet in EVENT_PLANETS:
            evs = moon_events(planet, start, end)
            evs = evs + double_shadows(evs)
            case["events"] = sorted(
                [[e.kind.value, list(e.moons), e.start.jd_utc, e.end.jd_utc] for e in evs
                 if start <= e.start.jd_utc < end],
                key=lambda r: (r[2], r[0]),
            )  # fmt: skip
        if planet is Planet.JUPITER:
            gs = GrsSetting(
                GOLDEN_GRS["lon_ii"], GOLDEN_GRS["epoch_jd"], GOLDEN_GRS["drift_deg_per_month"]
            )
            case["grs"] = {
                **GOLDEN_GRS,
                "transits": [e.start.jd_utc for e in grs_transits(gs, start + 0.5, end - 0.5)],
                "range": [start + 0.5, end - 0.5],
            }
        cases.append(case)
    path = out_dir / "golden.json"
    path.write_text(json.dumps({"cases": cases}, indent=1))
    return path


__all__ = ["PLANET_ORDER", "build_packs", "build_site", "export_textures", "golden", "web_source"]
