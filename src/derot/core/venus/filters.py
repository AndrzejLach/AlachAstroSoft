"""Which filter each stack was taken through (docs/design/venus-uvir.md).

Sources, first match wins:

1. derot.toml ``[filters]`` in the stack's folder: per filter a list of frame tags (``1749_0``),
   UT ranges (``"18:40-19:05"``) or ``"*"`` (every stack)::

       [filters]
       UV = ["1857_8", "19:12-19:25"]
       IR = ["1910_2"]

2. The file name: a ``UV``, ``IR`` (``IR685``...), ``CH4`` token.
3. The folder name (and its parent's): ``uv``, ``venusUV2``, ``UVenus``, ``IrPass`` ...;
   ``UvIrCut`` is a luminance filter (L); ``UVIR`` / ``IRRGB`` composites are no filter.

Untagged stacks get a suggestion from the IR ghost, which UV stacks through a leaky filter
carry and IR stacks do not. Per night:

1. the stacks are grouped in two by the shape of their disc (centred on the bright core, in
   units of its radius): IR stacks look alike, UV stacks carry the ghost;
2. which group is UV: a few central stacks of each group are fitted as two copies (planet +
   ghost) of the other group's (``ghost.fit_ghost``), the ghost copy allowed to be negative. A
   UV stack fitted with IR copies needs a clearly positive ghost, an IR stack fitted with UV
   copies none or a negative one. That difference (per ``AMP_UNIT``) plus how many times higher
   one group's median ghost score is (``ghost.ghost_score``, in doublings) is the evidence; each
   alone failed on some nights (a faint ghost; IR stacks with off-disc light of their own),
   their sum on none. Below ``MIN_EVIDENCE`` the night falls back to the ghost score alone,
   split at its largest gap (log scale) when that is at least ``MIN_GAP`` x, else "unsure";
3. every stack of the IR group is fitted with the IR medoid: early in the evening the UV ghost
   overlaps the disc and the shapes are close, but the fit still sees it (ghost light split at
   its largest gap, at least ``MIN_GAP`` x and ``MIN_GHOST`` of the disc).

``split_folder`` makes the owner's hand layout: ``<folder>/filters/<TAG>/`` with links to the
raw and sharpened stacks and copies of their measurement sidecars, so every folder tool works
on one filter at a time.
"""

from __future__ import annotations

import itertools
import math
import re
import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.io.images import IMAGE_SUFFIXES
from derot.core.io.pairs import StackPair, conv_suffix, is_derived, pair_stacks
from derot.core.io.timestamps import TimeSource, capture_time

FILTERS = ("UV", "IR", "CH4", "L")
FILTERS_DIR = "filters"
MIN_GAP = 1.6  # the ghosted (UV) group scores at least this many times the clean (IR) group
FLOOR = 0.01  # scores and ghost light below this count as none (no gaps among the noise)
MIN_GHOST = 0.06  # ghost light beside the disc (share of the disc) that makes a stack UV
PAIRS = 3  # central stacks of each group fitted with the other group's
AMP_UNIT = 0.1  # ghost strength worth one doubling of the ghost score as evidence
MIN_EVIDENCE = 0.5
NIGHT_GAP_H = 8.0
_PLANETS = re.compile(
    r"venus|wenus|jupiter|jowisz|saturn|mars|mercury|merkury|uranus|neptune|moon", re.I
)
_TAG = re.compile(r"\d{4}-\d{2}-\d{2}-(\d{4})[_.]?(\d)(?!\d)")


@dataclass
class StackFilter:
    pair: StackPair
    tag: str  # HHMM_T
    time: Time
    filter: str | None = None  # the filter in force (given or confirmed suggestion)
    source: str = ""  # "derot.toml" | "name" | "folder" | "suggested" | ""
    score: float | None = None  # ghost score (share of the disc's peak)
    suggestion: str | None = None
    night: int = 0

    @property
    def name(self) -> str:
        return self.pair.primary.name


def frame_tag(path: Path) -> str:
    """``HHMM_T`` from a WinJUPOS-style name (``2026-05-09-1840_5-...``; also ``18405``)."""
    ms = list(_TAG.finditer(path.name))  # the last one: some tools prefix a dummy date
    return f"{ms[-1].group(1)}_{ms[-1].group(2)}" if ms else path.stem


