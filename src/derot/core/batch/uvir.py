"""The ``venus-uvir`` night preset (V3, docs/design/venus-uvir.md): filters -> IR ghost removal
-> measure -> colour (``derot compose``) -> UV, IR and colour maps, for every Venus stack
folder under the night.

Filters are never taken unconfirmed: a folder without ``[filters]`` (and without UV / IR in
its folder or file names) gets its suggestion table in the report and is left for the owner
to confirm (``derot filters --write`` or the app's Filters table)."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from derot.core.batch.presets import Preset
from derot.core.ephem.bodies import Planet

Say = Callable[..., None]


def night_roots(groups: list[Any]) -> tuple[list[Path], list[Path]]:
    """(night roots with UV + IR, untagged stack folders) for the Venus groups of a night.
    A root is what ``compose.filter_dirs`` takes: a split folder, or a UV folder's parent."""
    from derot.core.venus import filters as fl
    from derot.core.venus.compose import filter_dirs
    from derot.core.venus.ghost import DEGHOST_DIR

    roots: list[Path] = []
    untagged: list[Path] = []
    for g in groups:
        if g.planet is not Planet.VENUS:
            continue
        folder = g.folder.parent if g.folder.name == DEGHOST_DIR else g.folder
        flt = fl.filter_from_folder(folder.name)
        if flt in ("UV", "IR"):
            try:
                root = filter_dirs(fl.sibling_filter_dir(folder, "UV") or folder)[2]
            except ValueError:
                continue  # one filter only: nothing to mix
            if root not in roots:
                roots.append(root)
        elif fl.filter_config(folder):
            if folder not in roots:
                roots.append(folder)
        elif folder not in untagged:
            untagged.append(folder)
    return roots, untagged


def suggestion_table(folder: Path) -> list[dict[str, Any]]:
    from derot.core.venus.filters import classify

    return [
        {
            "tag": r.tag,
            "time": r.time.isot,
            "score": None if r.score is None else round(r.score, 4),
            "filter": r.filter,
            "suggestion": r.suggestion,
            "source": r.source,
        }
        for r in classify(folder)
    ]


def _deghost_current(root: Path) -> bool:
    from derot.core.venus.compose import filter_dirs
    from derot.core.venus.filters import stacks_in
    from derot.core.venus.ghost import DEGHOST_DIR, DEGHOST_LOG, DEGHOST_VERSION

    uv = filter_dirs(root)[0]
    uv = uv.parent if uv.name == DEGHOST_DIR else uv
    log = uv / DEGHOST_DIR / DEGHOST_LOG
    if not log.exists():
        return False
    try:
        data = json.loads(log.read_text())
    except (OSError, ValueError):
        return False
    names = {f.name for pr in stacks_in(uv) for f in (pr.raw, pr.conv) if f is not None}
    return data.get("version") == DEGHOST_VERSION and names <= set(data.get("stacks", {}))


def _progress(say: Say, key: str, prefix: str = "") -> Callable[[str], None]:
    return lambda s: say(kind="progress", group=key, text=prefix + s)


def run_uvir_night(
    groups: list[Any],
    preset: Preset,
    say: Say,
    cancel: threading.Event | None = None,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """(entries for the report, notes, errors)."""
    from derot.core.venus import filters as fl
    from derot.core.venus.compose import ComposeOptions, run_compose
    from derot.core.venus.ghost import deghost_folder
    from derot.core.venus.uvir_maps import run_uvir_maps

    entries: list[dict[str, Any]] = []
    notes: list[str] = []
    errors: list[str] = []
    roots, untagged = night_roots(groups)
    for folder in untagged:
        table = suggestion_table(folder)
        counts = {f: sum(1 for r in table if r["suggestion"] == f) for f in ("UV", "IR")}
        unsure = sum(1 for r in table if not r["suggestion"])
        text = (
            f"{folder}: filters not confirmed yet (suggested {counts['UV']} UV, "
            f"{counts['IR']} IR, {unsure} unsure): confirm with `derot filters {folder} --write` "
            "or the app's Filters table, then run the night again"
        )
        notes.append(text)
        say(kind="needs-filters", folder=str(folder), rows=table, text=text)
        entries.append(
            {
                "group": f"{folder.name}/venus/filters",
                "folder": str(folder),
                "needs_filters": True,
                "measured": 0,
                "flagged": 0,
                "outputs": [],
            }
        )
    if not roots and not untagged:
        notes.append("no Venus UV + IR stacks found")
    for ri, root in enumerate(roots):
        if cancel and cancel.is_set():
            break
        key = f"{root.name}/venus/uvir"
        entry: dict[str, Any] = {
            "group": key,
            "folder": str(root),
            "measured": 0,
            "flagged": 0,
            "outputs": [],
        }

        def step(name: str, n: int = 1, key: str = key, ri: int = ri) -> None:
            say(kind="step", group=key, step=name, n=n, index=ri, total=len(roots))

        try:
            if fl.filter_config(root):  # refresh the split (links, sidecar copies)
                rows = fl.classify(root, score=False)
                fl.split_folder(root, rows, {r.tag: r.filter for r in rows})
            if preset.overwrite or not _deghost_current(root):
                step("IR ghost removal")
                res = deghost_folder(root, progress=_progress(say, key, "deghost "))
                entry["deghost"] = {"cleaned": res.cleaned, "stacks": len(res.fits)}
            step("colour from UV + IR")
            copts = ComposeOptions(
                ref=preset.reference or "mid",
                window_min=preset.window_min if preset.mode == "series" else None,
                every_min=preset.every_min if preset.mode == "series" else None,
                rederotate=preset.overwrite,
            )
            comp = run_compose(root, copts, _progress(say, key))
            entry["outputs"] += [str(p) for p in comp.outputs]
            notes += [f"{key}: {n}" for n in comp.notes]
            if preset.uvir_maps and not (cancel and cancel.is_set()):
                step("UV, IR and colour maps", 3)
                maps = run_uvir_maps(root, progress=_progress(say, key))
                entry["maps"] = [str(p) for p in maps.colour.previews.values()]
                entry["outputs"] += [str(p) for p in maps.colour.paths if p.suffix == ".tif"]
        except Exception as exc:  # one bad folder never stops the night
            errors.append(f"{key}: {exc}")
            say(kind="error", group=key, text=str(exc))
        entries.append(entry)
        say(kind="group-done", group=key, entry=entry)
    return entries, notes, errors
