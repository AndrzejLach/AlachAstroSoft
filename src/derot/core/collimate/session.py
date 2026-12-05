"""A collimation session: readings grouped into segments by the turns recorded between them.

Segment 0 is the starting state. Each recorded turn (a probe or applied advice) opens a new
segment. The change of the averaged offset between two segments with enough readings is one
calibration step; the response is fitted from all of them, so it improves with every correction.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from derot.core.collimate.calibrate import SCREWS, Response, Step, fit_response, spread
from derot.core.collimate.measure import Reading
from derot.core.collimate.profiles import Element, Profile, profile_for
from derot.core.collimate.solve import DEADBAND, Advice, ScrewTurn, advise, fraction_text

SESSION_VERSION = 2  # 2: telescope profile + adjusted element


@dataclass
class Average:
    offset: NDArray[np.float64]
    se: float  # standard error of the mean offset (radial, fraction of R)
    n: int  # readings used
    rejected: int
    radius: float
    obstruction: float

    @property
    def magnitude(self) -> float:
        return float(np.hypot(*self.offset))

    def to_json(self) -> dict[str, Any]:
        return {
            "off_x": round(float(self.offset[0]), 5),
            "off_y": round(float(self.offset[1]), 5),
            "magnitude": round(self.magnitude, 5),
            "se": round(self.se, 5) if math.isfinite(self.se) else None,
            "n": self.n,
            "rejected": self.rejected,
            "radius": round(self.radius, 2),
            "obstruction": round(self.obstruction, 4),
        }


def combine(readings: list[Reading]) -> Average | None:
    """Mean offset with outlier rejection (> 3 MAD from the median, in 2-D)."""
    good = [r for r in readings if r.ok]
    if not good:
        return None
    o = np.array([[r.off_x, r.off_y] for r in good])
    keep = np.ones(len(o), bool)
    if len(o) >= 4:
        med = np.median(o, axis=0)
        d = np.hypot(*(o - med).T)
        mad = float(np.median(d)) * 1.4826
        keep = d <= max(3 * mad, 0.005)
    k = o[keep]
    mean = k.mean(axis=0)
    if len(k) >= 2:
        se = float(np.sqrt(np.sum(k.var(axis=0, ddof=1)) / len(k)))
    else:
        se = float("nan")
    rad = float(np.mean([r.radius for r, ok in zip(good, keep, strict=True) if ok]))
    obs = float(np.mean([r.obstruction for r, ok in zip(good, keep, strict=True) if ok]))
    return Average(mean, se, int(keep.sum()), int((~keep).sum()), rad, obs)


@dataclass
class Segment:
    turns: NDArray[np.float64]  # turns recorded at its start (zeros for the first)
    kind: str  # start | probe | advice | manual
    started: float  # unix seconds
    readings: list[Reading] = field(default_factory=list)

    def to_json(self, window: int) -> dict[str, Any]:
        avg = combine(self.readings[-window:])
        return {
            "turns": [round(float(t), 5) for t in self.turns],
            "kind": self.kind,
            "started": self.started,
            "readings": len(self.readings),
            "good": sum(1 for r in self.readings if r.ok),
            "average": avg.to_json() if avg else None,
        }


@dataclass
class SessionOptions:
    window: int = 10  # readings averaged per segment (the newest)
    min_readings: int = 3  # before a segment counts
    tolerance: float = 0.02  # fraction of R
    probe_sixteenths: int = 2  # probe size (1/8 turn)
    radius_change_warn: float = 0.3
    expected_obstruction: float | None = None  # the scope's (Settings -> Equipment)


class CollimationSession:
    def __init__(
        self,
        opts: SessionOptions | None = None,
        started: float | None = None,
        profile: Profile | None = None,
        element: str | None = None,
    ) -> None:
        self.opts = opts or SessionOptions()
        self.profile = profile or profile_for("classical-cassegrain")
        self.element: Element = self.profile.element(element)
        t = time.time() if started is None else started
        self.started = t
        self.segments: list[Segment] = [Segment(np.zeros(3), "start", t)]
        self.history: list[dict[str, float]] = []  # per reading: t, magnitude (chart)

    # --- recording ------------------------------------------------------------------------

    def add(self, r: Reading) -> None:
        """Into the newest segment that began before the reading was taken."""
        seg = self.segments[-1]
        if r.time:
            for s in reversed(self.segments):
                if s.started <= r.time:
                    seg = s
                    break
        seg.readings.append(r)
        if r.ok:
            self.history.append({"t": r.time or time.time(), "m": r.magnitude})

    def record(
        self, turns: list[float] | NDArray[np.float64], kind: str, at: float | None = None
    ) -> None:
        t = np.asarray(turns, dtype=float)
        if t.shape != (3,):
            raise ValueError("turns must be three numbers (A, B, C)")
        self.segments.append(Segment(t, kind, time.time() if at is None else at))

    def undo(self) -> bool:
        """Forget the last recorded turn (its readings go back to the previous segment)."""
        if len(self.segments) < 2:
            return False
        last = self.segments.pop()
        self.segments[-1].readings.extend(last.readings)
        return True

    # --- derived --------------------------------------------------------------------------

    def average(self, seg: Segment) -> Average | None:
        return combine(seg.readings[-self.opts.window :])

    def _ready(self, seg: Segment) -> Average | None:
        a = self.average(seg)
        return a if a is not None and a.n >= self.opts.min_readings else None

    def steps(self) -> list[Step]:
        out: list[Step] = []
        anchor: Average | None = None
        acc = np.zeros(3)
        for seg in self.segments:
            acc = acc + seg.turns
            a = self._ready(seg)
            if a is None:
                continue
            if anchor is not None and np.any(acc):
                out.append(Step(acc.copy(), a.offset - anchor.offset))
            anchor, acc = a, np.zeros(3)
        return out

    def response(self) -> Response | None:
        return fit_response(self.steps())

    def current(self) -> Average | None:
        """Average of the newest segment, or None while there is no star: the newest
        ``min_readings`` frames all failed, or fewer than half of the window measured (a stray
        reading among failures is not shown as the offset)."""
        win = self.segments[-1].readings[-self.opts.window :]
        if self.star_lost():
            return None
        good = sum(1 for r in win if r.ok)
        if win and good * 2 < len(win):
            return None
        return self.average(self.segments[-1])

    def star_lost(self) -> bool:
        recent = self.segments[-1].readings[-self.opts.min_readings :]
        return bool(recent) and not any(r.ok for r in recent)

    def total_turns(self) -> NDArray[np.float64]:
        return np.sum([s.turns for s in self.segments], axis=0)

    def guide(self) -> dict[str, Any]:
        """What to do next: phase + instruction (+ the probe to make)."""
        cur = self.current()
        need = self.opts.min_readings
        resp = self.response()
        if cur is None and self.segments[-1].readings:
            return {
                "phase": "no-star",
                "text": "No defocused star in view: point at a bright star, defocus it and "
                "centre it.",
            }
        if cur is None or cur.n < need:
            n = cur.n if cur else 0
            return {"phase": "wait", "text": f"Waiting for readings ({n}/{need})."}
        if resp is not None:
            return {"phase": "calibrated", "text": "Calibrated: follow the advice."}
        steps = self.steps()
        probe = self.opts.probe_sixteenths
        frac = fraction_text(probe)
        cw = f"clockwise ({self.element.seen_from})"
        if not steps:
            return {
                "phase": "probe-a",
                "text": f"Turn screw A {frac} turn {cw}, then record it.",
                "probe": [probe / 16, 0, 0],
            }
        last = steps[-1]
        small = float(np.hypot(*last.delta)) < max(
            0.01, 4 * (cur.se if math.isfinite(cur.se) else 0)
        )
        moved = SCREWS[int(np.argmax(np.abs(last.turns)))]
        if small:
            p = [0.0, 0.0, 0.0]
            p[SCREWS.index(moved)] = probe / 16
            return {
                "phase": "probe-a" if len(steps) == 1 else "probe-b",
                "text": f"That turn barely moved the shadow: turn {moved} another {frac} "
                f"{cw}, then record it.",
                "probe": p,
            }
        if spread(steps) < 0.3:
            nxt = "B" if moved != "B" else "C"
            p = [0.0, 0.0, 0.0]
            p[SCREWS.index(nxt)] = probe / 16
            return {
                "phase": "probe-b",
                "text": f"Turn screw {nxt} {frac} turn {cw}, then record it.",
                "probe": p,
            }
        return {"phase": "wait", "text": "Fitting the response…"}

    def advice(self) -> Advice | None:
        resp, cur = self.response(), self.current()
        if resp is None or cur is None or cur.n < self.opts.min_readings:
            return None
        se = cur.se if math.isfinite(cur.se) else 0.0
        return limit(advise(cur.offset, resp, se, self.opts.tolerance), self.element)

    def warnings(self) -> list[str]:
        out: list[str] = []
        cur = self.segments[-1].readings
        if cur and cur[-1].ok:  # a lost star keeps no stale warnings
            out += cur[-1].warnings
        first = next((self._ready(s) for s in self.segments if self._ready(s)), None)
        now = self.current()
        if first and now and first.radius > 0:
            ch = now.radius / first.radius - 1
            if abs(ch) > self.opts.radius_change_warn:
                out.append(
                    f"The donut is {abs(ch):.0%} {'larger' if ch > 0 else 'smaller'} than at the "
                    "start: keep the focus fixed (through focus the response reverses: "
                    "recalibrate)."
                )
        eo = self.opts.expected_obstruction
        if eo and now and now.n >= self.opts.min_readings and abs(now.obstruction - eo) > 0.08:
            out.append(
                f"The shadow is {now.obstruction:.0%} of the disc, the scope's obstruction is "
                f"{eo:.0%}: "
                + ("defocus more (close to focus the shadow shrinks)." if now.obstruction < eo
                   else "check the obstruction in Settings -> Equipment.")
            )  # fmt: skip
        resp = self.response()
        if resp is not None and resp.residual > 0.35 and resp.steps >= 3:
            out.append(
                f"The steps fit the response poorly ({resp.residual:.0%}): check that the turns "
                "were recorded as made, or recalibrate."
            )
        return out

    def state(self) -> dict[str, Any]:
        resp, adv, cur = self.response(), self.advice(), self.current()
        last = next((r for s in reversed(self.segments) for r in reversed(s.readings)), None)
        return {
            "started": self.started,
            "segments": [s.to_json(self.opts.window) for s in self.segments],
            "current": cur.to_json() if cur else None,
            "last": last.to_json() if last else None,
            "response": resp.to_json() if resp else None,
            "advice": adv.to_json() if adv else None,
            "guide": self.guide(),
            "warnings": self.warnings(),
            "total_turns": [round(float(t), 5) for t in self.total_turns()],
            "history": self.history[-600:],
            "options": self.opts.__dict__,
            "profile": self.profile.to_json(),
            "element": self.element.key,
        }

    # --- log --------------------------------------------------------------------------------

    def log_json(self) -> dict[str, Any]:
        st = self.state()
        st.pop("history")
        st["version"] = SESSION_VERSION
        st["readings"] = [
            {**r.to_json(), "segment": i} for i, s in enumerate(self.segments) for r in s.readings
        ]
        return st

    def save(self, folder: Path) -> Path:
        d = folder / "collimation"
        d.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H%M%S", time.gmtime(self.started))
        p = d / f"{stamp}.collimate.json"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.log_json(), indent=1))
        tmp.replace(p)
        return p


def limit(a: Advice, el: Element) -> Advice:
    """Scale the advised turns down to the element's largest safe step (an SCT secondary: 1/8 turn);
    the rest follows after the next reading."""
    cap = el.max_sixteenths
    if a.collimated or cap is None or not a.turns:
        return a
    big = max(abs(t.turns) for t in a.turns)
    if big * 16 <= cap + 0.5:
        return a
    k = cap / 16 / big
    turns = [
        ScrewTurn(t.screw, t.turns * k, round(t.turns * k * 16), t.degrees * k,
                  first=t.first and abs(t.turns * k) >= DEADBAND)
        for t in a.turns
    ]  # fmt: skip
    return Advice(turns, False, a.reason + f" In steps of at most {fraction_text(cap)} turn.")