def filter_from_name(path: Path) -> str | None:
    for tok in re.split(r"[-_. ]+", path.stem.lower()):
        if tok in ("uv", "uvenus") or re.fullmatch(r"uv\d{3}", tok):
            return "UV"
        if tok == "ir" or re.fullmatch(r"ir\d{3}(pass)?", tok):
            return "IR"
        if tok in ("ch4", "methane"):
            return "CH4"
    return None


def filter_from_folder(name: str) -> str | None:
    """``uv``, ``UV2``, ``venusUVall``, ``UVenus`` -> UV; ``ir``, ``IrPass``, ``venusIR`` -> IR;
    ``UvIrCut`` -> L; ``UVIR``, ``IRRGB``, ``raw``, ``AS_P25`` -> None."""
    if re.search(r"ch4|methane", name, re.I):
        return "CH4"
    s = re.sub(r"[\d\s_\-.]+", "", _PLANETS.sub("", name)).lower()
    if not s:
        return None
    if "cut" in s or s in ("l", "lum", "luminance"):
        return "L"
    if "uvir" in s or "irrgb" in s or "rgb" in s:
        return None
    if s == "u" or s.startswith("uv"):
        return "UV"
    if s.startswith("ir"):
        return "IR"
    return None


def filter_config(folder: Path) -> dict[str, list[str]]:
    cfg = folder / "derot.toml"
    if not cfg.exists():
        return {}
    try:
        raw = tomllib.loads(cfg.read_text()).get("filters", {})
    except (tomllib.TOMLDecodeError, OSError):
        return {}
    return {str(k).upper(): [str(x) for x in v] for k, v in raw.items() if isinstance(v, list)}


def _in_range(entry: str, t: Time) -> bool:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", entry)
    if not m:
        return False
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    dt = t.to_datetime()
    x = dt.hour * 60 + dt.minute + dt.second / 60.0
    a, b = h1 * 60 + m1, h2 * 60 + m2
    return bool(a <= x <= b) if a <= b else bool(x >= a or x <= b)  # across midnight UT


def _from_config(cfg: dict[str, list[str]], tag: str, t: Time) -> str | None:
    for flt, entries in cfg.items():
        for e in entries:
            if e == "*" or e == tag or _in_range(e, t):
                return flt
    return None


def stacks_in(folder: Path) -> list[StackPair]:
    """The stacks directly in ``folder`` (raw + sharpened twins paired), oldest first."""
    files = [
        f
        for f in folder.iterdir()
        if f.is_file() and f.suffix.lower() in IMAGE_SUFFIXES and not is_derived(f)
    ]
    files = [f for f in files if capture_time(f).source is TimeSource.FILENAME]
    pairs = pair_stacks(files, conv_suffix(folder), raw_dirs=[]).pairs
    return sorted(pairs, key=lambda pr: capture_time(pr.primary).time.jd)


def classify(folder: Path, score: bool = True) -> list[StackFilter]:
    """Every stack of ``folder`` with its filter, where it came from, its ghost score and a
    suggestion for untagged stacks."""
    from derot.core.io.images import read_image
    from derot.core.venus.ghost import ghost_score

    cfg = filter_config(folder)
    images: dict[str, NDArray[Any]] = {}
    by_folder = filter_from_folder(folder.name) or filter_from_folder(folder.parent.name)
    rows: list[StackFilter] = []
    for pr in stacks_in(folder):
        t = capture_time(pr.primary).time
        row = StackFilter(pr, frame_tag(pr.primary), t)
        for src, flt in (
            ("derot.toml", _from_config(cfg, row.tag, t)),
            ("name", filter_from_name(pr.primary)),
            ("folder", by_folder),
        ):
            if flt is not None:
                row.filter, row.source = flt, src
                break
        if score:
            data = read_image(pr.primary).data
            row.score = ghost_score(data)
            images[row.tag] = data
        rows.append(row)
    _number_nights(rows)
    if score:
        suggest(rows, images)
    return rows


def _number_nights(rows: list[StackFilter]) -> None:
    n = 0
    for prev, row in zip([None, *rows[:-1]], rows, strict=True):
        if prev is not None and (row.time - prev.time).sec / 3600.0 > NIGHT_GAP_H:
            n += 1
        row.night = n


