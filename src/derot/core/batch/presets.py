"""Night-processing presets: built-ins, user presets (TOML) and per-folder overrides.

User presets live in ``~/Library/Application Support/derot/presets/<name>.toml`` (or
``$DEROT_PRESETS``); a night's ``derot.toml`` may say ``preset = "<name>"`` and override any key
in a ``[night]`` table.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Preset:
    name: str = "series-20m"
    description: str = "A derotated image every 2 min from a 20-min window (animations)"
    title: str = "A series every 2 minutes"  # plain words for the app (the name stays the CLI's)
    measure: bool = True
    derotate: bool = True
    mode: str = "series"  # series | mid | count | rolling
    window_min: float = 20.0
    every_min: float = 2.0
    count: int = 8  # mode = count: the N frames nearest mid-session
    system: str | None = None  # None: Jupiter II, Saturn III, IAU otherwise
    view: str = "corrected"  # corrected | captured
    formats: tuple[str, ...] = ("tif",)  # tif and/or png (16-bit)
    min_frames: int = 4
    min_span_min: float = 3.0
    exclude_dirs: tuple[str, ...] = (
        "processed",
        "animation",
        "derotated",
        "logs",
        "derot-night",
        "measurements",
        "compose",
        "simulated",
    )
    workers: int | None = None  # None: all cores but one
    postprocess: str | None = None  # recipe for the derotated images (e.g. "auto"); None: off
    outputs: tuple[str, ...] = ("raw", "preview")  # raw: main (unsharpened); preview: _conv
    # set by the recommender (or by hand): one reference time, chosen stacks and their weights
    reference: str | None = None  # ISO UTC or HH:MM[:SS]; None: from mode
    exclude: tuple[str, ...] = ()  # frame tags left out
    weights: dict[str, float] = field(default_factory=dict)  # frame tag -> stacking weight
    align_rgb: bool = True  # align R/B to G in every stack before derotation
    batch_size: int = 5  # mode = rolling: frames per image (1-5, 2-6, ...)
    batch_step: int = 1  # mode = rolling: move the batch by this many frames
    animate: tuple[str, ...] = ()  # rolling: apng / gif / webp, made after processing raw/
    fps: float = 8.0
    reverse: bool = False  # animation: add the reversed sequence at the end
    fit_mode: str = "auto"  # auto | standard | phase-aware | robust | phase-aware+robust
    moons: bool | None = None  # moon correction (None: engine default = on)
    rings: bool | None = None  # Saturn ring handling (None: on for Saturn)
    overwrite: bool = False
    stack: bool = False  # Phase 6: stack the night's SER/AVI captures first (ingest, grade, align)
    stack_keep: str | None = None  # any "12.5%" or a frame count "800"; None = the stack rules
    uvir: bool = False  # Venus UV + IR: filters -> deghost -> colour -> maps (core/batch/uvir.py)
    uvir_maps: bool = True  # uvir: also the UV, IR and colour maps

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


BUILTIN: dict[str, Preset] = {
    "recommended": Preset(
        name="recommended",
        title="As recommended",
        mode="mid",
        description="Per session: the recommender's stacks, weights, reference time and window",
    ),
    "rolling-5": Preset(
        name="rolling-5",
        title="Rolling series (animation frames)",
        mode="rolling",
        batch_size=5,
        description="Animation frames: every 5 consecutive stacks (1-5, 2-6, ...), raw + preview",
    ),
    "rolling-5-anim": Preset(
        name="rolling-5-anim",
        title="Rolling series + animation",
        mode="rolling",
        batch_size=5,
        postprocess="auto",
        animate=("apng", "gif", "webp"),
        description="Rolling 5, then auto post-processing of raw/ and APNG/GIF/WebP animations",
    ),
    "series-20m": Preset(),
    "single-mid": Preset(
        name="single-mid",
        title="One picture at mid-session",
        mode="mid",
        window_min=20.0,
        description="One derotated image per session at mid-session (20-min window)",
    ),
    "winjupos-like": Preset(
        name="winjupos-like",
        title="One picture from 8 stacks (WinJUPOS-like)",
        mode="count",
        count=8,
        description="One image from the 8 frames nearest mid-session",
    ),
    "measure-only": Preset(
        name="measure-only",
        title="Measure only",
        derotate=False,
        description="Measure every stack, no derotation",
    ),
    "stack-and-derotate": Preset(
        name="stack-and-derotate",
        title="Stack and derotate the whole night",
        stack=True,
        mode="mid",
        window_min=20.0,
        description="Captures -> stacks (raw + _conv) -> measure -> one derotated image + preview "
        "per session",
    ),
    "venus-uvir": Preset(
        name="venus-uvir",
        title="Venus UV + IR colour and maps",
        mode="mid",
        uvir=True,
        description="Venus UV + IR: confirmed filters -> IR ghost removed -> colour image at "
        "mid-session -> UV, IR and colour maps",
    ),
    "stack-only": Preset(
        name="stack-only",
        title="Stack only",
        stack=True,
        measure=False,
        derotate=False,
        description="Stack every SER/AVI capture (replaces PIPP + AutoStakkert!3), nothing else",
    ),
}


def presets_dir() -> Path:
    env = os.environ.get("DEROT_PRESETS")
    if env:
        return Path(env).expanduser()
    return Path.home() / "Library" / "Application Support" / "derot" / "presets"


def _coerce(raw: dict[str, Any], base: Preset) -> Preset:
    known = {f.name for f in fields(Preset)}
    unknown = set(raw) - known
    if unknown:
        raise ValueError(f"unknown preset keys: {', '.join(sorted(unknown))}")
    vals = dict(raw)
    for k in ("formats", "exclude_dirs", "outputs", "exclude", "animate"):
        if k in vals:
            vals[k] = tuple(vals[k])
    if vals.get("stack_keep") is not None:  # derot.toml may say stack_keep = 800 (a number)
        from derot.core.stack.quality import keep_text, parse_keep

        vals["stack_keep"] = keep_text(*parse_keep(str(vals["stack_keep"]))) or None
    p = replace(base, **vals)
    if p.mode not in ("series", "mid", "count", "rolling"):
        raise ValueError(f"mode must be series, mid, count or rolling, not {p.mode!r}")
    if not set(p.animate) <= {"apng", "gif", "webp"}:
        raise ValueError("animate may contain apng, gif and webp")
    if not set(p.formats) <= {"tif", "png"}:
        raise ValueError("formats may contain tif and png")
    return p


def available() -> dict[str, Preset]:
    out = dict(BUILTIN)
    d = presets_dir()
    if d.exists():
        for f in sorted(d.glob("*.toml")):
            with f.open("rb") as fh:
                raw = tomllib.load(fh)
            raw.setdefault("name", f.stem)
            out[raw["name"]] = _coerce(raw, out.get(raw["name"], Preset()))
    return out


def resolve(name: str | None, folder: Path | None = None) -> Preset:
    """Preset by name (default series-20m), then the night folder's derot.toml overrides."""
    presets = available()
    folder_raw: dict[str, Any] = {}
    if folder is not None and (folder / "derot.toml").exists():
        with (folder / "derot.toml").open("rb") as fh:
            toml = tomllib.load(fh)
        name = name or toml.get("preset")
        folder_raw = toml.get("night", {})
    name = name or "series-20m"
    if name not in presets:
        raise ValueError(f"unknown preset {name!r}; available: {', '.join(presets)}")
    return _coerce(folder_raw, presets[name]) if folder_raw else presets[name]


def save_user_preset(p: Preset) -> Path:
    d = presets_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{p.name}.toml"
    lines = []
    for k, v in p.to_dict().items():
        if v is None:
            continue
        if isinstance(v, bool):
            lines.append(f"{k} = {'true' if v else 'false'}")
        elif isinstance(v, (int, float)):
            lines.append(f"{k} = {v}")
        elif isinstance(v, (list, tuple)):
            lines.append(f"{k} = [{', '.join(repr(str(x)).replace(chr(39), chr(34)) for x in v)}]")
        else:
            lines.append(f'{k} = "{v}"')
    path.write_text("\n".join(lines) + "\n")
    return path


__all__ = ["BUILTIN", "Preset", "available", "field", "presets_dir", "resolve", "save_user_preset"]
