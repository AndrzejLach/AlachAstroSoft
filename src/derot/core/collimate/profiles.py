"""Collimation per telescope type: what is adjusted, from where, with which screws and precautions.

The screw response is learned from the two probe turns (calibrate.py), so the true screw layout,
the side you look from and any extra mirrors never enter the maths: a profile only changes the
words, the diagram, the probe size, the largest advised step and the checks around each turn.
The profile comes from the active setup's telescope type (Settings -> Equipment).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Element:
    key: str  # primary | secondary
    title: str  # "Primary mirror"
    view: str  # behind | front: where you stand; turn directions are as seen from there
    diagram: str  # caption of the screw diagram
    hardware: str
    each_turn: str  # how to turn safely
    probe_sixteenths: int = 2  # calibration probe size
    max_sixteenths: int | None = None  # largest single advised turn (None = no limit)
    push_pull: bool = False
    locks: bool = False
    note: str = ""  # shown with the advice

    @property
    def seen_from(self) -> str:
        return "seen from behind the telescope" if self.view == "behind" else "seen from the front"


@dataclass(frozen=True)
class Profile:
    kind: str
    title: str
    supported: bool
    elements: tuple[Element, ...] = ()
    before: tuple[str, ...] = ()  # checklist before the star test
    obstruction: float | None = None  # typical, used when the scope has none set
    reason: str = ""  # why not supported
    extra: dict[str, Any] = field(default_factory=dict)

    def element(self, key: str | None = None) -> Element:
        for e in self.elements:
            if e.key == key:
                return e
        return self.elements[0]

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        for e in d["elements"]:
            e["seen_from"] = (
                "seen from behind the telescope"
                if e["view"] == "behind"
                else ("seen from the front")
            )
        return d


COOL = "Let the telescope cool to the night air (30-60 min) and pick a bright star high in the sky."
CENTRE = "Centre the defocused star in the camera; re-centre it after every turn."

_PRIMARY_PUSH_PULL = Element(
    "primary", "Primary mirror", "behind", "Primary cell seen from behind",
    "3 push-pull pairs at the back of the tube",
    "In each pair, back off one screw before tightening the other; leave both snug.",
    push_pull=True,
)  # fmt: skip

PROFILES: dict[str, Profile] = {
    "newtonian": Profile(
        "newtonian", "Newtonian", True,
        (
            Element(
                "primary", "Primary mirror", "behind", "Primary cell seen from behind",
                "3 collimation knobs and 3 locking screws",
                "Loosen the locking screws a little before turning a knob; tighten them gently "
                "when done (check that the reading did not move).",
                locks=True,
            ),
        ),
        (
            "Collimate with a laser or Cheshire first: secondary centred under the focuser and "
            "aimed at the primary's centre mark.",
            COOL,
            CENTRE,
        ),
        obstruction=0.25,
    ),
    "schmidt-cassegrain": Profile(
        "schmidt-cassegrain", "Schmidt-Cassegrain", True,
        (
            Element(
                "secondary", "Secondary mirror (on the corrector)", "front",
                "Secondary holder seen from the front",
                "3 screws on the secondary holder, no centre bolt",
                "Turn one screw at a time, at most 1/8 turn. Never loosen all three: if a screw "
                "gets loose, tighten the other two instead.",
                probe_sixteenths=1, max_sixteenths=2,
                note="Each turn moves the star: re-centre it with the hand controller before "
                "the next reading.",
            ),
        ),
        (COOL, CENTRE, "Use the camera at the focus you image with (diagonal out if possible)."),
        obstruction=0.34,
    ),
    "maksutov": Profile(
        "maksutov", "Maksutov-Cassegrain", True,
        (_PRIMARY_PUSH_PULL,),
        (
            "Check that your Maksutov has collimation screws at the back: many small Maks have "
            "none and are collimated at the factory.",
            COOL,
            CENTRE,
        ),
        obstruction=0.30,
    ),
    "classical-cassegrain": Profile(
        "classical-cassegrain", "Classical Cassegrain", True,
        (
            _PRIMARY_PUSH_PULL,
            Element(
                "secondary", "Secondary mirror", "front", "Secondary holder seen from the front",
                "3 tilt screws around a centre bolt",
                "Loosen one screw a little and tighten the opposite ones; the centre bolt stays "
                "put.",
                probe_sixteenths=1, max_sixteenths=4,
            ),
        ),
        (COOL, CENTRE),
        obstruction=0.33,
    ),
    "ritchey-chretien": Profile(
        "ritchey-chretien", "Ritchey-Chrétien", True,
        (
            Element(
                "secondary", "Secondary mirror", "front", "Secondary holder seen from the front",
                "3 tilt screws around a centre bolt",
                "Loosen one screw a little and tighten the opposite ones; the centre bolt stays "
                "put.",
                probe_sixteenths=1, max_sixteenths=4,
                note="Centre the donut with the secondary first (star on axis).",
            ),
            Element(
                "primary", "Primary mirror", "behind", "Primary cell seen from behind",
                "3 push-pull pairs at the back of the tube",
                "In each pair, back off one screw before tightening the other; leave both snug.",
                push_pull=True,
                note="The primary sets the field: judge it with stars at the edge of the field "
                "(equal shapes in every corner), then re-centre the donut with the secondary.",
            ),
        ),
        (COOL, CENTRE),
        obstruction=0.45,
    ),
    "refractor": Profile(
        "refractor", "Refractor", False,
        reason="Refractors are not supported: they have no central obstruction, so a defocused "
        "star is a disc without the shadow this method measures. Most refractors are collimated "
        "at the factory; a lens cell with push-pull screws needs a star test by eye.",
    ),
    "other": Profile(
        "other", "Other", False,
        reason="Set the telescope type (Newtonian, Schmidt-Cassegrain, Maksutov, Classical "
        "Cassegrain or Ritchey-Chrétien) in Settings -> Equipment -> Scopes.",
    ),
}  # fmt: skip

NO_SETUP = "Set up your telescope first: Settings -> Equipment (a scope, a camera and a setup)."


def profile_for(kind: str | None) -> Profile:
    return PROFILES.get(kind or "other", PROFILES["other"])
