"""Locate, download and load JPL SPK kernels.

Kernels live in ``$DEROT_KERNELS`` or ``~/Library/Application Support/derot/kernels``.
Satellite kernels are 1990-2040 excerpts (fetched with HTTP range requests, so only that slice
is downloaded).
"""

from __future__ import annotations

import os
import ssl
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from derot.core.ephem.bodies import Planet

PLANETARY_URL = "https://ssd.jpl.nasa.gov/ftp/eph/planets/bsp/de440s.bsp"
SAT_URL = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites/"
EXCERPT_START = "1989/12/01"
EXCERPT_END = "2041/02/01"


@dataclass(frozen=True)
class KernelSpec:
    filename: str
    source: str  # remote file name
    targets: tuple[int, ...]


SATELLITE_KERNELS: dict[Planet, list[KernelSpec]] = {
    Planet.MARS: [KernelSpec("mar099_1990_2040.bsp", "mar099.bsp", (401, 402, 499))],
    Planet.JUPITER: [KernelSpec("jup365_1990_2040.bsp", "jup365.bsp", (501, 502, 503, 504, 599))],
    Planet.SATURN: [
        KernelSpec(
            "sat441_1990_2040.bsp", "sat441.bsp", (601, 602, 603, 604, 605, 606, 607, 608, 699)
        )
    ],
    Planet.URANUS: [
        KernelSpec(f"ura111xl-{n}_1990_2040.bsp", f"ura111xl-{n}.bsp", (n,))
        for n in (701, 702, 703, 704, 705, 799)
    ],
    Planet.NEPTUNE: [KernelSpec("nep097_1990_2040.bsp", "nep097.bsp", (801, 899))],
}


class KernelMissing(FileNotFoundError):
    pass


def user_kernel_dir() -> Path:
    return Path.home() / "Library" / "Application Support" / "derot" / "kernels"


def bundled_kernel_dir() -> Path | None:
    """Kernels shipped inside AlachAstroSoft.app (PyInstaller puts data under sys._MEIPASS)."""
    base = getattr(sys, "_MEIPASS", None)
    if base and (Path(base) / "kernels" / "de440s.bsp").exists():
        return Path(base) / "kernels"
    return None


def kernel_dir() -> Path:
    """$DEROT_KERNELS, else your own kernel folder if it has kernels, else the app's bundle."""
    env = os.environ.get("DEROT_KERNELS")
    if env:
        return Path(env).expanduser()
    user = user_kernel_dir()
    if (user / "de440s.bsp").exists():
        return user
    return bundled_kernel_dir() or user


def _ssl_context() -> ssl.SSLContext:
    import certifi

    return ssl.create_default_context(cafile=certifi.where())


def download_all(progress: Any = print) -> None:
    """Download DE440s and the 1990-2040 satellite excerpts that are missing."""
    import certifi

    d = user_kernel_dir() if not os.environ.get("DEROT_KERNELS") else kernel_dir()
    d.mkdir(parents=True, exist_ok=True)
    de = d / "de440s.bsp"
    if not de.exists():
        progress(f"downloading {PLANETARY_URL}")
        with urllib.request.urlopen(PLANETARY_URL, context=_ssl_context()) as r:
            tmp = de.with_suffix(".part")
            tmp.write_bytes(r.read())
            tmp.rename(de)
    env = {**os.environ, "SSL_CERT_FILE": certifi.where()}
    for specs in SATELLITE_KERNELS.values():
        for spec in specs:
            out = d / spec.filename
            if out.exists():
                continue
            progress(f"excerpting {spec.source} {EXCERPT_START}..{EXCERPT_END}")
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "jplephem",
                    "excerpt",
                    "--targets",
                    ",".join(map(str, spec.targets)),
                    EXCERPT_START,
                    EXCERPT_END,
                    SAT_URL + spec.source,
                    str(out),
                ],
                check=True,
                env=env,
            )


def _require(path: Path) -> Path:
    if not path.exists():
        raise KernelMissing(f"{path} not found. Run `derot kernels download` first.")
    return path


@cache
def load_planetary() -> Any:
    from skyfield.api import load_file

    return load_file(str(_require(kernel_dir() / "de440s.bsp")))


@cache
def load_satellites(planet: Planet) -> tuple[Any, ...]:
    from skyfield.api import load_file

    return tuple(
        load_file(str(_require(kernel_dir() / s.filename)))
        for s in SATELLITE_KERNELS.get(planet, [])
    )


@cache
def timescale() -> Any:
    from skyfield.api import load

    return load.timescale(builtin=True)
