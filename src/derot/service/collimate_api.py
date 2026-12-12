"""Service endpoints of the Collimate tab (Phase 7a). One collimation session at a time, fed by a
watched folder (snapshots from ASICap / FireCapture) or by the simulator (practice + self-test).

    GET  /api/collimate/profile  ?folder=: the telescope profile from the active setup (or why
                                 collimation cannot start: no equipment, refractor, type "other")
    POST /api/collimate/open     {source: folder|simulator, folder?, include_existing?, seed?,
                                  options?, element?}  (409 without a usable setup)
    POST /api/collimate/element  {element: primary|secondary}: adjust the other part (starts over)
    POST /api/collimate/close
    GET  /api/collimate/state    session state + source info (poll it)
    GET  /api/collimate/frame    PNG of the newest frame (full frame, stretched)
    POST /api/collimate/record   {turns: [A, B, C], kind: probe|advice|manual}
                                 (+ = clockwise seen from behind)
    POST /api/collimate/undo     forget the last recorded turn
    POST /api/collimate/reset    start over (same source)
    POST /api/collimate/options  {window?, min_readings?, tolerance?, probe_sixteenths?}
    POST /api/collimate/analyse  {path}: measure one file now
    POST /api/collimate/push     {width, height, data: base64 8-bit grey, name?}: one live frame
                                 (source "stream": the app captures the ASICap window, 7b)
    GET  /api/collimate/simframe PNG of the hidden rig as a capture program would show it
                                 (stream opened with {simulate: seed}: the app shows it in a
                                 window and captures that window, so practice runs the live path)
"""

from __future__ import annotations

import base64
import binascii
import os
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from derot.core.collimate.measure import MeasureOptions, Reading, luma, measure
from derot.core.collimate.profiles import NO_SETUP, Profile, profile_for
from derot.core.collimate.session import CollimationSession, SessionOptions
from derot.core.collimate.sources import FolderWatcher, read_frames
from derot.core.collimate.synth import Rig, random_rig
from derot.service.api import ApiError

POLL_S = 0.5
SIM_FRAME_S = 0.25
SAVE_EVERY_S = 2.0
# DEROT_COLLIMATE_RECORD=<folder>: keep every RECORD_EVERY-th pushed frame as PNG (test data from a
# real capture window), at most RECORD_MAX per service run
RECORD_EVERY = 3
RECORD_MAX = 150


