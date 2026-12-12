"""Which measurement describes an image, and which map its surface comes from."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from astropy.time import Time

from derot.core.ephem.bodies import Planet
from derot.core.measure.model import Measurement, load_sidecar, sidecar_path
from derot.core.simulate.options import SimOptions, TextureChoice


def measurement_for_image(path: Path) -> Measurement:
    """The measurement that describes ``path``: its own sidecar, the source of a processed
    image (``.process.json``), or its raw / sharpened twin's. ValueError with the reason."""
    path = Path(path)
    cands: list[Path] = [path]
    meta = path.with_name(path.name + ".process.json")
    if meta.exists():
        try:
            src = json.loads(meta.read_text()).get("source")
        except (OSError, ValueError):
            src = None
        if src:
            cands.append(path.with_name(str(src)))
    for c in list(cands):
        cands.extend(_twins(c))
    for c in cands:
        sc = sidecar_path(c)
        if sc.exists():
            m = load_sidecar(sc)
            _check_size(m, path)
            return m
    raise ValueError(f"{path.name} is not measured (measure it in the Measure tab)")


def _twins(path: Path) -> list[Path]:
    from derot.core.io.pairs import conv_suffix, pair_stacks

    folder = path.parent
    if not folder.is_dir():
        return []
    suffixes = {".tif", ".tiff", ".png", ".fit", ".fits"}
    found = sorted(f for f in folder.iterdir() if f.suffix.lower() in suffixes)
    if path not in found:
        return []
    for pr in pair_stacks(found, conv_suffix(folder)).pairs:
        if path in (pr.raw, pr.conv):
            return [p for p in (pr.measure_path, pr.raw, pr.conv) if p is not None and p != path]
    return []


def _check_size(m: Measurement, path: Path) -> None:
    from derot.core.io.pairs import image_dims

    want = tuple(m.image_size)
    if want == (0, 0) or not path.exists():
        return
    have = image_dims(path)
    if have is not None and tuple(have) != want:
        raise ValueError(
            f"{path.name} is {have[0]} x {have[1]} px but its measurement was made on "
            f"{want[0]} x {want[1]} px (cropped or resized?): measure it again"
        )


@dataclass
class MapCandidate:
    path: Path  # the original map .tif
    kind: str  # night | combined | reference | user
    gap_days: float | None  # map mid time - image time
    system: str
    processed: Path | None  # its newest processed version


def map_candidates(image: Path, meas: Measurement) -> list[MapCandidate]:
    """Every map of the image's planet near it (its folder's maps/, maps/<night>/ and
    combined/*/maps/, and those of up to 3 parent folders), nearest in time first; then the
    downloaded reference maps (and the user's added maps) of the planet, nearest in time first."""
    from derot.core.postprocess.mapmode import newest_processed

    out: list[MapCandidate] = []
    seen: set[Path] = set()
    folder = Path(image).parent
    for d in [folder, *list(folder.parents)[:3]]:
        for kind, maps_dir in [("night", d / "maps")] + [
            ("combined", c / "maps") for c in sorted(d.glob("combined/*")) if c.is_dir()
        ]:
            if not maps_dir.is_dir():
                continue
            for tif in sorted([*maps_dir.glob("*_map_*.tif"), *maps_dir.glob("*/*_map_*.tif")]):
                log = _map_log(tif)
                if tif in seen or log is None:
                    continue
                if Planet.parse(str(log.get("planet"))) is not meas.target:
                    continue
                seen.add(tif)
                mid = log.get("mid_time")
                gap = (Time(mid, scale="utc") - meas.time).to_value("day") if mid else None
                gap = None if gap is None else float(-gap)
                out.append(
                    MapCandidate(tif, kind, gap, str(log.get("system", "")), newest_processed(tif))
                )
    out.sort(key=lambda c: 1e9 if c.gap_days is None else abs(c.gap_days))
    return out + reference_candidates(meas)


def reference_candidates(meas: Measurement) -> list[MapCandidate]:
    """Downloaded reference maps of the planet whose converted file still matches its checksum."""
    from derot.core.simulate import refmaps

    out = []
    for it in refmaps.installed(meas.target):
        if not it.ok:
            continue
        days = refmaps.epoch_days(it.log, meas.time)
        kind = "user" if it.log.get("kind") == "user" else "reference"
        out.append(MapCandidate(it.tif, kind, days, str(it.log.get("system", "")), None))
    out.sort(key=lambda c: 1e9 if c.gap_days is None else abs(c.gap_days))
    return out


def find_texture(image: Path, meas: Measurement, opts: SimOptions) -> TextureChoice:
    """The map "auto" takes: the image's night map, else a combined map, nearest in time."""
    if opts.texture == "none":
        return TextureChoice(None, "none", "no map chosen")
    if opts.texture != "auto":
        p = Path(opts.texture)
        if not p.exists():
            raise ValueError(f"map {p} not found")
        return TextureChoice(_maybe_processed(p, opts.processed_map), "file", "chosen by hand")
    cands = map_candidates(image, meas)
    if not cands:
        return TextureChoice(None, "none", "no map of this planet found near the image")
    c = cands[0]
    why = f"{c.kind} map" + (
        f", {abs(c.gap_days):.1f} days from the image" if c.gap_days is not None else ""
    )
    return TextureChoice(_maybe_processed(c.path, opts.processed_map), c.kind, why)


def _map_log(tif: Path) -> dict[str, Any] | None:
    if tif.stem.endswith(("_north", "_south")) or "_proc" in tif.stem:
        return None
    js = tif.with_name(tif.name.removesuffix(".tif") + ".map.json")
    try:
        out: dict[str, Any] = json.loads(js.read_text())
        return out
    except (OSError, ValueError):
        return None


def _maybe_processed(tif: Path, processed: bool) -> Path:
    from derot.core.postprocess.mapmode import newest_processed, original_map

    orig = original_map(tif)
    return (newest_processed(orig) or orig) if processed else orig
