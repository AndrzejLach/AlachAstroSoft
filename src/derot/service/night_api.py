"""Night tab API: presets, the processing plan of night folders, and the night job.

The job forwards every ``process_night`` event (``kind`` night/plan/step/progress/note/
error/group-done/done) as a progress event with the original under ``event``, plus a
``fraction`` of groups done, so a client can show the log of the run.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from derot.service.api import ApiError


def presets() -> dict[str, Any]:
    from derot.core.batch import presets as presets_mod

    return {
        "presets": [
            {"name": n, "title": p.title or n, "description": p.description, "stack": p.stack}
            for n, p in presets_mod.available().items()
        ],
        "default": "series-20m",
        "outputs": ["raw", "preview"],
    }


def _stack_count(g: Any) -> str:
    n_pairs = sum(pr.paired for pr in g.stack_pairs())
    return f"{len(g.files)}" + (f" ({n_pairs} raw + conv)" if n_pairs else "")


def build_plan(
    folders: list[str],
    preset: str | None,
    outputs: list[str] | None = None,
    postprocess: str | None = None,
) -> tuple[list[tuple[Path, Any, list[Any]]], dict[str, Any]]:
    """Resolve the preset per folder and discover its stack groups."""
    from derot.core.batch import presets as presets_mod
    from derot.core.batch.night import discover
    from derot.core.derotate.session import parse_outputs
    from derot.core.stack.pipeline import current_stack, find_captures

    caps: list[dict[str, Any]] = []  # captures a stacking preset starts from
    plan: list[tuple[Path, Any, list[Any]]] = []
    rows: list[dict[str, Any]] = []
    notes: list[str] = []
    for f in folders:
        folder = Path(f).expanduser()
        if not folder.is_absolute() or not folder.is_dir():
            raise ApiError(404, f"not a folder: {f}")
        try:
            p = presets_mod.resolve(preset or None, folder)
            if outputs:
                p = dataclasses.replace(p, outputs=parse_outputs(",".join(outputs)))
            if postprocess:  # the app's guided night: also process each derotated picture
                p = dataclasses.replace(p, postprocess=postprocess)
        except ValueError as e:
            notes.append(f"{folder.name}: {e}")
            continue
        if p.stack:
            for c in find_captures([folder], recursive=True):
                stacked = current_stack(c) is not None
                caps.append({"path": str(c), "name": c.name, "stacked": stacked})
        groups, gnotes = discover([folder], p)
        plan.append((folder, p, groups))
        notes += gnotes
        for g in groups:
            rel = g.folder.relative_to(folder) if g.folder != folder else Path(g.folder.name)
            rows.append(
                {
                    "planet": g.planet.value.capitalize(),
                    "frames": _stack_count(g),
                    "span_min": round(g.span_min, 1),
                    "size": f"{g.size[0]} x {g.size[1]}",
                    "folder": f"{folder.name}/{rel}",
                    "key": g.key,
                    "night": str(folder),
                }
            )
    return plan, {
        "groups": rows,
        "captures": caps,
        "notes": notes,
        "presets": {str(f): p.name for f, p, _ in plan},
        "description": plan[0][1].description if plan else "",
    }


def run_job(job: Any) -> dict[str, Any]:
    from derot.core.batch.night import run_plan

    prm = job.params
    plan, info = build_plan(
        [str(x) for x in prm.get("folders", [])],
        prm.get("preset"),
        prm.get("outputs"),
        prm.get("postprocess"),
    )
    for n in info["notes"]:
        job.emit("progress", text=f"note: {n}", event={"kind": "note", "text": n})
    if prm.get("dry_run"):
        return {"dry_run": True, **info, "nights": [], "summary": None}
    chosen: list[Path] | None = None
    if prm.get("captures") is not None:
        chosen = [Path(str(c)) for c in prm["captures"]]
    todo = [c for c in info["captures"] if chosen is None or Path(c["path"]) in chosen]
    if any(p.stack for _, p, _ in plan) and info["captures"] and not todo:
        raise ApiError(400, "no capture is ticked")
    if not todo and not any(gs for _, _, gs in plan):
        raise ApiError(404, "no captures or stack groups found")
    done = 0
    night_i, base, night_done, night_total = -1, 0.0, 0, 1  # progress within the current night
    nights: list[str] = []
    summary: str | None = None
    results: list[dict[str, Any]] = []  # per group: outputs, processed pictures, to review

    def emit(ev: dict[str, Any]) -> None:
        nonlocal done, summary, night_i, base, night_done, night_total
        k = ev.get("kind")
        within = 0.0
        if k == "plan":
            night_total = max(len(ev.get("groups", [])), 1)
        elif k == "group-done":
            night_done += 1
        if ev.get("group") == "captures":  # stacking is most of the work
            within = base = 0.7 * float(ev.get("fraction") or 0.0)
        else:
            within = base + (1 - base) * min(night_done / night_total, 1.0)
        if k == "night":
            night_i, base, night_done, night_total, within = night_i + 1, 0.0, 0, 1, 0.0
            nights.append(str(ev["folder"]))
            text = f"— {ev['folder']}"
        elif k == "step":
            text = f"{ev.get('group')}: {ev.get('step')}"
        elif k == "group-done":
            done += 1
            e = ev["entry"]
            results.append(_jsonable(e))
            text = (
                f"✓ {e['group']}: {e['measured']} measured ({e['flagged']} to review), "
                f"{len(e['outputs'])} derotated"
            )
        elif k == "error":
            text = f"ERROR {ev.get('group')}: {ev.get('text')}"
        elif k == "note":
            text = f"note: {ev.get('text')}"
        elif k == "done":
            png = Path(ev["report"]["night"]) / "derot-night" / "summary.png"
            summary = str(png) if png.exists() else summary
            text = "night done"
        else:
            text = str(ev.get("text", k))
        fraction = (max(night_i, 0) + within) / len(plan)
        job.emit("progress", text=text, fraction=fraction, event=_jsonable(ev))

    run_plan(plan, job.cancel, emit, chosen)
    job.check()
    return {
        "dry_run": False,
        **info,
        "nights": nights,
        "summary": summary,
        "groups_done": done,
        "results": results,
    }


def _jsonable(x: Any) -> Any:
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x
    return str(x)


def image_bytes(path: str) -> tuple[int, str, bytes]:
    """A PNG/JPEG file as is (the night summary contact sheet)."""
    p = Path(path).expanduser()
    ctype = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(p.suffix.lower())
    if not p.is_absolute() or not p.is_file() or ctype is None:
        raise ApiError(404, f"not a PNG/JPEG file: {path}")
    return 200, ctype, p.read_bytes()


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "GET" and path == "/api/night/presets":
        return presets()
    if method == "POST" and path == "/api/night/plan":
        _, info = build_plan(
            [str(x) for x in body.get("folders", [])], body.get("preset"), body.get("outputs")
        )
        return info
    if method == "GET" and path == "/api/image":
        return image_bytes(q["path"])
    return None