def _split_at_gap(values: list[float], min_high: float = 0.0) -> float | None:
    """Threshold at the largest gap (log scale) between sorted values, if that gap is at least
    ``MIN_GAP`` x and the upper side reaches ``min_high``; else None."""
    v = sorted(values)
    if len(v) < 2:
        return None
    v = [max(x, FLOOR) for x in v]
    logs = [math.log(x) for x in v]
    gaps = [b - a for a, b in itertools.pairwise(logs)]
    i = max(range(len(gaps)), key=gaps.__getitem__)
    if gaps[i] < math.log(MIN_GAP) or v[i + 1] < min_high:
        return None
    return math.sqrt(v[i] * v[i + 1])


def _shape(img: NDArray[Any], size: int = 64) -> NDArray[np.float64]:
    """The disc and what is beside it, centred on the bright core, 4 radii each way, unit norm."""
    from derot.core.venus.ghost import _mono, find_disc

    a = cv2.GaussianBlur(_mono(img), (0, 0), 1.5)
    a = a - float(np.percentile(a, 5))
    d = find_disc(a)
    k = size / (8.0 * d.r)
    m = np.array([[k, 0, size / 2 - k * d.cx], [0, k, size / 2 - k * d.cy]], np.float32)
    f = cv2.warpAffine(a / max(d.peak, 1e-6), m, (size, size), flags=cv2.INTER_AREA)
    f = f.astype(np.float64).ravel()
    f -= f.mean()
    out: NDArray[np.float64] = f / max(float(np.linalg.norm(f)), 1e-12)
    return out


def _medoid(idx: NDArray[np.intp], dist: NDArray[np.float64]) -> int:
    return int(idx[np.argmin(dist[np.ix_(idx, idx)].sum(axis=1))])


def _suggest_night(rs: list[StackFilter], images: dict[str, NDArray[Any]]) -> bool:
    """Shape groups + ghost fits (see the module doc). False when the night is not clear."""
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import squareform

    from derot.core.venus.ghost import fit_ghost

    if len(rs) < 3 or any(r.tag not in images for r in rs):
        return False
    imgs = [images[r.tag] for r in rs]
    vecs = np.array([_shape(a) for a in imgs])
    dist = np.clip(1.0 - vecs @ vecs.T, 0.0, None)
    np.fill_diagonal(dist, 0.0)
    lab = fcluster(linkage(squareform(dist, checks=False), "average"), 2, "maxclust")
    groups = [np.flatnonzero(lab == c) for c in (1, 2)]
    if min(len(g) for g in groups) == 0:
        return False
    meds = [_medoid(g, dist) for g in groups]
    # step 2: signed ghost of each group's central stacks fitted with the other group's
    central = [g[np.argsort(dist[np.ix_(g, g)].sum(axis=1))][:PAIRS] for g in groups]
    amps: list[list[float]] = [[], []]
    for i, j in zip(central[0], central[1], strict=False):
        amps[0].append(fit_ghost(imgs[i], imgs[j], signed=True, outside_only=False).amp)
        amps[1].append(fit_ghost(imgs[j], imgs[i], signed=True, outside_only=False).amp)
    # evidence that group 0 is UV: its ghost fitted with group 1's stacks minus the other way
    # round (in units of AMP_UNIT), plus how much higher its ghost scores are (in doublings)
    fit_ev = (float(np.median(amps[0])) - float(np.median(amps[1]))) / AMP_UNIT
    med = [max(float(np.median([float(rs[i].score or 0.0) for i in g])), FLOOR) for g in groups]
    evidence = fit_ev + math.log2(med[0] / med[1])
    if abs(evidence) < MIN_EVIDENCE:
        return False
    uv, ir = (0, 1) if evidence > 0 else (1, 0)
    for i in groups[uv]:
        rs[i].suggestion = "UV"
    light: dict[int, float] = {}
    for i in groups[ir]:
        if i == meds[ir]:
            continue
        f = fit_ghost(imgs[i], imgs[meds[ir]], outside_only=False)
        light[int(i)] = f.before if f.amp >= 0.01 else 0.0
    cut = _split_at_gap([FLOOR, *light.values()], MIN_GHOST)
    for i in groups[ir]:
        rs[i].suggestion = "UV" if cut is not None and light.get(int(i), 0.0) > cut else "IR"
    return True


