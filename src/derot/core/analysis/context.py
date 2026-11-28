"""Sky context of a stack: where the planet stood and what it showed at that moment."""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from astropy.time import Time

from derot.core.ephem.bodies import MOONS, Planet
from derot.core.ephem.geometry import Site, planet_geometry
from derot.core.ephem.kernels import timescale
from derot.core.measure.session import SessionSettings

_LATLON = re.compile(
    r"(\d{1,2}(?:\.\d+)?)\s*°?\s*([NS])\s*[,;/ ]\s*(\d{1,3}(?:\.\d+)?)\s*°?\s*([EW])", re.I
)
_AS_IN = re.compile(r"as in\s+([\w-]+/\d{4}-\d{2}-\d{2})", re.I)


def find_site(folder: Path) -> tuple[Site | None, str]:
    """Observer location: derot.toml [site] (nearest), else a 'NN.NN° N, EE.EE° E' line in the
    session's notes.md (following 'Setup as in <target>/<date>'), else [site] in the app's
    settings.toml. Returns (site, source)."""
    s = SessionSettings.load(folder)
    if s.site is not None:
        return s.site, "derot.toml"
    seen: set[Path] = set()
    for d in [folder, *list(folder.parents)[:3]]:
        notes = d / "notes.md"
        while notes.exists() and notes not in seen:
            seen.add(notes)
            text = notes.read_text(errors="ignore")
            m = _LATLON.search(text)
            if m:
                lat = float(m.group(1)) * (1 if m.group(2).upper() == "N" else -1)
                lon = float(m.group(3)) * (1 if m.group(4).upper() == "E" else -1)
                return Site(lat, lon), str(notes)
            ref = _AS_IN.search(text)
            if not ref:
                break
            notes = notes.parent.parent.parent / ref.group(1) / "notes.md"
    from derot.core.appdirs import support_dir, user_settings

    site = user_settings().get("site")
    if isinstance(site, dict) and "lat" in site and "lon" in site:
        return (
            Site(float(site["lat"]), float(site["lon"]), float(site.get("elevation_m", 0.0))),
            str(support_dir() / "settings.toml"),
        )
    return None, ""


@dataclass
class MoonState:
    name: str
    on_disc: bool  # transiting in front of the planet
    shadow_on_disc: bool
    hidden: bool  # occulted or eclipsed


@dataclass
class SkyContext:
    altitude_deg: float | None
    azimuth_deg: float | None
    airmass: float | None
    eq_diameter_arcsec: float
    phase_deg: float
    illuminated: float
    cm_deg: dict[str, float]
    ring_tilt_deg: float | None
    moons: list[MoonState] = field(default_factory=list)
    parallactic_deg: float | None = None

    @property
    def moon_on_disc(self) -> bool:
        return any(m.on_disc or m.shadow_on_disc for m in self.moons)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def airmass(alt_deg: float) -> float | None:
    """Kasten & Young (1989); None below the horizon."""
    if alt_deg <= 0:
        return None
    return float(1.0 / (math.sin(math.radians(alt_deg)) + 0.50572 * (alt_deg + 6.07995) ** -1.6364))


def parallactic_angle(ra_deg: float, dec_deg: float, time: Time, site: Site) -> float:
    """Position angle (deg, from north through east) of the direction to the zenith at the
    object: atmospheric dispersion spreads colours along it (blue toward the zenith)."""
    gast_h = float(timescale().from_astropy(time).gast)
    ha = math.radians((gast_h * 15.0 + site.lon_deg - ra_deg) % 360.0)
    lat, dec = math.radians(site.lat_deg), math.radians(dec_deg)
    q = math.atan2(math.sin(ha), math.tan(lat) * math.cos(dec) - math.sin(dec) * math.cos(ha))
    return math.degrees(q)


def alt_az(ra_deg: float, dec_deg: float, time: Time, site: Site) -> tuple[float, float]:
    """Geometric altitude/azimuth (no refraction) from apparent RA/Dec of date."""
    gast_h = float(timescale().from_astropy(time).gast)
    ha = math.radians((gast_h * 15.0 + site.lon_deg - ra_deg) % 360.0)
    lat, dec = math.radians(site.lat_deg), math.radians(dec_deg)
    sin_alt = math.sin(lat) * math.sin(dec) + math.cos(lat) * math.cos(dec) * math.cos(ha)
    alt = math.asin(max(-1.0, min(1.0, sin_alt)))
    az = math.atan2(
        -math.cos(dec) * math.sin(ha),
        math.sin(dec) * math.cos(lat) - math.cos(dec) * math.sin(lat) * math.cos(ha),
    )
    return math.degrees(alt), math.degrees(az) % 360.0


def sky_context(planet: Planet, time: Time, site: Site | None) -> SkyContext:
    g = planet_geometry(planet, time, site)
    alt = az = am = q = None
    if site is not None:
        alt, az = alt_az(g.ra_deg, g.dec_deg, time, site)
        am = airmass(alt)
        q = round(parallactic_angle(g.ra_deg, g.dec_deg, time, site), 2)
    ring = None
    if planet is Planet.SATURN:
        from derot.core.ephem.rings import saturn_rings

        ring = round(saturn_rings(g).b_earth_deg, 3)
    moons: list[MoonState] = []
    if planet in MOONS:
        from derot.core.ephem.moons import moon_positions

        _, mps = moon_positions(planet, time)
        moons = [
            MoonState(mp.name, mp.in_transit, mp.shadow is not None, mp.occulted or mp.eclipsed)
            for mp in mps
        ]
    return SkyContext(
        altitude_deg=None if alt is None else round(alt, 2),
        azimuth_deg=None if az is None else round(az, 2),
        airmass=None if am is None else round(am, 3),
        eq_diameter_arcsec=round(g.eq_diameter_arcsec, 3),
        phase_deg=round(g.phase_angle_deg, 3),
        illuminated=round(g.illuminated_fraction, 4),
        cm_deg={k: round(v, 2) for k, v in g.cm_deg.items()},
        ring_tilt_deg=ring,
        moons=moons,
        parallactic_deg=q,
    )
