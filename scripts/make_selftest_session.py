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
    write_captures(out / "captures")
    print(out)


def write_captures(folder: Path, n_frames: int = 40) -> None:
    """Two small synthetic AVI captures (a jittering disc with belts) for the Stack tab."""
    import cv2
    import numpy as np

    from derot.core.io.avi import write_avi

    folder.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(0)
    yy, xx = np.mgrid[0:200, 0:200].astype(np.float32)
    disc = np.clip(60.5 - np.hypot(xx - 100, yy - 100), 0, 1)
    planet = 8 + disc * (150 + 40 * np.sin(yy / 4.0) + 20 * np.sin(xx / 6.0 + yy / 9.0))
    for stamp in ("2026-11-08-2030_0", "2026-11-08-2034_0"):
        frames = []
        for i in range(n_frames):
            dx, dy = rng.normal(0, 2, 2)
            m = np.array([[1, 0, dx], [0, 1, dy]], np.float32)
            f = cv2.warpAffine(planet.astype(np.float32), m, (200, 200), flags=cv2.INTER_CUBIC)
            f = cv2.GaussianBlur(f, (0, 0), 0.8 + 0.5 * (i % 3)) + rng.normal(0, 2, f.shape)
            g = np.clip(f, 0, 255).astype(np.uint8)
            frames.append(np.stack([g, g, (g * 0.9).astype(np.uint8)], -1))
        write_avi(folder / f"{stamp}-Jupiter.AVI", frames, fps=30.0)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
