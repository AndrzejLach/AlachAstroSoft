"""Service endpoints of the Stack tab (Phase 6d): captures of a folder with their ingest / grade /
stack results, previews of a capture's best frame and of its stack, and the ``stack`` job.

    GET  /api/stack/captures?folder=        captures + saved results (curve, AP grid, outputs);
                                            a capture file lists its folder, ``selected`` = it
    GET  /api/stack/frame?path=[&index=]    PNG: the best graded frame (or frame ``index``), cropped
    GET  /api/stack/result?path=&kind=raw   PNG: the capture's latest stack (raw | conv)
    job  "stack" {captures: [...], keep?, ap_size?, drizzle?, conv?, analyse_only?}
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from derot.service.api import ApiError

STACK_WORKERS = 4  # captures stacked at once by the app (each with its share of the cores)


def _stacks_root(capture: Path) -> Path:
    return capture.parent / "stacks"


def _latest_stack(capture: Path) -> dict[str, Any] | None:
    """The newest stack log of a capture (any AS_P<pct> / AS_F<n> folder)."""
    logs = []
    for f in _stacks_root(capture).glob("AS_[PF]*/*.stack.json"):
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if Path(d.get("capture", "")).name == capture.name:
            logs.append((f.stat().st_mtime, d))
    return max(logs, key=lambda t: t[0])[1] if logs else None


def capture_info(capture: Path) -> dict[str, Any]:
    from derot.core.stack.ingest import INGEST_VERSION, IngestResult
    from derot.core.stack.quality import GradeResult

    info: dict[str, Any] = {
        "path": str(capture),
        "name": capture.name,
        "size_gb": round(capture.stat().st_size / 1e9, 2),
        "ingested": False,
        "graded": False,
        "stack": None,
    }
    folder = _stacks_root(capture) / "ingest"
    ing_p = folder / f"{capture.name}.ingest.json"
    if ing_p.exists():
        r = IngestResult.load(ing_p)
        info.update(
            ingested=r.version == INGEST_VERSION,
            frames=len(r.frames), used=len(r.used), rejected=r.rejected_counts, crop=r.crop,
            width=r.width, height=r.height, fps=r.fps, times=r.times_note,
        )  # fmt: skip
    gr_p = folder / f"{capture.name}.grade.json"
    if gr_p.exists():
        g = GradeResult.load(gr_p)
        info.update(
            graded=True, kept=len(g.keep), keep_pct=round(g.keep_pct, 1), keep_reason=g.reason,
            curve=g.curve, mid_utc=g.mid_utc, noise_robust=g.noise_robust,
        )  # fmt: skip
    log = _latest_stack(capture)
    if log is not None:
        info["stack"] = {
            k: log.get(k)
            for k in (
                "raw",
                "conv",
                "ap_grid",
                "seconds",
                "frames_per_s",
                "drizzle",
                "crop",
                "mid_utc",
            )
        }
        info["stack"]["frames"] = len(log.get("frames", []))
    return info


def captures(folder: str) -> dict[str, Any]:
    """Captures of a folder; a capture file (SER/AVI) lists its folder with the file selected."""
    from derot.core.io.video import VIDEO_SUFFIXES
    from derot.core.stack.pipeline import find_captures

    d = Path(folder).expanduser()
    selected = None
    if d.is_file() and d.suffix.lower() in VIDEO_SUFFIXES:
        selected, d = d, d.parent
    if not d.is_dir():
        raise ApiError(404, f"not a folder or capture: {folder}")
    found = find_captures([d])
    if selected is not None and selected not in found:
        found.append(selected)  # e.g. a hidden name: opened by hand, so listed anyway
    return {
        "folder": str(d),
        "selected": str(selected) if selected else None,
        "captures": [capture_info(c) for c in found],
    }


def _png(img: np.ndarray) -> bytes:
    a = img.astype(np.float32)
    lum = a.mean(axis=2) if a.ndim == 3 else a
    top = float(np.percentile(lum, 99.8)) or 1.0
    out = np.clip(a * (255.0 / top), 0, 255).astype(np.uint8)
    if out.ndim == 3:
        out = out[..., ::-1]  # RGB -> BGR for OpenCV
    ok, buf = cv2.imencode(".png", out, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    if not ok:
        raise ApiError(500, "PNG encoding failed")
    return bytes(buf)


def frame_png(path: str, index: int | None = None) -> bytes:
    """A capture's best graded frame (or frame ``index``), centred and cropped like the stack;
    before ingest: the middle frame as it is."""
    from derot.core.io.video import open_video
    from derot.core.stack.ingest import IngestResult, crop_frame
    from derot.core.stack.quality import GradeResult

    cap = Path(path)
    folder = _stacks_root(cap) / "ingest"
    src = open_video(cap)
    try:
        ing_p = folder / f"{cap.name}.ingest.json"
        if not ing_p.exists():
            return _png(src.frame(index if index is not None else len(src) // 2).data)
        r = IngestResult.load(ing_p)
        if index is None:
            gr_p = folder / f"{cap.name}.grade.json"
            if gr_p.exists():
                g = GradeResult.load(gr_p)
                sc = g.score_of()
                index = max(sc, key=lambda i: sc[i]) if sc else None
            if index is None:
                index = r.used[len(r.used) // 2].index if r.used else 0
        rec = next((f for f in r.frames if f.index == index), None)
        data = src.frame(index).data
        if rec is None or rec.reason == "planet missing":
            return _png(data)
        return _png(crop_frame(data, src.meta.layout, rec.x, rec.y, r.crop))
    finally:
        src.close()


def result_png(path: str, kind: str = "raw") -> bytes:
    import tifffile

    log = _latest_stack(Path(path))
    if log is None:
        raise ApiError(404, "not stacked yet")
    f = log.get("conv") if kind == "conv" and log.get("conv") else log.get("raw")
    return _png(tifffile.imread(f))


def stack_job(job: Any) -> dict[str, Any]:
    """Analyse (ingest + grade) the given captures one after another (each on every core), or
    stack them, several captures at once (``workers``, default up to STACK_WORKERS)."""
    from derot.core.stack.pipeline import StackJob, ingested, run_many
    from derot.core.stack.quality import GradeOptions, grade
    from derot.core.stack.stack import StackOptions

    p = job.params
    caps = [Path(c) for c in p.get("captures") or []]
    if not caps:
        raise ApiError(400, "no captures")
    keep = p.get("keep")
    try:  # "25%", "12.5%", "800" (numbers = frame counts), None / "rules" = the rules
        g = GradeOptions.from_keep(str(keep) if keep not in (None, "") else None)
    except ValueError as exc:
        raise ApiError(400, str(exc)) from exc
    so = StackOptions(
        ap_size=int(p["ap_size"]) if p.get("ap_size") else None,
        drizzle=float(p.get("drizzle", 1.0) or 1.0),
        conv=bool(p.get("conv", True)),
        conv_blend=min(max(float(p.get("conv_blend_pct", 0) or 0), 0.0), 100.0) / 100,
    )
    analyse_only = bool(p.get("analyse_only", False))
    out: list[dict[str, Any]] = []
    if analyse_only:
        for i, cap in enumerate(caps):
            job.check()
            job.progress(f"{cap.name} ({i + 1}/{len(caps)})", i / len(caps))
            sj = StackJob(cap, grade=g, stack=so)
            ing = ingested(sj)
            gr = grade(ing, g, cancel=job.cancel)
            gr.save(sj.root / "ingest" / f"{cap.name}.grade.json")
            out.append({"capture": str(cap), "ok": True})
    else:  # captures in parallel processes (cores shared), like `derot stack`
        job.progress(f"stacking {len(caps)} captures", 0.0)
        done = 0

        def finished(r: Any) -> None:
            nonlocal done
            done += 1
            state = "stacked" if r.ok else f"failed ({r.error})"
            job.progress(f"{Path(r.capture).name}: {state} ({done}/{len(caps)})", done / len(caps))

        workers = int(p.get("workers") or min(STACK_WORKERS, len(caps)))
        results = run_many(
            [StackJob(c, grade=g, stack=so) for c in caps], workers,
            progress=(lambda t: job.progress(t)) if workers <= 1 else None,
            on_done=finished, cancel=job.cancel,
        )  # fmt: skip
        job.check()
        out = [{"capture": r.capture, "ok": r.ok, "error": r.error} for r in results]
    job.progress("done", 1.0)
    ok = sum(1 for o in out if o["ok"])
    verb = "Analysed" if analyse_only else "Stacked"
    folder = str(caps[0].parent / "stacks")
    return {"status": f"{verb} {ok} of {len(caps)} captures", "results": out, "folder": folder}


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if not path.startswith("/api/stack"):
        return None
    if method == "GET" and path == "/api/stack/captures":
        return captures(q["folder"])
    if method == "GET" and path == "/api/stack/frame":
        return frame_png(q["path"], int(q["index"]) if q.get("index") else None)
    if method == "GET" and path == "/api/stack/result":
        return result_png(q["path"], q.get("kind", "raw"))
    return None
