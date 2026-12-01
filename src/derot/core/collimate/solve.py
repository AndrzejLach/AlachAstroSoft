"""Screw turns that null the measured offset, with the sum of turns zero (focus stays put)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from derot.core.collimate.calibrate import SCREWS, Response, screw_vectors

DEADBAND = 1 / 128  # turns: below this, "leave it"


@dataclass
class ScrewTurn:
    screw: str
    turns: float  # exact, + = clockwise seen from behind
    sixteenths: int  # rounded to 1/16 turn
    degrees: float  # of screw rotation
    first: bool = False  # the largest: start here

    @property
    def direction(self) -> str:
        if self.sixteenths == 0 and abs(self.turns) < DEADBAND:
            return "leave"
        return "clockwise" if self.turns > 0 else "counter-clockwise"

    @property
    def label(self) -> str:
        if self.direction == "leave":
            return "leave it"
        n = abs(self.sixteenths)
        frac = fraction_text(n) if n else "< 1/16"
        arrow = "↻" if self.turns > 0 else "↺"
        return f"{arrow} {frac} turn ({abs(self.degrees):.0f}°)"

    def to_json(self) -> dict[str, object]:
        return {
            "screw": self.screw,
            "turns": round(self.turns, 5),
            "sixteenths": self.sixteenths,
            "degrees": round(self.degrees, 1),
            "direction": self.direction,
            "label": self.label,
            "first": self.first,
        }


def fraction_text(sixteenths: int) -> str:
    whole, rest = divmod(sixteenths, 16)
    g = math.gcd(rest, 16) if rest else 16
    part = f"{rest // g}/{16 // g}" if rest else ""
    return f"{whole} {part}".strip() if whole else part


@dataclass
class Advice:
    turns: list[ScrewTurn] = field(default_factory=list)
    collimated: bool = False
    reason: str = ""

    def vector(self) -> NDArray[np.float64]:
        return np.array([t.turns for t in self.turns]) if self.turns else np.zeros(3)

    def to_json(self) -> dict[str, object]:
        return {
            "turns": [t.to_json() for t in self.turns],
            "collimated": self.collimated,
            "reason": self.reason,
        }


def null_turns(offset: NDArray[np.float64], resp: Response) -> NDArray[np.float64]:
    """Exact turns (Σ = 0) that move the offset to zero under the fitted response."""
    o = complex(float(offset[0]), float(offset[1]))
    w = -o / resp.z
    v = w.conjugate() if resp.mirrored else w
    t: NDArray[np.float64] = (2.0 / 3.0) * (screw_vectors().T @ np.array([v.real, v.imag]))
    return t


def advise(
    offset: NDArray[np.float64],
    resp: Response,
    se: float = 0.0,
    tolerance: float = 0.02,
) -> Advice:
    mag = float(np.hypot(*offset))
    t = null_turns(offset, resp)
    big = int(np.argmax(np.abs(t)))
    turns = [
        ScrewTurn(
            SCREWS[i], float(t[i]), round(t[i] * 16), float(t[i] * 360.0),
            first=bool(i == big and abs(t[i]) >= DEADBAND),
        )
        for i in range(3)
    ]  # fmt: skip
    if mag <= tolerance:
        return Advice(turns, True, f"Offset {mag:.1%} is within the {tolerance:.0%} tolerance.")
    if se > 0 and mag <= 2 * se:
        return Advice(turns, True, f"Offset {mag:.1%} is within the seeing noise (±{se:.1%}).")
    if all(abs(x.turns) < DEADBAND for x in turns):
        return Advice(turns, True, "The correction is below 1/128 turn.")
    return Advice(turns, False, f"Offset {mag:.1%}: start with screw {SCREWS[big]}.")
