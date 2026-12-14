"""Ephemeris packs for the web page: the Chebyshev fits reproduce the core within 1 % of the
phase-1 tolerances (CM 0.1 deg, P/De/Ds 0.01 deg, moon offsets 0.1 arcsec)."""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import numpy as np
import pytest
from astropy.time import Time

from derot.core.ephem import kernels
from derot.core.ephem.bodies import Planet
from derot.core.ephem.events import moon_offsets
from derot.core.ephem.geometry import planet_geometry
from derot.web.packs import Pack, build_pack, cheb_eval, cheb_fit, cheb_nodes, moon_depth

try:
    kernels.load_planetary()
    kernels.load_satellites(Planet.JUPITER)
    kernels.load_satellites(Planet.SATURN)
    HAVE_KERNELS = True
except kernels.KernelMissing:
    HAVE_KERNELS = False
needs_kernels = pytest.mark.skipif(not HAVE_KERNELS, reason="JPL kernels not downloaded")

GOLDEN = Path(__file__).parent / "data" / "web" / "golden.json"


def _ang(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def test_chebyshev_round_trip() -> None:
    x = cheb_nodes(14)
    c = cheb_fit(np.cos(3 * x) + x**2)  # 14 terms: truncation < 1e-9
    for v in np.linspace(-1, 1, 9):
        assert abs(cheb_eval(c, float(v)) - (np.cos(3 * v) + v**2)) < 1e-6


@needs_kernels
@pytest.mark.parametrize("planet", [Planet.JUPITER, Planet.SATURN, Planet.MARS, Planet.VENUS])
def test_pack_matches_core(planet: Planet, tmp_path: Path) -> None:
    start = float(Time("2026-03-01T00:00:00", scale="utc").jd)
    end = start + 12.0
    pk = Pack(build_pack(planet, start, end, tmp_path, "p"))
    rng = np.random.default_rng(1)
    times = rng.uniform(start, end, 60)
    worst: dict[str, float] = {}
    for jd in times:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            g = planet_geometry(planet, Time(float(jd), format="jd", scale="utc"))
        for s, v in g.cm_deg.items():
            worst["cm"] = max(worst.get("cm", 0.0), _ang(pk.value(f"cm_{s}", jd), v))
        for k, v in (("P", g.pole_pa_deg), ("blimb", g.bright_limb_pa_deg), ("ra", g.ra_deg)):
            worst[k] = max(worst.get(k, 0.0), _ang(pk.value(k, jd), v))
        for k, v in (("De", g.de_graphic_deg), ("Ds", g.ds_graphic_deg), ("dec", g.dec_deg),
                     ("phase", g.phase_angle_deg)):  # fmt: skip
            worst[k] = max(worst.get(k, 0.0), abs(pk.value(k, jd) - v))
        worst["eqd"] = max(worst.get("eqd", 0.0), abs(pk.value("eqd", jd) - g.eq_diameter_arcsec))
        if planet in (Planet.JUPITER, Planet.SATURN):
            arr = np.array([jd])
            offs, dz = moon_offsets(planet, arr), moon_depth(planet, arr)
            r_arcsec = g.eq_diameter_arcsec / 2.0
            for m, o in offs.items():
                if f"moon_{m}_x" not in pk.h["q"]:
                    continue
                for ax, v in (("x", o["x"][0]), ("y", o["y"][0])):
                    err = abs(pk.value(f"moon_{m}_{ax}", jd) - float(v)) * r_arcsec
                    worst["moon"] = max(worst.get("moon", 0.0), err)
                worst["depth"] = max(
                    worst.get("depth", 0.0), abs(pk.value(f"moon_{m}_z", jd) - float(dz[m][0]))
                )
    assert worst["cm"] < 1e-3
    assert worst["P"] < 1e-4 and worst["De"] < 1e-4 and worst["Ds"] < 1e-4
    assert worst["ra"] < 1e-4 and worst["dec"] < 1e-4
    assert worst["eqd"] < 1e-4 and worst["phase"] < 1e-3 and worst["blimb"] < 1e-2
    if "moon" in worst:
        assert worst["moon"] < 1e-3  # arcsec
        assert worst["depth"] < 1e-3  # radii


@needs_kernels
def test_pack_events_and_sidereal(tmp_path: Path) -> None:
    from derot.core.ephem.events import moon_events

    start = float(Time("2026-01-17T00:00:00", scale="utc").jd)
    pk = Pack(build_pack(Planet.JUPITER, start, start + 3, tmp_path, "j"))
    evs = [e for e in moon_events(Planet.JUPITER, start - 0.5, start + 3.5)
           if start <= e.start.jd_utc < start + 3]  # fmt: skip
    assert len([e for e in pk.h["events"] if e["k"] != "double-shadow"]) == len(evs)
    # GAST - formula: small and smooth (nutation + UT1-UTC), seconds
    v = [pk.value("dgast", start + d) for d in np.linspace(0, 3, 7)]
    assert all(abs(x) < 3.0 for x in v)


def test_golden_file_is_consistent() -> None:
    """The committed golden values carry their packs (the browser tests read both)."""
    g = json.loads(GOLDEN.read_text())
    for case in g["cases"]:
        pack = GOLDEN.parent / "packs" / f"{case['pack']}.json"
        assert pack.exists() and pack.with_suffix(".bin").exists()
        assert len(case["geometry"]) >= 10 and len(case["sites"]) == 3