def suggest(rows: list[StackFilter], images: dict[str, NDArray[Any]] | None = None) -> None:
    """UV or IR for the stacks of each night (module doc); a night that is not clear gets no
    suggestion. Without ``images`` only the ghost score is used."""
    for night in sorted({r.night for r in rows}):
        rs = [r for r in rows if r.night == night and r.score is not None]
        if images and _suggest_night(rs, images):
            continue
        cut = _split_at_gap([float(r.score or 0.0) for r in rs])
        if cut is None:
            continue
        for r in rs:
            r.suggestion = "UV" if float(r.score or 0.0) > cut else "IR"


def resolved(rows: list[StackFilter]) -> dict[str, str | None]:
    """Frame tag -> filter: what is given, else the suggestion."""
    return {r.tag: r.filter or r.suggestion for r in rows}


def save_config(folder: Path, assign: dict[str, str | None]) -> Path:
    """Write ``[filters]`` (frame tag lists per filter) into the folder's derot.toml, keeping
    its other tables."""
    from derot.core.derotate.session import _dump_toml

    f = folder / "derot.toml"
    data: dict[str, Any] = {}
    if f.exists():
        with f.open("rb") as fh:
            data = tomllib.load(fh)
    table: dict[str, list[str]] = {}
    for tag, flt in sorted(assign.items()):
        if flt:
            table.setdefault(flt, []).append(tag)
    data["filters"] = table
    f.write_text(_dump_toml(data))
    return f


def inherited_config(folder: Path) -> dict[str, Any]:
    """The folder's derot.toml without ``[filters]``: what a folder made from it (filters/<TAG>,
    deghost/) must carry, since the nearest derot.toml wins and a file with only ``[pairing]``
    hid the session's planet, orientation and site."""
    cfg = folder / "derot.toml"
    if not cfg.exists():
        return {}
    try:
        data = tomllib.loads(cfg.read_text())
    except (tomllib.TOMLDecodeError, OSError):
        return {}
    data.pop("filters", None)
    return data


def split_folder(
    folder: Path, rows: list[StackFilter], assign: dict[str, str | None]
) -> dict[str, Path]:
    """``<folder>/filters/<TAG>/``: links to each filter's stacks (raw + sharpened twin), copies
    of their measurement sidecars, the folder's derot.toml without ``[filters]``. Links and
    copies made before are refreshed; nothing else in those folders is touched."""
    from derot.core.derotate.session import _dump_toml
    from derot.core.measure.model import sidecar_path

    settings = inherited_config(folder)
    out: dict[str, Path] = {}
    wanted = {flt for flt in assign.values() if flt}
    for flt in sorted(wanted):
        dest = folder / FILTERS_DIR / flt
        meas = dest / "measurements"
        if dest.exists():
            for p in dest.iterdir():
                if p.is_symlink():
                    p.unlink()
            if meas.exists():
                for p in meas.glob("*.derot.json"):
                    p.unlink()
        meas.mkdir(parents=True, exist_ok=True)
        for r in rows:
            if assign.get(r.tag) != flt:
                continue
            for f in (r.pair.raw, r.pair.conv):
                if f is None:
                    continue
                link = dest / f.name
                if not link.exists():
                    link.symlink_to(f.resolve())
                sc = sidecar_path(f)
                if sc.exists():
                    shutil.copy2(sc, meas / sc.name)
        if settings:
            (dest / "derot.toml").write_text(_dump_toml(settings))
        out[flt] = dest
    return out


def is_split(folder: Path) -> bool:
    """A folder whose stacks were split into ``filters/<TAG>/`` (by ``split_folder``)."""
    return bool(filter_config(folder)) and (folder / FILTERS_DIR).is_dir()


def sibling_filter_dir(folder: Path, flt: str) -> Path | None:
    """The folder holding the other filter's stacks: ``filters/<flt>`` next to a split
    folder, or a sibling named for that filter (the owner's ``raw/uv`` + ``raw/ir``)."""
    if folder.parent.name == FILTERS_DIR and (folder.parent / flt).is_dir():
        return folder.parent / flt
    for d in sorted(folder.parent.iterdir()) if folder.parent.is_dir() else []:
        if d.is_dir() and d != folder and filter_from_folder(d.name) == flt:
            return d
    return None


__all__ = [
    "FILTERS",
    "FILTERS_DIR",
    "StackFilter",
    "classify",
    "filter_config",
    "filter_from_folder",
    "filter_from_name",
    "frame_tag",
    "is_split",
    "resolved",
    "save_config",
    "sibling_filter_dir",
    "split_folder",
    "stacks_in",
    "suggest",
]
