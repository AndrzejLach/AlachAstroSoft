"""Write a small synthetic, unmeasured Jupiter session (6 stacks) for app self-tests.

uv run python scripts/make_selftest_session.py <empty folder>
"""

from __future__ import annotations

import sys
from pathlib import Path

import tifffile
from astropy.time import Time

from derot.core.ephem.bodies import Planet
from derot.core.ephem.geometry import planet_geometry
from derot.core.measure.model import Measurement
from derot.core.measure.synth import SynthOptions, render


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for k in range(6):
        t = Time(f"2026-11-08T20:{30 + 2 * k:02d}:00", scale="utc")
        g = planet_geometry(Planet.JUPITER, t)
        m = Measurement(
            Planet.JUPITER,
            t,
            "x",
            240 + k * 0.5,
            236,
            120,
            4.0,
            False,
            g.apparent_flattening,
            g.pole_pa_deg,
        )
        img = render(m, SynthOptions(width=480, height=480, bands=6, noise=0.006, seed=k))
        tifffile.imwrite(
            out / f"2026-11-08-20{30 + 2 * k}_0-Jupiter_conv.tif", img, photometric="rgb"
        )
    print(out)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
