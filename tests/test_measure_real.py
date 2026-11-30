"""Phase 2 on the owner's sessions (skipped when the linked images are absent).

WinJUPOS outlines are placed by hand and sit 1-3 px off the limb on several nights (verified by
eye, docs/validation/phase-2.md), so centres are checked against our own edge data and against
WinJUPOS with that documented margin; radii and the image scale are checked tightly.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from derot.core.ephem.bodies import Planet
from derot.core.io.winjupos import read_ims
from derot.core.measure.batch import ImageJob, measure_session
from derot.core.measure.session import SessionSettings

TD = Path(__file__).parent.parent / "testdata"


def session(night: str, limit: int | None = None) -> tuple[list[ImageJob], dict[Path, object]]:
    n = TD / night
    planet = Planet.parse(n.parent.name)
    jobs, ref = [], {}
    for ims in sorted((n / "winjupos").glob("*.ims")):
        w = read_ims(ims)
        img = n / "raw" / Path((w.image_path or "").replace("\\", "/")).name
        if img.exists() and img not in ref:
            ref[img] = w
            jobs.append(ImageJob(img, planet, w.time, "winjupos"))
    return jobs[:limit], ref


def have(night: str) -> bool:
    return any((TD / night / "raw").glob("*.tif")) if (TD / night / "raw").exists() else False


@pytest.mark.skipif(not have("saturn/2026-11-08"), reason="images not linked")
def test_saturn_2026_11_08_session() -> None:
    jobs, ref = session("saturn/2026-11-08")
    res = measure_session(jobs, SessionSettings())
    assert len(res.measurements) == len(jobs) == 15 and not res.failures
    o = res.orientation
    assert o["source"] == "moons" and o["mirrored"] is True
    assert abs(math.remainder(o["rotation_deg"] - 3.9, 360)) < 0.8  # rings level: north ~3.9 deg
    assert 1 / res.px_per_arcsec == pytest.approx(0.1564, abs=0.0015)
    for p, m in res.measurements.items():
        w = ref[p]
        assert not m.needs_review
        assert abs(m.eq_radius_px / w.equatorial_radius - 1) < 0.005  # radius within 0.5%
        assert math.hypot(m.center_x - w.center_x, m.center_y - w.center_y) < 2.5


@pytest.mark.skipif(not have("jupiter/2026-03-08"), reason="images not linked")
def test_jupiter_2026_03_08_radius_and_scale() -> None:
    jobs, ref = session("jupiter/2026-03-08", limit=12)
    res = measure_session(jobs, SessionSettings())
    # Ganymede near the limb shows these stacks are NOT mirrored, just upside down, even though
    # WinJUPOS' mirror flag is set on them
    o = res.orientation
    assert o["source"] == "moons" and o["mirrored"] is False
    assert abs(math.remainder(o["rotation_deg"] - 180.0, 360)) < 10
    dr = [abs(m.eq_radius_px / ref[p].equatorial_radius - 1) for p, m in res.measurements.items()]
    assert np.mean(np.array(dr) < 0.005) >= 0.9
    assert sum(m.needs_review for m in res.measurements.values()) <= 1
    assert 1 / res.px_per_arcsec == pytest.approx(0.1548, abs=0.002)


@pytest.mark.skipif(
    not any((TD / "saturn/2026-11-08/winjupos").glob("*.png")), reason="WinJUPOS PNGs not linked"
)
def test_winjupos_outputs_skipped_and_oriented_on_their_own() -> None:
    from derot.core.ephem.table import guess_planet
    from derot.core.measure.batch import make_jobs
    from derot.core.measure.session import is_winjupos_derotated

    wj = TD / "saturn/2026-11-08/winjupos"
    pngs = sorted(wj.glob("*.png"))
    assert pngs and all(is_winjupos_derotated(p) for p in pngs)  # incl. _WS sharpened copies
    assert not any(is_winjupos_derotated(p) for p in (TD / "saturn/2026-11-08/raw").glob("*.tif"))
    # measured together with the stacks: two size groups, each with its own orientation
    tifs = sorted((TD / "saturn/2026-11-08/raw").glob("*.tif"))[:6]
    jobs, _ = make_jobs(tifs + pngs[:4], None, guess_planet)
    res = measure_session(jobs, SessionSettings())
    assert len(res.groups) == 2
    for p, m in res.measurements.items():
        if p.suffix == ".png":  # WinJUPOS output: true sky view, axis vertical
            assert m.mirrored is False
            assert abs(m.axis_angle_deg) < 1.0
        else:
            assert m.mirrored is True


N1127 = Path.home() / "Documents/Astrophotgraphy/2026/11-27/raw/saturnConv"


def _have_kernels() -> bool:
    from derot.core.ephem import kernels

    try:
        kernels.load_planetary()
        return True
    except kernels.KernelMissing:
        return False


@pytest.mark.skipif(
    not (any(N1127.glob("*.tif")) if N1127.exists() else False) or not _have_kernels(),
    reason="owner's 2026-11-27 night or the JPL kernels not on this machine",
)
def test_saturn_2026_11_27_orientation_is_consistent() -> None:
    """No bright moon in frame: the globe's shadow on the rings must decide, and every frame
    must get the same orientation (regression: frames came out mirrored/unmirrored mixed)."""
    from derot.core.ephem.table import guess_planet
    from derot.core.measure.batch import make_jobs

    jobs, _ = make_jobs(sorted(N1127.glob("*.tif"))[:10], None, guess_planet)
    res = measure_session(jobs, SessionSettings())
    assert res.orientation["source"] in ("moons", "ring shadow")
    assert res.orientation["mirrored"] is True
    rots = [m.rotation_deg for m in res.measurements.values()]
    assert all(m.mirrored for m in res.measurements.values())
    assert max(rots) - min(rots) < 5.0
