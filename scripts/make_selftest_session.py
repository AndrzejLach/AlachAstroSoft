"""Write a small synthetic, unmeasured Jupiter session (6 stacks) for app self-tests, plus two
AVI captures (captures/) and a Venus UV + IR night (venus/AS_P25: UV stacks with an IR ghost).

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
    write_venus(out / "venus" / "AS_P25")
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


VENUS_NIGHT = {  # HHMM_T: filter (UV and IR in turns, the ghost grows as Venus sinks)
    "1840_0": "IR", "1842_0": "UV", "1844_0": "IR", "1846_0": "UV",
    "1848_0": "IR", "1850_0": "UV", "1852_0": "IR", "1854_0": "UV",
}  # fmt: skip


def write_venus(folder: Path) -> None:
    """Venus stacks as AS!3 writes them (raw + _conv twin), no filter in the names: UV stacks
    carry a copy of the planet's IR light shifted by dispersion (the ghost)."""
    import cv2
    import numpy as np

    folder.mkdir(parents=True, exist_ok=True)
    for k, (tag, flt) in enumerate(VENUS_NIGHT.items()):
        t = Time(f"2026-05-09T{tag[:2]}:{tag[2:4]}:00", scale="utc")
        g = planet_geometry(Planet.VENUS, t)
        m = Measurement(
            Planet.VENUS, t, "x", 120 + 0.3 * k, 124, 36, 0.0, False,
            g.apparent_flattening, g.pole_pa_deg,
        )  # fmt: skip
        opt = SynthOptions(
            width=240, height=240, bands=0, seed=k, noise=0.004,
            blur_sigma_px=1.6 if flt == "UV" else 2.2,
            phase_angle_deg=g.phase_angle_deg, bright_limb_pa_deg=g.bright_limb_pa_deg,
        )  # fmt: skip
        img = render(m, opt).astype(np.float32)
        if flt == "UV":
            ir = render(m, SynthOptions(**{**opt.__dict__, "blur_sigma_px": 2.2})).astype(
                np.float32
            )
            off = 18 + 2 * k
            shift = np.array([[1, 0, -off], [0, 1, -0.8 * off]], np.float32)
            img += 0.3 * cv2.warpAffine(ir, shift, (240, 240), flags=cv2.INTER_LINEAR)
        data = np.clip(img, 0, 65535).astype(np.uint16)
        for suffix in ("", "_conv"):
            tifffile.imwrite(folder / f"2026-05-09-{tag}-Venus_lapl6_ap24{suffix}.tif", data)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