class Controller:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.session = CollimationSession()
        self.source = ""
        self.folder: Path | None = None
        self.rig: Rig | None = None
        self.seq = 0
        self.frame: tuple[NDArray[Any], bool] | None = None
        self.frame_name = ""
        self.files = 0
        self.errors: list[str] = []
        self.log: Path | None = None
        self._saved = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._live = False  # a pushed (stream) source is open
        self._pushed = 0
        self._recorded = 0
        self.equipment: dict[str, Any] | None = None

    # --- lifecycle ----------------------------------------------------------------------------

    def open(self, body: dict[str, Any]) -> dict[str, Any]:
        self.close()
        src = str(body.get("source", "folder"))
        folder = Path(str(body["folder"])).expanduser() if body.get("folder") else None
        info = telescope(folder)
        if not info["ready"]:
            raise ApiError(409, str(info["message"]))
        prof = profile_for(str(info["kind"]))
        element = prof.element(body.get("element"))
        opts = SessionOptions(probe_sixteenths=element.probe_sixteenths)
        opts = _options(opts, body.get("options") or {})
        opts.expected_obstruction = info["obstruction"]
        with self.lock:
            self.equipment = info
            self.session = CollimationSession(opts, profile=prof, element=element.key)
            self.seq, self.frame, self.frame_name, self.files, self.errors = 0, None, "", 0, []
            self.log, self._saved = None, 0.0
            if src == "simulator":
                self.source, self.folder = "simulator", None
                self.rig = _rig(int(body.get("seed", 1)), info)
                target = self._simulate
                watcher = None
            elif src == "folder":
                d = Path(str(body.get("folder", ""))).expanduser()
                if not d.is_dir():
                    raise ApiError(404, f"not a folder: {d}")
                self.source, self.folder, self.rig = "folder", d, None
                watcher = FolderWatcher(
                    d, include_existing=bool(body.get("include_existing", False))
                )
                target = self._watch
            elif src == "stream":
                self.source, self.folder = "stream", None
                sim = body.get("simulate")
                self.rig = _rig(int(sim), info) if sim is not None else None
                d = Path(str(body.get("folder") or "")).expanduser() if body.get("folder") else None
                if d is not None and d.is_dir():
                    self.folder = d  # where the session log goes
                self._stop = threading.Event()
                self._live = True
                return self.state()
            else:
                raise ApiError(400, f"unknown source {src!r}")
            self._stop = threading.Event()
            args = (self._stop, watcher) if watcher else (self._stop,)
            self._thread = threading.Thread(target=target, args=args, daemon=True)
            self._thread.start()
        return self.state()

    def close(self) -> dict[str, Any]:
        self._live = False
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
        with self.lock:
            self._save(force=True)
            self._thread, self.source = None, ""
        return {"closed": True}

    # --- feeding ----------------------------------------------------------------------------

    def _add(self, r: Reading, data: NDArray[Any], bayer: bool, name: str) -> None:
        with self.lock:
            self.session.add(r)
            self.frame, self.frame_name = (data, bayer), name
            self.seq += 1
            self._save()

    def _watch(self, stop: threading.Event, watcher: FolderWatcher) -> None:
        while not stop.is_set():
            try:
                for f in watcher.poll():
                    self.analyse_file(f)
            except Exception as e:  # keep watching; report in the state
                self._error(str(e))
            stop.wait(POLL_S)

    def _simulate(self, stop: threading.Event) -> None:
        while not stop.is_set():
            with self.lock:
                rig = self.rig
                if rig is None:
                    return
                data, t = rig.frame(), time.time()
            r = measure(data)
            r.time, r.source = t, f"simulator #{rig.frame_no}"
            self._add(r, data, False, r.source)
            stop.wait(SIM_FRAME_S)

    def push(self, body: dict[str, Any]) -> dict[str, Any]:
        """One frame from the app's live capture: 8-bit grey, row-major, base64."""
        if self.source != "stream" or not self._live:
            raise ApiError(409, "no live source open")
        w, h = int(body["width"]), int(body["height"])
        try:
            raw = base64.b64decode(str(body["data"]), validate=True)
        except (binascii.Error, ValueError) as e:
            raise ApiError(400, f"bad frame data: {e}") from e
        if w <= 0 or h <= 0 or len(raw) != w * h:
            raise ApiError(400, f"frame is {len(raw)} bytes, expected {w} x {h}")
        data = np.frombuffer(raw, np.uint8).reshape(h, w).copy()
        self._record(data)
        if body.get("camera"):  # raw camera levels (the app's own capture): measured as data
            r = measure(data)
        else:  # a captured window: display-stretched preview inside the program's interface
            r = measure(data, opts=MeasureOptions(display=True, crop_to_preview=True))
        name = str(body.get("name") or "live")
        r.time, r.source = time.time(), name
        self._add(r, data, False, name)
        with self.lock:
            return {"seq": self.seq, "ok": r.ok, "error": r.error}

    def _record(self, data: NDArray[Any]) -> None:
        d = os.environ.get("DEROT_COLLIMATE_RECORD")
        self._pushed += 1
        if not d or self._recorded >= RECORD_MAX or (self._pushed - 1) % RECORD_EVERY:
            return
        out = Path(d).expanduser()
        out.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        cv2.imwrite(str(out / f"live-{stamp}-{self._pushed:05d}.png"), data)
        self._recorded += 1

    def sim_png(self) -> bytes:
        """The stream's hidden rig, display-stretched like a capture program's preview."""
        with self.lock:
            rig = self.rig
            if rig is None or self.source != "stream":
                raise ApiError(409, "no simulator window open")
            data = rig.frame()
        a = data.astype(np.float32)
        bg = float(np.median(a))
        top = float(np.percentile(a, 99.7)) - bg
        img = np.clip(10 + (a - bg) * (215.0 / max(top, 1.0)), 0, 255).astype(np.uint8)
        ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise ApiError(500, "PNG encoding failed")
        return bytes(buf)

    def analyse_file(self, f: Path) -> int:
        n = 0
        for data, bayer, t in read_frames(f):
            r = measure(data, bayer)
            r.time, r.source = t, str(f)
            self._add(r, data, bayer, f.name)
            n += 1
        with self.lock:
            self.files += 1
        return n

    def _error(self, text: str) -> None:
        with self.lock:
            self.errors = [*self.errors, text][-5:]

    def _save(self, force: bool = False) -> None:
        if self.folder is None or not self.session.history:
            return
        now = time.time()
        if force or now - self._saved > SAVE_EVERY_S:
            try:
                self.log = self.session.save(self.folder)
            except OSError as e:
                self.errors = [*self.errors, f"log not saved: {e}"][-5:]
            self._saved = now

    # --- actions -------------------------------------------------------------------------------

    def record(self, body: dict[str, Any]) -> dict[str, Any]:
        turns = [float(x) for x in body.get("turns") or []]
        kind = str(body.get("kind", "manual"))
        if len(turns) != 3:
            raise ApiError(400, "turns must be [A, B, C]")
        if not any(turns):
            raise ApiError(400, "no turn to record")
        with self.lock:
            if self.rig is not None:  # the simulator turns its hidden screws
                self.rig.apply(turns)
            self.session.record(turns, kind)
            self._save(force=True)
        return self.state()

    def undo(self) -> dict[str, Any]:
        with self.lock:
            last = self.session.segments[-1]
            if self.session.undo() and self.rig is not None:
                self.rig.apply(-last.turns)
            self._save(force=True)
        return self.state()

    def reset(self, element: str | None = None) -> dict[str, Any]:
        with self.lock:
            self._save(force=True)
            old = self.session
            el = old.profile.element(element or old.element.key)
            if el.key != old.element.key:
                old.opts.probe_sixteenths = el.probe_sixteenths
            self.session = CollimationSession(old.opts, profile=old.profile, element=el.key)
            self.log = None
        return self.state()

    def retarget(self) -> dict[str, Any]:
        """The active setup changed: start a new session for its telescope on the running source
        (a learned response belongs to the old screws), or stop when it cannot be collimated."""
        if not self.source:
            return self.state()
        info = telescope(self.folder)
        if not info["ready"]:
            self.close()
            with self.lock:
                self.equipment = info
            return self.state()
        prof = profile_for(str(info["kind"]))
        element = prof.element()
        with self.lock:
            self._save(force=True)
            opts = self.session.opts
            opts.probe_sixteenths = element.probe_sixteenths
            opts.expected_obstruction = info["obstruction"]
            self.equipment = info
            self.session = CollimationSession(opts, profile=prof, element=element.key)
            self.log, self._saved = None, 0.0
            if self.rig is not None and info.get("obstruction"):
                self.rig.spec.obstruction = float(info["obstruction"])
        return self.state()

    def options(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            _options(self.session.opts, body)
        return self.state()

    def state(self) -> dict[str, Any]:
        with self.lock:
            st = self.session.state()
            st.update(
                equipment=self.equipment,
                source=self.source, folder=str(self.folder) if self.folder else None,
                running=self._live or (self._thread is not None and self._thread.is_alive()),
                seq=self.seq, frame_name=self.frame_name, files=self.files, errors=self.errors,
                log=str(self.log) if self.log else None,
            )  # fmt: skip
            if self.rig is not None:
                o = self.rig.true_offset()
                st["simulator"] = {"true_off_x": float(o[0]), "true_off_y": float(o[1])}
            return st

    def frame_png(self) -> bytes:
        with self.lock:
            if self.frame is None:
                raise ApiError(404, "no frame yet")
            data, bayer = self.frame
        a = luma(data, bayer)
        lo = float(np.percentile(a, 5))
        hi = float(np.percentile(a, 99.9))
        if hi <= lo:
            hi = lo + 1
        img = np.clip((a - lo) * (255.0 / (hi - lo)), 0, 255).astype(np.uint8)
        ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise ApiError(500, "PNG encoding failed")
        return bytes(buf)


def _options(o: SessionOptions, d: dict[str, Any]) -> SessionOptions:
    if "window" in d:
        o.window = max(1, int(d["window"]))
    if "min_readings" in d:
        o.min_readings = max(1, int(d["min_readings"]))
    if "tolerance" in d:
        o.tolerance = min(max(float(d["tolerance"]), 0.002), 0.2)
    if "probe_sixteenths" in d:
        o.probe_sixteenths = min(max(int(d["probe_sixteenths"]), 1), 16)
    return o


CTRL = Controller()


def telescope(folder: Path | None = None) -> dict[str, Any]:
    """The collimation profile of the night's (or the active) setup; ``ready`` False with the
    reason when there is no setup or the telescope type is not supported."""
    from derot.core.capture.equipment import session_optics

    o = session_optics(folder)
    if o is None:
        return {"ready": False, "message": NO_SETUP, "setup": None, "kind": None,
                "profile": None, "obstruction": None}  # fmt: skip
    prof: Profile = profile_for(o.scope.kind)
    return {
        "ready": prof.supported,
        "message": "" if prof.supported else prof.reason,
        "setup": o.setup,
        "scope": o.scope.name,
        "kind": o.scope.kind,
        "profile": prof.to_json(),
        "obstruction": o.scope.obstruction or prof.obstruction,
    }


def _rig(seed: int, info: dict[str, Any]) -> Rig:
    """A hidden practice telescope with the setup's obstruction."""
    rig = random_rig(seed)
    if info.get("obstruction"):
        rig.spec.obstruction = float(info["obstruction"])
    return rig


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if not path.startswith("/api/collimate"):
        return None
    c = CTRL
    if method == "GET" and path == "/api/collimate/profile":
        return telescope(Path(q["folder"]).expanduser() if q.get("folder") else None)
    if method == "GET" and path == "/api/collimate/state":
        return c.state()
    if method == "GET" and path == "/api/collimate/frame":
        return c.frame_png()
    if method == "GET" and path == "/api/collimate/simframe":
        return c.sim_png()
    if method != "POST":
        return None
    if path == "/api/collimate/open":
        return c.open(body)
    if path == "/api/collimate/close":
        return c.close()
    if path == "/api/collimate/record":
        return c.record(body)
    if path == "/api/collimate/undo":
        return c.undo()
    if path == "/api/collimate/reset":
        return c.reset()
    if path == "/api/collimate/element":
        return c.reset(str(body.get("element", "")) or None)
    if path == "/api/collimate/telescope":
        return CTRL.retarget()
    if path == "/api/collimate/options":
        return c.options(body)
    if path == "/api/collimate/push":
        return c.push(body)
    if path == "/api/collimate/analyse":
        f = Path(str(body["path"])).expanduser()
        if not f.is_file():
            raise ApiError(404, f"no such file: {f}")
        try:
            n = c.analyse_file(f)
        except Exception as e:
            raise ApiError(422, f"{f.name}: {e}") from e
        return {**c.state(), "added": n}
    return None
