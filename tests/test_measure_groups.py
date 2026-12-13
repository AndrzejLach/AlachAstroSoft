"""An extra image size in a night takes the night's orientation unless it has its own moons."""

from __future__ import annotations

from types import SimpleNamespace

from astropy.time import Time

from derot.core.measure.batch import _adopt_orientation


def _jobs(*isos: str) -> list:  # type: ignore[type-arg]
    return [SimpleNamespace(time=Time(i)) for i in isos]


MAIN = (
    {"mirrored": False, "rotation_deg": 176.0, "source": "surface motion"},
    Time("2026-03-05T19:21").jd,
    Time("2026-03-05T20:24").jd,
)


def test_small_group_in_the_same_night_takes_the_nights_orientation() -> None:
    own = {"mirrored": False, "rotation_deg": -5.0, "source": "surface motion"}
    assert _adopt_orientation(own, MAIN, _jobs("2026-03-05T19:06", "2026-03-05T19:20"))
    assert _adopt_orientation({"source": "unknown"}, MAIN, _jobs("2026-03-05T19:10"))


def test_moons_another_night_or_an_unknown_main_keep_their_own() -> None:
    moons = {"mirrored": True, "rotation_deg": 10.0, "source": "moons"}
    assert not _adopt_orientation(moons, MAIN, _jobs("2026-03-05T19:10"))
    weak = {"mirrored": False, "rotation_deg": -5.0, "source": "surface motion"}
    assert not _adopt_orientation(weak, MAIN, _jobs("2026-03-08T19:10"))
    unknown_main = ({"source": "unknown"}, MAIN[1], MAIN[2])
    assert not _adopt_orientation(weak, unknown_main, _jobs("2026-03-05T19:10"))
