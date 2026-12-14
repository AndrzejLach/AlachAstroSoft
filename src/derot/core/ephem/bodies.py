"""Physical constants of the planets, rings and moons.

Radii: IAU WGCCRE 2015 report (Archinal et al. 2018, Celest. Mech. Dyn. Astr. 130:22), Table 1.
Saturn ring radii: French et al. 1993 / Cassini-era values (ring-plane radius, km).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Planet(Enum):
    MERCURY = "mercury"
    VENUS = "venus"
    MARS = "mars"
    JUPITER = "jupiter"
    SATURN = "saturn"
    URANUS = "uranus"
    NEPTUNE = "neptune"

    @classmethod
    def parse(cls, name: str) -> Planet:
        try:
            return cls(name.strip().lower())
        except ValueError:
            valid = ", ".join(p.value for p in cls)
            raise ValueError(f"unknown planet {name!r}; choose one of: {valid}") from None


@dataclass(frozen=True)
class PlanetData:
    naif_id: int
    barycenter_id: int
    equatorial_radius_km: float
    polar_radius_km: float
    # True for bodies whose planetographic longitude increases eastward (retrograde rotators)
    east_positive: bool = False

    @property
    def flattening(self) -> float:
        return 1.0 - self.polar_radius_km / self.equatorial_radius_km


PLANETS: dict[Planet, PlanetData] = {
    Planet.MERCURY: PlanetData(199, 1, 2440.53, 2438.26),
    Planet.VENUS: PlanetData(299, 2, 6051.8, 6051.8, east_positive=True),
    Planet.MARS: PlanetData(499, 4, 3396.19, 3376.20),
    Planet.JUPITER: PlanetData(599, 5, 71492.0, 66854.0),
    Planet.SATURN: PlanetData(699, 6, 60268.0, 54364.0),
    Planet.URANUS: PlanetData(799, 7, 25559.0, 24973.0, east_positive=True),
    Planet.NEPTUNE: PlanetData(899, 8, 24764.0, 24341.0),
}


@dataclass(frozen=True)
class MoonData:
    name: str
    naif_id: int
    radius_km: float
    albedo: float = 0.3  # geometric albedo (V), for the simulated image's brightness only


# Geometric albedos: NASA planetary satellite fact sheets; Saturn's icy moons from Verbiscer et al.
# (2007, Science 315, 815); Iapetus is two-faced (0.05-0.5), a middle value.
MOONS: dict[Planet, list[MoonData]] = {
    # Mars' moons: mean radii (Phobos 11.08 km, Deimos 6.2 km) and albedos from NASA's
    # Mars satellite fact sheet
    Planet.MARS: [MoonData("Phobos", 401, 11.08, 0.071), MoonData("Deimos", 402, 6.2, 0.068)],
    Planet.JUPITER: [
        MoonData("Io", 501, 1821.5, 0.63),
        MoonData("Europa", 502, 1560.8, 0.67),
        MoonData("Ganymede", 503, 2631.2, 0.43),
        MoonData("Callisto", 504, 2410.3, 0.22),
    ],
    Planet.SATURN: [
        MoonData("Mimas", 601, 198.2, 0.96),
        MoonData("Enceladus", 602, 252.1, 1.37),
        MoonData("Tethys", 603, 531.0, 1.23),
        MoonData("Dione", 604, 561.4, 1.0),
        MoonData("Rhea", 605, 763.5, 0.95),
        MoonData("Titan", 606, 2575.0, 0.22),
        MoonData("Hyperion", 607, 135.0, 0.3),
        MoonData("Iapetus", 608, 734.3, 0.25),
    ],
    Planet.URANUS: [
        MoonData("Ariel", 701, 578.9, 0.53),
        MoonData("Umbriel", 702, 584.7, 0.26),
        MoonData("Titania", 703, 788.9, 0.35),
        MoonData("Oberon", 704, 761.4, 0.31),
        MoonData("Miranda", 705, 235.8, 0.32),
    ],
    Planet.NEPTUNE: [MoonData("Triton", 801, 1352.6, 0.76)],
}


@dataclass(frozen=True)
class Ring:
    name: str
    inner_km: float
    outer_km: float


SATURN_RINGS: list[Ring] = [
    Ring("C", 74_658.0, 91_975.0),
    Ring("B", 91_975.0, 117_507.0),
    Ring("Cassini Division", 117_507.0, 122_340.0),
    Ring("A", 122_340.0, 136_780.0),
]
SATURN_RING_OUTER_KM = 136_780.0
