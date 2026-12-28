"""Pair raw stacks with their sharpened twins.

AutoStakkert!3 can save the unsharpened stack ``<name>.tif`` and the sharpened one
``<name>_conv.tif`` with the same crop. We measure on the sharpened twin (crisper limb) and
derotate both: raw for the final image, sharpened for a quick preview. A pair is only made when
both images have identical dimensions; everything else is an orphan, reported by the caller.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from derot.core.io.images import FITS_SUFFIXES, IMAGE_SUFFIXES, PNG_SUFFIXES

DEFAULT_SUFFIX = "_conv"
# our own outputs are never stacks to pair
DERIVED_MARKERS = ("_derot", "_proc", "_map_", "_globe", "_UVIR", "_sim", "_compare_", "_export")


@dataclass
class StackPair:
    raw: Path | None = None
    conv: Path | None = None
    size: tuple[int, int] | None = None  # (width, height) when known
    measure_on: str = "conv"  # derot.toml [pairing] measure = "raw" | "conv"

    @property
    def measure_path(self) -> Path:
        """Measured image: the sharpened twin if there is one (or the raw one when the folder
        says ``[pairing] measure = "raw"``, e.g. our own stacks, whose gentle _conv biases the
        limb model)."""
        if self.measure_on == "raw" and self.raw is not None:
            return self.raw
        p = self.conv or self.raw
        assert p is not None
        return p

    @property
    def twin(self) -> Path | None:
        """The file of the pair that is not measured (gets a copy of the measurement)."""
        if not self.paired:
            return None
        return self.conv if self.measure_path == self.raw else self.raw

    @property
    def primary(self) -> Path:
        """The file that gives the time and the main output: raw if there is one."""
        p = self.raw or self.conv
        assert p is not None
        return p

    @property
    def paired(self) -> bool:
        return self.raw is not None and self.conv is not None

    @property
    def badge(self) -> str:
        return "raw + conv" if self.paired else ("conv only" if self.raw is None else "raw only")


@dataclass
class PairingResult:
    pairs: list[StackPair] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # mismatches and orphans, for the summary
    twin_dirs: list[Path] = field(default_factory=list)  # other folders raw twins came from

    @property
    def orphans(self) -> list[StackPair]:
        return [p for p in self.pairs if not p.paired]


def is_derived(path: Path) -> bool:
    stem = path.stem.lower()
    return any(m in stem for m in DERIVED_MARKERS)


def image_dims(path: Path) -> tuple[int, int] | None:
    """(width, height) from the file header, without decoding the pixels."""
    suf = path.suffix.lower()
    try:
        if suf in FITS_SUFFIXES:
            from astropy.io import fits

            hdr = fits.getheader(path)
            return int(hdr["NAXIS1"]), int(hdr["NAXIS2"])
        if suf in PNG_SUFFIXES:
            with path.open("rb") as fh:
                head = fh.read(24)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
            return None
        import tifffile

        with tifffile.TiffFile(path) as tf:
            page = tf.pages[0]
            return int(page.imagewidth), int(page.imagelength)  # type: ignore[union-attr]
    except Exception:  # unreadable header: no pairing, the reader will report the file
        return None


def conv_suffix(folder: Path | None, override: str | None = None) -> str:
    """The sharpened-twin suffix: --conv-suffix, else derot.toml [pairing] suffix, else _conv."""
    if override:
        return override
    if folder is not None:
        cfg = folder / "derot.toml"
        if cfg.exists():
            try:
                s = tomllib.loads(cfg.read_text()).get("pairing", {}).get("suffix")
            except (tomllib.TOMLDecodeError, OSError):
                s = None
            if isinstance(s, str) and s:
                return s
    return DEFAULT_SUFFIX


# folders that hold our own outputs, never raw stacks
_NOT_TWIN_DIRS = {
    "derotated", "processed", "animation", "derot-night", "logs", "measurements", "filters",
    "deghost", "compose", "simulated",
}  # fmt: skip
# words that tell a raw-stack folder from a sharpened-stack folder (saturnRaw / saturnConv)
_TWIN_WORDS = re.compile(
    r"(unsharpened|sharpened|unsharp|sharp|raw|conv|ws|stacks?|tif+s?|png|fits?)", re.I
)


def _folder_key(name: str) -> str:
    return re.sub(r"[\s_\-.]+", "", _TWIN_WORDS.sub("", name)).lower()


def measure_setting(folder: Path) -> str:
    """derot.toml ``[pairing] measure`` of a folder: "conv" (default) or "raw"."""
    cfg = folder / "derot.toml"
    if cfg.exists():
        try:
            v = tomllib.loads(cfg.read_text()).get("pairing", {}).get("measure")
        except (tomllib.TOMLDecodeError, OSError):
            v = None
        if v in ("raw", "conv"):
            return str(v)
    return "conv"


def _raw_dir_setting(folder: Path) -> Path | None:
    cfg = folder / "derot.toml"
    if not cfg.exists():
        return None
    try:
        rd = tomllib.loads(cfg.read_text()).get("pairing", {}).get("raw_dir")
    except (tomllib.TOMLDecodeError, OSError):
        return None
    return (folder / rd).resolve() if isinstance(rd, str) and rd else None


def twin_dirs(folder: Path, bases: set[str]) -> list[Path]:
    """Where the raw twins of ``folder``'s sharpened stacks may live besides ``folder``:
    derot.toml ``[pairing] raw_dir`` (relative to the folder), else a sibling folder whose
    name is the same apart from a raw/conv-style word (saturnRaw/ next to saturnConv/,
    raw/ next to conv/) and that holds at least one ``<base>.<ext>``."""
    explicit = _raw_dir_setting(folder)
    if explicit is not None:
        return [explicit] if explicit.is_dir() else []
    parent = folder.parent
    if parent == folder or not parent.is_dir():
        return []
    out = []
    try:
        siblings = sorted(d for d in parent.iterdir() if d.is_dir() and d != folder)
    except OSError:
        return []
    key = _folder_key(folder.name)
    for d in siblings:
        if d.name.lower() in _NOT_TWIN_DIRS or d.name.startswith("."):
            continue
        if _folder_key(d.name) != key:
            continue
        try:
            names = {f.stem.lower() for f in d.iterdir() if f.suffix.lower() in IMAGE_SUFFIXES}
        except OSError:
            continue
        if names & bases:
            out.append(d)
    return out


def pair_stacks(
    files: list[Path], suffix: str = DEFAULT_SUFFIX, raw_dirs: list[Path] | None = None
) -> PairingResult:
    """Pair ``<name>.<ext>`` with ``<name><suffix>.<ext>`` (any image ext, same ext preferred).
    The raw twin is looked for next to the sharpened stack first, then in ``raw_dirs`` - by
    default the folder's ``[pairing] raw_dir`` or sibling folders holding twins (see
    twin_dirs); pass [] to look only next to it. Files of different dimensions are not paired."""
    out = PairingResult()
    imgs = [f for f in files if f.suffix.lower() in IMAGE_SUFFIXES and not is_derived(f)]
    suf = suffix.lower()
    convs = [f for f in imgs if f.stem.lower().endswith(suf) and len(f.stem) > len(suf)]
    conv_set = set(convs)
    raws: dict[tuple[Path, str], list[Path]] = {}
    for f in imgs:
        if f not in conv_set:
            raws.setdefault((f.parent, f.stem.lower()), []).append(f)
    # raw twins in other folders: only those that match a sharpened stack count
    elsewhere: dict[str, list[Path]] = {}
    for folder in sorted({c.parent for c in convs}):
        bases = {
            c.stem[: -len(suffix)].lower()
            for c in convs
            if c.parent == folder and (folder, c.stem[: -len(suffix)].lower()) not in raws
        }
        if not bases:
            continue
        dirs = twin_dirs(folder, bases) if raw_dirs is None else raw_dirs
        for d in dirs:
            try:
                found = [f for f in d.iterdir() if f.suffix.lower() in IMAGE_SUFFIXES]
            except OSError:
                continue
            for f in sorted(found):
                if f.stem.lower() in bases and not is_derived(f):
                    elsewhere.setdefault(f.stem.lower(), []).append(f)
    out.twin_dirs = sorted({f.parent for fs in elsewhere.values() for f in fs})
    used: set[Path] = set()
    for c in sorted(convs):
        base = c.stem[: -len(suffix)].lower()
        cands = raws.get((c.parent, base), []) or elsewhere.get(base, [])
        cands = sorted(cands, key=lambda r: r.suffix.lower() != c.suffix.lower())
        raw = next((r for r in cands if r not in used), None)
        if raw is None:
            out.pairs.append(StackPair(None, c, image_dims(c)))
            if raws or elsewhere:  # only worth a note when raw stacks exist at all
                out.notes.append(f"{c.name}: sharpened stack without its raw twin")
            continue
        dc, dr = image_dims(c), image_dims(raw)
        if dc is None or dr is None or dc != dr:
            out.pairs.append(StackPair(None, c, dc))
            out.pairs.append(StackPair(raw, None, dr))
            out.notes.append(
                f"not paired, sizes differ: {raw.name} {_fmt(dr)} vs {c.name} {_fmt(dc)}"
            )
            used.add(raw)
            continue
        used.add(raw)
        out.pairs.append(StackPair(raw, c, dc))
    for group in raws.values():
        for r in group:
            if r not in used:
                out.pairs.append(StackPair(r, None, image_dims(r)))
                if convs:  # only worth a note when this folder uses sharpened twins at all
                    out.notes.append(f"{r.name}: raw stack without a sharpened twin")
    for pr in out.pairs:
        pr.measure_on = measure_setting((pr.conv or pr.primary).parent)
    out.pairs.sort(key=lambda p: str(p.primary))
    return out


def _fmt(d: tuple[int, int] | None) -> str:
    return f"{d[0]}x{d[1]}" if d else "?"
