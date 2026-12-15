"""Saturn + Uranus magnitudes (Skyfield) with the core's sub-latitudes -> tests/data/web/magnitudes.json (browser test).

Run: uv run python scripts/web_magnitudes_fixture.py
"""

import json
import random

from astropy.time import Time
from skyfield.api import load
from skyfield.magnitudelib import planetary_magnitude

from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.ephem.kernels import load_planetary

ts = load.timescale()
eph = load_planetary()
earth, sun = eph["earth"], eph["sun"]
random.seed(7)
rows = []
for p, key in [("saturn", "saturn barycenter"), ("uranus", "uranus barycenter")]:
    for _ in range(30):
        jd = 2458849.5 + random.random() * 4748
        t = ts.tt_jd(jd)
        mag = float(planetary_magnitude(earth.at(t).observe(eph[key])))
        g = planet_geometry(Planet(p), Time(jd, format="jd", scale="tt"))
        cen = p == "saturn"
        rows.append(
            [
                p,
                round(jd, 6),
                round(g.sun_distance_au, 8),
                round(g.distance_au, 8),
                round(g.phase_angle_deg, 5),
                round(g.ds_centric_deg if cen else g.ds_graphic_deg, 4),
                round(g.de_centric_deg if cen else g.de_graphic_deg, 4),
                round(mag, 4),
            ]
        )
json.dump(rows, open("tests/data/web/magnitudes.json", "w"), indent=0)
print(len(rows), rows[0], rows[-1])
