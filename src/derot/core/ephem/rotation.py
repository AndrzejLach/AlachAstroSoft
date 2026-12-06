"""Pole orientation and prime-meridian models.

IAU systems: Archinal et al. 2018 (Report of the IAU WGCCRE: 2015), Tables 2 and 3.
  alpha0, delta0: ICRF pole (deg); W: prime meridian angle (deg).
  d = TDB days since J2000.0, T = TDB Julian centuries since J2000.0.
Extra systems (Explanatory Supplement to the Astronomical Almanac, 1992/2013):
  Jupiter System I  W = 67.1  + 877.900 d
  Jupiter System II W = 43.3  + 870.270 d
  Saturn  System I  W = 227.2037 + 844.3 d
A feature-following system (e.g. the GRS) can be derived from System II with feature_system().

All W values are evaluated at the light-time-corrected epoch (t - delta/c).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from derot.core.ephem.bodies import Planet

_D2R = math.pi / 180.0


def _s(deg: float) -> float:
    return math.sin(deg * _D2R)


def _c(deg: float) -> float:
    return math.cos(deg * _D2R)


@dataclass(frozen=True)
class PoleW:
    ra_deg: float
    dec_deg: float
    w_deg: float  # IAU (System III for giants) prime meridian angle


def iau_pole_w(planet: Planet, d: float) -> PoleW:
    """IAU 2015 pole (ICRF) and W at ``d`` TDB days from J2000.0."""
    t = d / 36525.0
    if planet is Planet.MERCURY:
        m1 = 174.7910857 + 4.092335 * d
        m2 = 349.5821714 + 8.184670 * d
        m3 = 164.3732571 + 12.277005 * d
        m4 = 339.1643429 + 16.369340 * d
        m5 = 153.9554286 + 20.461675 * d
        w = (
            329.5988
            + 6.1385108 * d
            + 0.01067257 * _s(m1)
            - 0.00112309 * _s(m2)
            - 0.00011040 * _s(m3)
            - 0.00002539 * _s(m4)
            - 0.00000571 * _s(m5)
        )
        return PoleW(281.0103 - 0.0328 * t, 61.4155 - 0.0049 * t, w)
    if planet is Planet.VENUS:
        return PoleW(272.76, 67.16, 160.20 - 1.4813688 * d)
    if planet is Planet.MARS:
        ra = (
            317.269202
            - 0.10927547 * t
            + 0.000068 * _s(198.991226 + 19139.4819985 * t)
            + 0.000238 * _s(226.292679 + 38280.8511281 * t)
            + 0.000052 * _s(249.663391 + 57420.7251593 * t)
            + 0.000009 * _s(266.183510 + 76560.6367950 * t)
            + 0.419057 * _s(79.398797 + 0.5042615 * t)
        )
        dec = (
            54.432516
            - 0.05827105 * t
            + 0.000051 * _c(122.433576 + 19139.9407476 * t)
            + 0.000141 * _c(43.058401 + 38280.8753272 * t)
            + 0.000031 * _c(57.663379 + 57420.7517205 * t)
            + 0.000005 * _c(79.476401 + 76560.6495004 * t)
            + 1.591274 * _c(166.325722 + 0.5042615 * t)
        )
        w = (
            176.049863
            + 350.891982443297 * d
            + 0.000145 * _s(129.071773 + 19140.0328244 * t)
            + 0.000157 * _s(36.352167 + 38281.0473591 * t)
            + 0.000040 * _s(56.668646 + 57420.9295360 * t)
            + 0.000001 * _s(67.364003 + 76560.2552215 * t)
            + 0.000001 * _s(104.792680 + 95700.4387578 * t)
            + 0.584542 * _s(95.391654 + 0.5042615 * t)
        )
        return PoleW(ra, dec, w)
    if planet is Planet.JUPITER:
        ja = 99.360714 + 4850.4046 * t
        jb = 175.895369 + 1191.9605 * t
        jc = 300.323162 + 262.5475 * t
        jd = 114.012305 + 6070.2476 * t
        je = 49.511251 + 64.3000 * t
        ra = (
            268.056595
            - 0.006499 * t
            + 0.000117 * _s(ja)
            + 0.000938 * _s(jb)
            + 0.001432 * _s(jc)
            + 0.000030 * _s(jd)
            + 0.002150 * _s(je)
        )
        dec = (
            64.495303
            + 0.002413 * t
            + 0.000050 * _c(ja)
            + 0.000404 * _c(jb)
            + 0.000617 * _c(jc)
            - 0.000013 * _c(jd)
            + 0.000926 * _c(je)
        )
        return PoleW(ra, dec, 284.95 + 870.5360000 * d)
    if planet is Planet.SATURN:
        return PoleW(40.589 - 0.036 * t, 83.537 - 0.004 * t, 38.90 + 810.7939024 * d)
    if planet is Planet.URANUS:
        return PoleW(257.311, -15.175, 203.81 - 501.1600928 * d)
    if planet is Planet.NEPTUNE:
        n = 357.85 + 52.316 * t
        return PoleW(
            299.36 + 0.70 * _s(n), 43.46 - 0.51 * _c(n), 249.978 + 541.1397757 * d - 0.48 * _s(n)
        )
    raise ValueError(planet)


@dataclass(frozen=True)
class LongitudeSystem:
    """A prime-meridian definition. ``w0``/``rate`` None means "use the IAU model as is"."""

    name: str
    w0: float | None = None
    rate_deg_per_day: float | None = None

    def w(self, iau_w: float, d: float) -> float:
        if self.w0 is None or self.rate_deg_per_day is None:
            return iau_w
        return self.w0 + self.rate_deg_per_day * d


IAU = LongitudeSystem("IAU")
JUPITER_I = LongitudeSystem("I", 67.1, 877.900)
JUPITER_II = LongitudeSystem("II", 43.3, 870.270)
JUPITER_III = LongitudeSystem("III")
SATURN_I = LongitudeSystem("I", 227.2037, 844.3)
SATURN_III = LongitudeSystem("III")
# Venus' UV cloud tops super-rotate retrograde (the same sense as the solid body) once in about
# 4 days (~100 m/s at the equator; e.g. Del Genio & Rossow 1990, Khatuntsev et al. 2013). The
# 243-day IAU spin leaves the clouds smeared after an hour; this 4.0-day solid-body system is
# a model (real periods are 4-5 days and vary with latitude and time), zero = IAU W at J2000.
VENUS_CLOUDS = LongitudeSystem("Clouds", 160.20, -90.0)


def default_systems(planet: Planet) -> list[LongitudeSystem]:
    if planet is Planet.JUPITER:
        return [JUPITER_I, JUPITER_II, JUPITER_III]
    if planet is Planet.SATURN:
        return [SATURN_I, SATURN_III]
    if planet is Planet.VENUS:
        return [IAU, VENUS_CLOUDS]
    return [IAU]


def feature_system(
    name: str,
    base: LongitudeSystem,
    feature_lon_deg: float,
    epoch_d: float,
    drift_deg_per_day: float = 0.0,
) -> LongitudeSystem:
    """Longitude system that follows a drifting feature (e.g. Jupiter's Great Red Spot).

    The feature is at ``feature_lon_deg`` in ``base`` at ``epoch_d`` (TDB days from J2000) and
    drifts by ``drift_deg_per_day`` in ``base`` longitude. In the returned system the feature
    always sits at longitude 0, so CM(new) = CM(base) - feature longitude(base, d).
    ``base`` must have explicit w0/rate (e.g. Jupiter System II).
    """
    if base.w0 is None or base.rate_deg_per_day is None:
        raise ValueError("base system must define w0 and rate (e.g. JUPITER_II)")
    w0 = base.w0 - feature_lon_deg + drift_deg_per_day * epoch_d
    return LongitudeSystem(name, w0 % 360.0, base.rate_deg_per_day - drift_deg_per_day)
