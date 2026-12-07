"""Belts and zones of a cylindrical map, named for the key beside the annotated map.

The brightness profile along latitude (median over the seen longitudes, smoothed by ~0.8 deg)
gives dark minima (belts) and bright maxima (zones). Each standard band takes the nearest
detected extremum of its kind within ``TOL`` degrees, so a faded belt is simply not named.
Polar regions are named where the map reaches beyond their latitude.

Nominal centres are planetographic and approximate: Jupiter after Rogers (1995), *The Giant
Planet Jupiter*, Saturn after the ALPO nomenclature. They only pick a name for a band that the
profile shows; they never place one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray
from scipy.signal import find_peaks

# (name, nominal centre latitude, "belt" | "zone")
NOMINAL: dict[str, list[tuple[str, float, str]]] = {
    "jupiter": [
        ("NNNTB", 43.0, "belt"), ("NNTZ", 40.0, "zone"), ("NNTB", 36.5, "belt"),
        ("NTZ", 31.0, "zone"), ("NTB", 26.5, "belt"), ("NTrZ", 20.5, "zone"),
        ("NEB", 14.0, "belt"), ("EZ", 0.0, "zone"), ("SEB", -14.5, "belt"),
        ("STrZ", -22.0, "zone"), ("STB", -29.0, "belt"), ("STZ", -34.0, "zone"),
        ("SSTB", -39.0, "belt"), ("SSTZ", -43.0, "zone"),
    ],
    "saturn": [
        ("NNTZ", 58.0, "zone"), ("NNTB", 52.0, "belt"), ("NTZ", 46.0, "zone"),
        ("NTB", 40.0, "belt"), ("NTrZ", 33.0, "zone"), ("NEB", 25.0, "belt"),
        ("EZ", 0.0, "zone"), ("SEB", -25.0, "belt"), ("STrZ", -33.0, "zone"),
        ("STB", -40.0, "belt"), ("STZ", -46.0, "zone"), ("SSTB", -52.0, "belt"),
        ("SSTZ", -58.0, "zone"),
    ],
}  # fmt: skip
POLAR_FROM = {"jupiter": 48.0, "saturn": 64.0}  # NPR / SPR beyond this latitude
TOL = 5.0  # degrees between a standard band and the detected one
PROMINENCE = 0.015  # of the median brightness


@dataclass(frozen=True)
class Band:
    name: str
    lat: float
    kind: str  # "belt" | "zone" | "region"


def luminance(bgr: NDArray[Any]) -> NDArray[np.float32]:
    a = np.asarray(bgr, np.float32)
    if a.ndim == 2:
        return a
    out = (0.0722 * a[..., 0] + 0.7152 * a[..., 1] + 0.2126 * a[..., 2]).astype(np.float32)
    return out


def bands(bgr: NDArray[Any], seen: NDArray[np.bool_], lat: NDArray[Any], planet: str) -> list[Band]:
    """Named belts, zones and polar regions found on a cylindrical map (rows = ``lat``),
    north first. Planets without a nomenclature table get none."""
    nominal = NOMINAL.get(planet.lower())
    lat = np.asarray(lat, float)
    if not nominal or lat.size < 8 or not seen.any():
        return []
    lum = luminance(bgr)
    ok = seen.mean(axis=1) > 0.3
    if ok.sum() < 4:
        return []
    prof = np.full(lat.size, np.nan, np.float32)
    for i in np.flatnonzero(ok):
        prof[i] = np.median(lum[i][seen[i]])
    deg_px = abs(float(lat[0] - lat[1]))
    rows = np.flatnonzero(ok)
    filled = np.interp(np.arange(lat.size), rows, prof[rows]).astype(np.float32)
    smooth = cv2.GaussianBlur(filled.reshape(-1, 1), (1, 0), 0.8 / deg_px).ravel()
    prom = PROMINENCE * float(np.median(prof[rows]))
    dist = max(1, round(2.5 / deg_px))
    found = {
        "belt": find_peaks(-smooth, prominence=prom, distance=dist)[0],
        "zone": find_peaks(smooth, prominence=prom, distance=dist)[0],
    }
    out: list[Band] = []
    for kind, idx in found.items():
        idx = idx[ok[idx]]
        pairs: list[tuple[float, str, int]] = sorted(
            (abs(float(lat[i]) - c), name, int(i))
            for name, c, k in nominal
            if k == kind
            for i in idx
            if abs(float(lat[i]) - c) <= TOL
        )
        names: set[str] = set()
        used: set[int] = set()
        for _, name, row in pairs:
            if name in names or row in used:
                continue
            names.add(name)
            used.add(row)
            out.append(Band(name, float(lat[row]), kind))
    # the EZ is wide and often holds an equatorial band: named at the equator when seen
    if not any(b.name == "EZ" for b in out) and ok[int(np.argmin(np.abs(lat)))]:
        out.append(Band("EZ", 0.0, "zone"))
    edge = POLAR_FROM.get(planet.lower(), 60.0)
    for sign, name in ((1, "NPR"), (-1, "SPR")):
        polar = ok & (sign * lat > edge + 4)
        if polar.sum() * deg_px >= 4:
            out.append(Band(name, float(np.median(lat[polar])), "region"))
    return sorted(out, key=lambda b: -b.lat)


__all__ = ["NOMINAL", "Band", "bands"]
