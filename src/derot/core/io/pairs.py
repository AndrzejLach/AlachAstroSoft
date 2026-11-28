"""Pair raw stacks with their sharpened twins.

AutoStakkert!3 can save the unsharpened stack ``<name>.tif`` and the sharpened one
``<name>_conv.tif`` with the same crop. We measure on the sharpened twin (crisper limb) and
derotate both: raw for the final image, sharpened for a quick preview. A pair is only made when
both images have identical dimensions; everything else is an orphan, reported by the caller.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from derot.core.io.images import FITS_SUFFIXES, IMAGE_SUFFIXES, PNG_SUFFIXES

DEFAULT_SUFFIX = "_conv"
# our own outputs are never stacks to pair
DERIVED_MARKERS = ("_derot", "_proc")


@dataclass
class StackPair:
    raw: Path | None = None
    conv: Path | None = None
    size: tuple[int, int] | None = None  # (width, height) when known

    @property
    def measure_path(self) -> Path:
        """Measured image: the sharpened twin if there is one."""
        p = self.conv or self.raw
        assert p is not None
        return p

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


def pair_stacks(files: list[Path], suffix: str = DEFAULT_SUFFIX) -> PairingResult:
    """Pair ``<name>.<ext>`` with ``<name><suffix>.<ext>`` in the same folder (any image ext,
    same ext preferred). Files of different dimensions are not paired."""
    out = PairingResult()
    imgs = [f for f in files if f.suffix.lower() in IMAGE_SUFFIXES and not is_derived(f)]
    suf = suffix.lower()
    convs = [f for f in imgs if f.stem.lower().endswith(suf) and len(f.stem) > len(suf)]
    conv_set = set(convs)
    raws: dict[tuple[Path, str], list[Path]] = {}
    for f in imgs:
        if f not in conv_set:
            raws.setdefault((f.parent, f.stem.lower()), []).append(f)
    used: set[Path] = set()
    for c in sorted(convs):
        base = c.stem[: -len(suffix)].lower()
        cands = raws.get((c.parent, base), [])
        cands = sorted(cands, key=lambda r: r.suffix.lower() != c.suffix.lower())
        raw = next((r for r in cands if r not in used), None)
        if raw is None:
            out.pairs.append(StackPair(None, c, image_dims(c)))
            if raws:  # only worth a note when this folder has raw stacks at all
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
    out.pairs.sort(key=lambda p: str(p.primary))
    return out


def _fmt(d: tuple[int, int] | None) -> str:
    return f"{d[0]}x{d[1]}" if d else "?"
