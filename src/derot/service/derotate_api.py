"""Derotate tab API: the Qt Derotate tab's state and actions behind HTTP.

The service keeps one :class:`DerotSession` per folder (measured images, frame selection,
session analysis, recommendation, last result), so the client sends only what the user
changes. The reference time travels as a fraction of the session span (0..1), exactly like
the Qt slider, and decisions are logged with the same calls and at the same moments as
``ui/derotate_tab.py`` (``_log_change`` / ``_saved`` / ``_rated``).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from astropy.time import Time

from derot.service.api import ApiError

OUTPUT_CHOICES = {"both": ("raw", "preview"), "raw": ("raw",), "preview": ("preview",)}


@dataclass
class DerotSession:
    folder: Path
    images: list[Any] = field(default_factory=list)
    missing: list[Any] = field(default_factory=list)
    selection: Any = None
    cache: dict[Path, Any] = field(default_factory=dict)
    analysis: Any = None
    rec: Any = None
    rec_applied: bool = False
    last_outputs: list[Path] = field(default_factory=list)
    result: Any = None  # Derotated: the last preview/saved image(s)
    lock: threading.RLock = field(default_factory=threading.RLock)

    # -- helpers (same arithmetic as the Qt tab) -------------------------------------------
    def load(self, path: Path) -> Any:
        from derot.core.io.images import read_image

        with self.lock:
            if path not in self.cache:
                self.cache[path] = read_image(path).data
            return self.cache[path]

    def epoch(self, frac: float) -> Time:
        t0, t1 = self.images[0].meas.time, self.images[-1].meas.time
        return t0 + (t1 - t0) * max(0.0, min(1.0, float(frac)))

    def fraction(self, t: Time) -> float:
        t0, t1 = self.images[0].meas.time, self.images[-1].meas.time
        span = float((t1 - t0).sec)
        frac = float((t - t0).sec) / span if span > 0 else 0.5
        return round(max(0.0, min(1.0, frac)) * 1000) / 1000  # the slider's 1000 steps

    def choice(self, frac: float | None, window_min: float | None) -> dict[str, Any]:
        from derot.core.recommend.decisions import chosen_settings

        return chosen_settings(
            str(self.epoch(frac).utc.isot) if self.images and frac is not None else None,
            window_min,
            [mi.tag for mi in self.images if mi.selected],
            [mi.tag for mi in self.images if not mi.selected],
            {mi.tag: float(mi.meas.fit.get("weight", 0)) for mi in self.images if mi.selected},
        )

    def log(
        self,
        kind: str,
        frac: float | None,
        window_min: float | None,
        detail: dict[str, Any] | None = None,
    ) -> bool:
        """``_log_change``: only once there is a recommendation; I/O errors are ignored."""
        if self.rec is None:
            return False
        from derot.core.recommend.decisions import log_decision

        try:
            log_decision(
                kind,
                self.folder,
                self.rec,
                self.choice(frac, window_min),
                self.analysis,
                detail=detail,
            )
        except OSError:
            return False
        return True

    def reweight(self) -> None:
        if not (self.rec_applied and self.analysis):
            return
        from derot.core.recommend.recommender import stack_weight

        power = float(self.rec.rules.get("weights", {}).get("power", 2)) if self.rec else 2.0
        scores = {s.tag: s.score for s in self.analysis.stacks}
        for mi in self.images:
            if mi.tag in scores:
                mi.meas.fit["weight"] = stack_weight(scores[mi.tag], power)

    def reapply(self) -> None:
        from derot.core.derotate.session import apply_selection

        apply_selection(self.images, self.selection)

    def options(self, system: str | None, view: str) -> Any:
        from derot.core.derotate.engine import DerotateOptions
        from derot.core.ephem.rotation import default_systems

        systems = {s.name: s for s in default_systems(self.images[0].meas.target)}
        if system is not None and system not in systems:
            raise ApiError(400, f"unknown system {system}")
        if view not in ("corrected", "captured"):
            raise ApiError(400, "view must be corrected or captured")
        sys_obj = systems[system] if system else systems[default_system(self)]
        return DerotateOptions(view=view, system=sys_obj)

    # -- payloads --------------------------------------------------------------------------
    def rows(self) -> list[dict[str, Any]]:
        return [
            {
                "tag": mi.tag,
                "time": str(mi.meas.time.utc.isot)[11:19],
                "path": str(mi.measured_path),
                "name": mi.path.name,
                "selected": bool(mi.selected),
                "why": mi.why or "",
                "score": round(100 * float(mi.meas.fit.get("sharpness", 0))),
                "fit": None if mi.meas.quality is None else round(float(mi.meas.quality), 2),
                "badge": mi.badge,
                "raw": str(mi.raw) if mi.raw else None,
                "conv": str(mi.conv) if mi.conv else None,
                "weight": float(mi.meas.fit.get("weight", 0)),
                **rgb_info(mi.meas.fit.get("rgb_shift")),
            }
            for mi in self.images
        ]

    def state(self) -> dict[str, Any]:
        n = sum(mi.selected for mi in self.images)
        span = (
            (self.images[-1].meas.time - self.images[0].meas.time).sec / 60 if self.images else 0.0
        )
        return {
            "folder": str(self.folder),
            "frames": self.rows(),
            "systems": systems_of(self),
            "default_system": default_system(self) if self.images else None,
            "span_min": round(float(span), 2),
            "t0": str(self.images[0].meas.time.utc.isot)[:19] if self.images else None,
            "t1": str(self.images[-1].meas.time.utc.isot)[:19] if self.images else None,
            "min_sharpness": float(self.selection.min_sharpness) if self.selection else 0.5,
            "missing": len(self.missing),
            "in_use": int(n),
            "rec_applied": self.rec_applied,
            "has_analysis": self.analysis is not None,
            "status": (
                f"{n} of {len(self.images)} frames in use."
                if self.images
                else "No measured images here. Measure them first."
            ),
        }

    def analysis_payload(self) -> dict[str, Any]:
        a, rec = self.analysis, self.rec
        included = {mi.tag for mi in self.images if mi.selected}
        t0 = a.stacks[0].time if a.stacks else None

        def minutes(t: Time) -> float:
            return 0.0 if t0 is None else float((t - t0).sec) / 60.0

        points = [
            {
                "tag": s.tag,
                "min": round(minutes(s.time), 3),
                "score": float(s.score),
                "alt": None if s.sky.altitude_deg is None else float(s.sky.altitude_deg),
                "in": s.tag in included,
                "label": s.time_utc[11:19],
                "measured": any(mi.tag == s.tag for mi in self.images),
            }
            for s in a.stacks
        ]
        img_t0 = self.images[0].meas.time if self.images else t0
        offset = minutes(img_t0) if img_t0 is not None else 0.0  # chart minutes of frac = 0
        card = None
        if rec is not None:
            card = {
                "reference_utc": rec.reference_utc,
                "reference_label": rec.reference_utc[11:19],
                "reference_fraction": self.fraction(Time(rec.reference_utc, scale="utc"))
                if self.images
                else None,
                "reference_min": round(minutes(Time(rec.reference_utc, scale="utc")), 3),
                "window_half_min": float(rec.window_half_min),
                "included": len(rec.included),
                "total": len(rec.stacks),
                "fit_mode": rec.fit_mode,
                "moons": bool(rec.moons),
                "rings": bool(rec.rings),
                "reasons": list(rec.reasons),
                "left_out": [d.reason for d in rec.stacks if not d.included],
                "warnings": list(rec.warnings),
            }
        span_min = (
            float((self.images[-1].meas.time - self.images[0].meas.time).sec) / 60.0
            if self.images
            else 0.0
        )
        return {
            "points": points,
            "frac0_min": round(offset, 3),
            "span_min": round(span_min, 3),
            "card": card,
        }


def rgb_info(sh: Any) -> dict[str, Any]:
    """The Qt RGB column: |B - R| in px, and the R/B shifts (vs green) for the tooltip."""
    if not sh:
        return {"rgb": None, "rgb_tip": None}
    spread = ((sh[1][0] - sh[0][0]) ** 2 + (sh[1][1] - sh[0][1]) ** 2) ** 0.5
    tip = (
        f"red {sh[0][0]:+.2f}, {sh[0][1]:+.2f} px · blue {sh[1][0]:+.2f}, "
        f"{sh[1][1]:+.2f} px (vs green; aligned before derotation)"
    )
    return {"rgb": round(float(spread), 1), "rgb_tip": tip}


def systems_of(s: DerotSession) -> list[dict[str, str]]:
    if not s.images:
        return []
    from derot.core.ephem.rotation import default_systems

    return [
        {"name": x.name, "label": f"System {x.name}" if x.name != "IAU" else "IAU"}
        for x in default_systems(s.images[0].meas.target)
    ]


def default_system(s: DerotSession) -> str:
    names = [x["name"] for x in systems_of(s)]
    if s.images[0].meas.target.value == "jupiter" and len(names) > 1:
        return names[1]  # System II by default
    return names[-1]


SESSIONS: dict[str, DerotSession] = {}
_LOCK = threading.Lock()


def _session(folder: str) -> DerotSession:
    s = SESSIONS.get(str(Path(folder).expanduser()))
    if s is None:
        raise ApiError(409, f"open the folder first: {folder}")
    return s


def open_folder(folder: str) -> dict[str, Any]:
    from derot.core.derotate.session import FrameSelection, apply_selection, find_measured

    d = Path(folder).expanduser()
    if not d.is_absolute() or not d.is_dir():
        raise ApiError(404, f"not a folder: {folder}")
    images, missing = find_measured([d])
    s = DerotSession(d, images, missing, FrameSelection.load(d))
    if images:
        apply_selection(images, s.selection)
    with _LOCK:
        SESSIONS[str(d)] = s
    st = s.state()
    if images:
        st["status"] = (
            f"{len(images)} measured frames over {st['span_min']:.1f} min"
            + (f"; {len(missing)} not measured" if missing else "")
            + "."
        )
    return st


def select(body: dict[str, Any]) -> dict[str, Any]:
    """One of: ``{tag, included}`` (a tick), ``{auto: true}`` (Auto select) or
    ``{min_sharpness}``. Saved to derot.toml like the Qt tab; a tick is logged."""
    s = _session(str(body["folder"]))
    with s.lock:
        if "tag" in body:
            tag = str(body["tag"])
            if not any(mi.tag == tag for mi in s.images):
                raise ApiError(404, f"{tag} is not measured, so it cannot be used yet.")
            on = bool(body["included"])
            s.selection.exclude = [t for t in s.selection.exclude if t != tag]
            s.selection.include = [t for t in s.selection.include if t != tag]
            (s.selection.include if on else s.selection.exclude).append(tag)
            s.selection.save(s.folder)
            s.reapply()
            s.reweight()
            s.log(
                "toggle",
                body.get("ref_fraction"),
                body.get("window_min"),
                {"tag": tag, "included": on},
            )
        elif body.get("auto"):
            s.selection.include, s.selection.exclude = [], []
            s.selection.save(s.folder)
            s.reapply()
        elif "min_sharpness" in body:
            v = float(body["min_sharpness"])
            if not 0.0 <= v <= 1.0:
                raise ApiError(400, "min_sharpness is 0..1")
            s.selection.min_sharpness = v
            s.selection.save(s.folder)
            s.reapply()
        else:
            raise ApiError(400, "nothing to select")
        return s.state()


def analysis(folder: str) -> dict[str, Any]:
    s = _session(folder)
    with s.lock:
        if s.analysis is None:
            raise ApiError(404, "no analysis yet")
        return s.analysis_payload()


def apply_recommended(folder: str, save: bool) -> dict[str, Any]:
    """Apply (save=True) or Edit (save=False): the recommended stacks, weights, reference
    and window; returns the new state with ``reference_fraction`` and ``window_min``."""
    from derot.core.recommend.recommender import apply_recommendation

    s = _session(folder)
    with s.lock:
        if s.rec is None or not s.images:
            raise ApiError(409, "no recommendation yet")
        apply_recommendation(s.images, s.rec)
        inc = [mi.tag for mi in s.images if mi.selected]
        exc = [mi.tag for mi in s.images if not mi.selected]
        s.selection.include, s.selection.exclude = inc, exc
        if save:
            s.selection.save(s.folder)
        s.rec_applied = True
        st = s.state()
        frac = s.fraction(Time(s.rec.reference_utc, scale="utc"))
        st.update(
            reference_fraction=frac,
            window_min=2 * float(s.rec.window_half_min),
            status=(
                f"Recommendation applied: {len(inc)} stacks, reference "
                f"{s.rec.reference_utc[11:19]} UT, window {2 * s.rec.window_half_min:g} min."
                if save
                else "Recommendation loaded: adjust the ticks (or click stacks in the chart), "
                "the reference and the window, then Preview or Save."
            ),
        )
        return st


def log_change(body: dict[str, Any]) -> dict[str, Any]:
    """The slider release ("reference") and the window edit ("window")."""
    kind = str(body.get("kind"))
    if kind not in ("reference", "window"):
        raise ApiError(400, "kind is reference or window")
    s = _session(str(body["folder"]))
    with s.lock:
        return {"logged": s.log(kind, body.get("ref_fraction"), body.get("window_min"))}


def rate(body: dict[str, Any]) -> dict[str, Any]:
    from derot.core.recommend.decisions import log_decision

    s = _session(str(body["folder"]))
    rating = int(body["rating"])
    if not 1 <= rating <= 5:
        raise ApiError(400, "rating is 1 to 5")
    with s.lock:
        try:
            log_decision(
                "rating",
                s.folder,
                s.rec,
                s.choice(body.get("ref_fraction"), body.get("window_min")),
                s.analysis,
                rating=rating,
                detail={"images": [p.name for p in s.last_outputs]},
            )
        except OSError as e:
            return {"status": f"Could not save the rating: {e}"}
    return {"status": f"Rated {rating}/5 — thank you, kept for later learning."}


def label(folder: str, frac: float) -> dict[str, Any]:
    s = _session(folder)
    if not s.images:
        raise ApiError(409, "no measured images")
    return {"label": f"{str(s.epoch(frac).utc.isot)[:19].replace('T', '  ')} UT"}


def result_png(folder: str, kind: str, moons: bool, edges: bool = False) -> bytes:
    from derot.core.measure.review import to_display, to_display_edges, to_display_moons

    s = _session(folder)
    d = s.result
    if d is None or not d.results:
        raise ApiError(404, "no result yet")
    res = d.results.get(kind) or next(iter(d.results.values()))
    arr = np.asarray(res.image)
    if edges:
        disp = to_display_edges(arr)
    else:
        disp = to_display_moons(arr, res.measurement) if moons else to_display(arr)
    ok, buf = cv2.imencode(".png", disp, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    if not ok:
        raise ApiError(500, "PNG encoding failed")
    return bytes(buf)


def _result_info(d: Any) -> dict[str, Any]:
    kinds = list(d.results)
    res = d.results.get("preview") or next(iter(d.results.values()))
    m = res.measurement
    return {
        "kinds": kinds,
        "show_first": "preview" if "preview" in kinds else "raw",
        "width": int(np.asarray(res.image).shape[1]),
        "height": int(np.asarray(res.image).shape[0]),
        "planet_rect": {
            "cx": float(m.center_x),
            "cy": float(m.center_y),
            "r": float(m.eq_radius_px) * (2.5 if m.target.value == "saturn" else 1.3),
        },
        "warnings": list(d.warnings),
    }


def run_job(job: Any) -> dict[str, Any]:
    """``mode``: preview | save | series (the Qt Preview / Save image / Save series)."""
    from derot.core.derotate.session import (
        Derotated,
        choose_frames,
        derotate_outputs,
        run_derotation,
        series_epochs,
    )

    p = job.params
    s = _session(str(p["folder"]))
    if not s.images:
        raise ApiError(409, "no measured images")
    mode = str(p.get("mode", "preview"))
    outs = OUTPUT_CHOICES.get(str(p.get("outputs", "both")))
    if outs is None:
        raise ApiError(400, "outputs: both, raw or preview")
    win = float(p.get("window_min", 20))
    frac = float(p.get("ref_fraction", 0.5))
    opts = s.options(p.get("system"), str(p.get("view", "corrected")))
    ep = s.epoch(frac)
    out_dir = s.folder / "derotated"
    if mode == "preview":
        chosen = choose_frames(s.images, ep, window_min=win)
        d = derotate_outputs(chosen, ep, opts, outs, job.progress, s.load)
        job.check()
        s.result = d
        res = next(iter(d.results.values()))
        status = (
            f"{len(chosen)} frames · {res.log['system']} · limb darkening "
            f"k={res.log['limb_darkening_k']} · reference frame "
            f"{res.log['reference_frame']}" + "".join(f"\n⚠ {w}" for w in d.warnings)
        )
        return {"mode": mode, "status": status, "paths": [], **_result_info(d)}
    if mode == "save":
        chosen = choose_frames(s.images, ep, window_min=win)
        r = run_derotation(chosen, ep, opts, out_dir, job.progress, outs, s.load)
        d = Derotated(warnings=r.warnings)
        if r.main_result is not None:
            d.results["raw"] = r.main_result
        if r.preview_result is not None:
            d.results["preview"] = r.preview_result
        s.result = d
        _saved(s, r.paths, frac, win)
        status = "Saved " + ", ".join(x.name for x in r.paths)
        status += "".join(f"\n⚠ {w}" for w in r.warnings)
        return {
            "mode": mode,
            "status": status,
            "paths": [str(x) for x in r.paths],
            **_result_info(d),
        }
    if mode == "series":
        epochs = series_epochs(s.images, win, float(p.get("every_min", 2)))
        paths: list[Path] = []
        warnings: set[str] = set()
        for i, e in enumerate(epochs):
            job.progress(f"image {i + 1}/{len(epochs)}")
            job.check()
            chosen = choose_frames(s.images, e, window_min=win)
            if chosen:
                r = run_derotation(chosen, e, opts, out_dir, outputs=outs, load=s.load)
                paths += r.paths
                warnings |= set(r.warnings)
        _saved(s, paths, frac, win)
        status = f"Saved {len(paths)} images to {out_dir}" + "".join(
            f"\n⚠ {w}" for w in sorted(warnings)
        )
        return {"mode": mode, "status": status, "paths": [str(x) for x in paths], "kinds": []}
    if mode == "rolling":
        return _rolling(job, s, opts, outs, frac, win)
    raise ApiError(400, "mode: preview, save, series or rolling")


def _rolling(
    job: Any, s: DerotSession, opts: Any, outs: Any, frac: float, win: float
) -> dict[str, Any]:
    """Save rolling (as the Qt tab): every batch of consecutive selected frames; with an
    animation format, each result is processed with recipe ``auto`` and animated."""
    from derot.core.derotate.session import ANIMATION_FORMATS, Derotated, run_rolling
    from derot.core.postprocess.run import load_recipe

    p = job.params
    size, step = int(p.get("batch_size", 5)), int(p.get("batch_step", 1))
    formats = tuple(str(f) for f in (p.get("animate") or ()))
    if size < 2 or step < 1:
        raise ApiError(400, "batch needs at least 2 frames and a step of at least 1")
    if any(f not in ANIMATION_FORMATS for f in formats):
        raise ApiError(400, f"animation formats: {', '.join(ANIMATION_FORMATS)}")
    recipe = load_recipe("auto") if formats else None
    r = run_rolling(
        list(s.images), size, step, opts, s.folder / "derotated", outs, recipe, formats,
        fps=float(p.get("fps", 8.0)), progress=job.progress, cancel=job.cancel, load=s.load,
    )  # fmt: skip
    job.check()
    paths = [x for d in r.derotated for x in d.paths]
    _saved(s, paths, frac, win)
    info: dict[str, Any] = {"kinds": []}
    if r.derotated:
        last = r.derotated[-1]
        d = Derotated(warnings=r.warnings)
        if last.main_result is not None:
            d.results["raw"] = last.main_result
        if last.preview_result is not None:
            d.results["preview"] = last.preview_result
        s.result = d
        info = _result_info(d)
    status = (
        f"{len(r.derotated)} rolling images (batch {size}, step {step}) in {r.folder}"
        + (f" · animations: {', '.join(a.name for a in r.animations)}" if r.animations else "")
        + "".join(f"\n⚠ {w}" for w in r.warnings)
    )
    return {
        **info,
        "mode": "rolling",
        "status": status,
        "paths": [str(x) for x in paths],
        "folder": str(r.folder),
        "animations": [str(a) for a in r.animations],
        "processed": len(r.processed),
    }


def _saved(s: DerotSession, paths: list[Path], frac: float, win: float) -> None:
    """``_saved``: a result exists; log the final choice (it can then be rated)."""
    s.last_outputs = list(paths)
    s.log("final", frac, win, {"images": [x.name for x in paths]})


def analyse_job(job: Any) -> dict[str, Any]:
    from derot.core.recommend.recommender import recommend_folder

    s = _session(str(job.params["folder"]))
    job.progress("Analysing the session…")
    a, rec = recommend_folder(s.folder)
    with s.lock:
        s.analysis, s.rec, s.rec_applied = a, rec, False
        return s.analysis_payload()


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method != "GET" and not path.startswith("/api/derotate/"):
        return None
    if method == "POST" and path == "/api/derotate/open":
        return open_folder(str(body["folder"]))
    if method == "GET" and path == "/api/derotate/state":
        return _session(q["folder"]).state()
    if method == "POST" and path == "/api/derotate/select":
        return select(body)
    if method == "GET" and path == "/api/derotate/analysis":
        return analysis(q["folder"])
    if method == "POST" and path == "/api/derotate/apply":
        return apply_recommended(str(body["folder"]), bool(body.get("save", True)))
    if method == "POST" and path == "/api/derotate/log":
        return log_change(body)
    if method == "POST" and path == "/api/derotate/rate":
        return rate(body)
    if method == "GET" and path == "/api/derotate/label":
        return label(q["folder"], float(q.get("ref_fraction", 0.5)))
    if method == "GET" and path == "/api/derotate/result":
        return result_png(
            q["folder"],
            q.get("kind", "preview"),
            q.get("moons", "0").lower() in ("1", "true", "yes"),
            q.get("edges", "0").lower() in ("1", "true", "yes"),
        )
    return None
