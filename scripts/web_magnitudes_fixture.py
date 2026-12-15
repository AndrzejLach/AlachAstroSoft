"""Saturn + Uranus magnitudes (Skyfield) with the core's sub-latitudes, for the browser test.

Writes tests/data/web/magnitudes.json. Run: uv run python scripts/web_magnitudes_fixture.py
"""

import json
import random

from astropy.time import Time
from skyfield.api import load
from skyfield.magnitudelib import planetary_magnitude

from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.kernels import load_planetary


def main() -> None:
    ts = load.timescale()
    eph = load_planetary()
    earth = eph["earth"]
    random.seed(7)
    rows = []
    for p, key in [("saturn", "saturn barycenter"), ("uranus", "uranus barycenter")]:
        for _ in range(30):
            jd = 2458849.5 + random.random() * 4748
            mag = float(planetary_magnitude(earth.at(ts.tt_jd(jd)).observe(eph[key])))
            g = planet_geometry(Planet(p), Time(jd, format="jd", scale="tt"))
            cen = p == "saturn"  # the page passes Saturn's sub-latitudes planetocentric
            ds = g.ds_centric_deg if cen else g.ds_graphic_deg
            de = g.de_centric_deg if cen else g.de_graphic_deg
            rows.append(
                [
                    p,
                    round(jd, 6),
                    round(g.sun_distance_au, 8),
                    round(g.distance_au, 8),
                    round(g.phase_angle_deg, 5),
                    round(ds, 4),
                    round(de, 4),
                    round(mag, 4),
                ]
            )
    with open("tests/data/web/magnitudes.json", "w") as f:
        json.dump(rows, f, indent=0)
    print(len(rows), "rows")


if __name__ == "__main__":
    main()
