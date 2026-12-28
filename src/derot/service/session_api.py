"""Where a night session stands, step by step, for the app's step bar.

``GET /api/session/status?folder=<night or stacks folder, or one SER/AVI capture>`` reads the folder
tree only (no image is opened): captures (SER/AVI) -> stacks (``stacks/AS_P*`` / ``AS_F*``, or
the folder itself) -> measurements -> ``derotated/`` -> processed ``_proc`` versions -> ``maps/``.
Each step gets a state (``todo`` | ``done`` | ``review`` | ``stale``), a short text and the folder
the app opens for it, so every tab works on the same session and the bar can say what comes next.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from derot.service.api import ApiError, folder_pairs, pair_measurement

CAPTURE_SUFFIXES = {".ser", ".avi"}
STEPS = ("capture", "stack", "measure", "derotate", "process")


def _newest(paths: list[Path]) -> Path | None:
    return max(paths, key=lambda p: p.stat().st_mtime) if paths else None


def _stack_dirs(d: Path) -> list[Path]:
    """AS!3-style result folders inside ``d`` (AS_P25, AS_F800) or inside ``d/stacks``."""
    out: list[Path] = []
    for base in (d / "stacks", d):
        if base.is_dir():
            out += [p for p in base.iterdir() if p.is_dir() and p.name.startswith(("AS_P", "AS_F"))]
    return out


def _captures(d: Path) -> list[Path]:
    """SER/AVI files of ``d`` as the Stack tab lists them (any case, no hidden files)."""
    return sorted(
        p
        for p in d.iterdir()
        if p.suffix.lower() in CAPTURE_SUFFIXES and not p.name.startswith(".") and p.is_file()
    )


def resolve(folder: Path) -> tuple[Path, Path | None, list[Path]]:
    """(session root, stacks folder or None, captures) for any folder of the session."""
    d = folder
    if d.name.startswith(("AS_P", "AS_F")):  # a stacks folder: the night is above it
        root = d.parent.parent if d.parent.name == "stacks" else d.parent
        captures = _captures(root)
        return root, d, captures
    if d.name in ("derotated", "maps", "measurements"):
        d = d.parent
    captures = _captures(d)
    stacks = _newest(_stack_dirs(d))
    if stacks is None and folder_pairs(d):
        stacks = d
    return d, stacks, captures


def status(folder: str) -> dict[str, Any]:
    """Where the session of ``folder`` stands. A single capture (SER/AVI) opens its folder's
    session, with ``capture`` naming the file (the Stack tab selects it)."""
    f = Path(folder).expanduser()
    capture = None
    if f.is_absolute() and f.is_file() and f.suffix.lower() in CAPTURE_SUFFIXES:
        capture, f = f, f.parent
    if not f.is_absolute() or not f.is_dir():
        raise ApiError(404, f"not a folder: {folder}")
    root, stacks, captures = resolve(f)
    steps: dict[str, dict[str, Any]] = {}
    steps["capture"] = {
        "state": "done" if captures else "todo",
        "text": f"{len(captures)} captures" if captures else "no captures here",
        "folder": str(root),
        "count": len(captures),
    }
    pairs = folder_pairs(stacks) if stacks else []
    if pairs:
        stale = bool(captures) and max(c.stat().st_mtime for c in captures) > stacks.stat().st_mtime  # type: ignore[union-attr]
        steps["stack"] = {
            "state": "stale" if stale else "done",
            "text": f"{len(pairs)} stacks" + (f" in {stacks.name}" if stacks != root else ""),  # type: ignore[union-attr]
            "folder": str(stacks),
            "count": len(pairs),
        }
    else:
        steps["stack"] = {
            "state": "todo",
            "text": "ready to stack" if captures else "no stacks yet",
            "folder": str(root),
            "count": 0,
        }
    measured = review = 0
    for pr in pairs:
        m = pair_measurement(pr)
        if m is not None:
            measured += 1
            review += bool(m.needs_review)
    steps["measure"] = {
        "state": "todo" if measured == 0 else "review" if review else "done",
        "text": (
            f"{measured} of {len(pairs)} measured" + (f" · {review} to review" if review else "")
            if pairs
            else "nothing to measure yet"
        ),
        "folder": str(stacks) if stacks else str(root),
        "count": measured,
        "review": review,
    }
    der = (stacks / "derotated") if stacks else None
    tifs = sorted(der.glob("*_derot*.tif")) if der and der.is_dir() else []
    main = [t for t in tifs if "_proc" not in t.name]
    newest = _newest(main)
    steps["derotate"] = {
        "state": "done" if main else "todo",
        "text": f"{len(main)} derotated" if main else "not derotated yet",
        "folder": str(der) if der else str(root),
        "count": len(main),
        "newest": str(newest) if newest else None,
    }
    pngs = sorted(der.glob("*_derot*_proc*.png")) if der and der.is_dir() else []
    procs = [t for t in tifs if "_proc" in t.name]
    procs += [p for p in pngs if p.with_suffix(".tif") not in procs]  # saved as PNG only
    steps["process"] = {
        "state": "done" if procs else "todo",
        "text": f"{len(procs)} processed" if procs else "not processed yet",
        "folder": str(der) if der else str(root),
        "count": len(procs),
        "newest": str(_newest(procs)) if procs else None,
    }
    maps_dir = (stacks / "maps") if stacks else None
    maps = sorted(maps_dir.glob("*_map_*.tif")) if maps_dir and maps_dir.is_dir() else []
    nxt = next(
        (
            s
            for s in STEPS[1:]
            if steps[s]["state"] in ("todo", "review", "stale")
            and not (s == "stack" and not captures)
        ),
        None,
    )
    return {
        "root": str(root),
        "name": root.name,
        "stacks": str(stacks) if stacks else None,
        "capture": str(capture) if capture else None,
        "captures": [str(c) for c in captures],
        "kind": "captures" if captures else "stacks" if pairs else "empty",
        "steps": steps,
        "next": nxt,
        "maps": len([m for m in maps if "_proc" not in m.name]),
    }


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "GET" and path == "/api/session/status":
        return status(q["folder"])
    return None
