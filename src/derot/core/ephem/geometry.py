"""Apparent geometry of a planet for an observer at a given UTC time.

Method (Explanatory Supplement to the Astronomical Almanac, 3rd ed., ch. 10; IAU WGCCRE 2015):
1. Apparent planet position from the observer: light-time iteration + stellar aberration +
   gravitational deflection (Skyfield, DE440s + JPL satellite kernels for the planet centre).
   The sub-observer point uses the light-time-corrected direction without aberration
   (matches JPL Horizons to < 0.001 deg); position angles use the apparent direction.
2. Pole (alpha0, delta0) and prime meridian W are evaluated at the emission time t - tau.
3. The direction planet -> observer (apparent, ICRF axes) is rotated into the body-fixed frame
   M = Rz(W) Rx(90 - delta0) Rz(90 + alpha0); its spherical angles give the sub-observer
   longitude (CM) and planetocentric latitude (De). Same for the Sun (Ds).
4. Position angles (pole P, bright limb) are measured from the north celestial pole of the true
   equator of date, eastward, which is the "north" an observer aligns an image to.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from astropy.time import Time
from numpy.typing import NDArray

from derot.core.ephem import kernels
from derot.core.ephem.bodies import PLANETS, Planet, PlanetData
from derot.core.ephem.rotation import LongitudeSystem, default_systems, iau_pole_w

AU_KM = 149_597_870.700
C_KM_S = 299_792.458
ARCSEC_PER_RAD = 180.0 / math.pi * 3600.0
J2000_TDB_JD = 2451545.0

Vec = NDArray[np.float64]


@dataclass(frozen=True)
class Site:
    """Observer location on Earth (WGS84). East longitude positive."""

    lat_deg: float
    lon_deg: float
    elevation_m: float = 0.0

    @classmethod
    def parse(cls, text: str) -> Site:
        parts = [float(p) for p in text.replace(" ", "").split(",")]
        if len(parts) not in (2, 3):
            raise ValueError("site must be 'lat,lon' or 'lat,lon,elevation_m'")
        return cls(*parts)


@dataclass(frozen=True)
class PlanetGeometry:
    planet: Planet
    time: Time  # UTC observation time
    site: Site | None
    light_time_s: float
    distance_au: float  # observer - planet (light-time corrected)
    sun_distance_au: float  # planet - Sun
    eq_diameter_arcsec: float
    polar_diameter_arcsec: float  # apparent (projected) polar diameter
    apparent_flattening: float
    cm_deg: dict[str, float]  # central meridian per longitude system
    de_centric_deg: float  # sub-observer latitude, planetocentric
    de_graphic_deg: float  # sub-observer latitude, planetographic (planetodetic)
    ds_centric_deg: float
    ds_graphic_deg: float
    sub_solar_lon_deg: dict[str, float]
    pole_pa_deg: float  # P: position angle of the north pole, from true-of-date north, eastward
    phase_angle_deg: float
    illuminated_fraction: float
    bright_limb_pa_deg: float  # position angle of the mid-point of the bright limb
    ra_deg: float  # apparent RA/Dec of the planet centre, true equator & equinox of date
    dec_deg: float
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def eq_radius_arcsec(self) -> float:
        return self.eq_diameter_arcsec / 2.0


@dataclass(frozen=True)
class _Context:
    """Intermediate vectors shared by geometry, moons and rings."""

    planet: Planet
    data: PlanetData
    t: Any  # Skyfield Time (observation)
    t_emit: Any  # Skyfield Time (emission, t - tau)
    observer: Any  # Skyfield vector function
    planet_vf: Any
    u_app: Vec  # unit vector observer -> planet, apparent (aberration + deflection), ICRF axes
    u_geo: Vec  # unit vector observer -> planet, light-time only (astrometric), ICRF axes
    distance_km: float
    body_matrix: Vec  # ICRF -> body-fixed (IAU W)
    pole_icrf: Vec
    sun_from_planet_km: Vec  # ICRF, at emission time
    date_matrix: Vec  # ICRF -> true equator & equinox of date
    north: Vec  # sky basis at the planet (true-of-date frame)
    east: Vec
    w_iau: float
    d_emit: float


def _rz(a: float) -> Vec:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, s, 0.0], [-s, c, 0.0], [0.0, 0.0, 1.0]])


def _rx(a: float) -> Vec:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, s], [0.0, -s, c]])


def body_matrix(ra_deg: float, dec_deg: float, w_deg: float) -> Vec:
    r = math.radians
    m: Vec = _rz(r(w_deg)) @ _rx(r(90.0 - dec_deg)) @ _rz(r(90.0 + ra_deg))
    return m


def _unit(v: Vec) -> Vec:
    out: Vec = v / np.linalg.norm(v)
    return out


def _lonlat(v: Vec) -> tuple[float, float]:
    """East longitude and latitude (deg) of a body-fixed vector."""
    u = _unit(v)
    return math.degrees(math.atan2(u[1], u[0])) % 360.0, math.degrees(math.asin(u[2]))


def centric_to_graphic(lat_c_deg: float, flattening: float) -> float:
    if flattening == 0.0 or abs(lat_c_deg) >= 90.0:
        return lat_c_deg
    k = (1.0 - flattening) ** 2
    return math.degrees(math.atan(math.tan(math.radians(lat_c_deg)) / k))


def _sky_basis(u_date: Vec) -> tuple[Vec, Vec]:
    ra = math.atan2(u_date[1], u_date[0])
    dec = math.asin(u_date[2] / np.linalg.norm(u_date))
    north = np.array([-math.sin(dec) * math.cos(ra), -math.sin(dec) * math.sin(ra), math.cos(dec)])
    east = np.array([-math.sin(ra), math.cos(ra), 0.0])
    return north, east


def position_angle(v_date: Vec, north: Vec, east: Vec) -> float:
    return math.degrees(math.atan2(float(v_date @ east), float(v_date @ north))) % 360.0


def planet_vector(planet: Planet) -> Any:
    """Skyfield vector function for the planet's centre (barycentre + satellite-kernel offset)."""
    eph = kernels.load_planetary()
    data = PLANETS[planet]
    if planet is Planet.MERCURY:
        return eph[199]
    bary = eph[data.barycenter_id]
    seg = satellite_segment(planet, data.naif_id)
    return bary if seg is None else bary + seg  # Venus = barycentre, Mars offset < 1 m


def satellite_segment(planet: Planet, naif_id: int) -> Any:
    """Segment barycentre -> ``naif_id`` from the planet's satellite kernels, or None.

    Excerpted kernels split coverage into several segments; Skyfield picks the right one per
    epoch when they are combined, so return a sum over all matching segments' kernel lookup.
    """
    data = PLANETS[planet]
    for k in kernels.load_satellites(planet):
        segs = [s for s in k.segments if s.target == naif_id and s.center == data.barycenter_id]
        if segs:
            return _MultiSegment(segs)
    return None


class _MultiSegment:
    """Wrap several SPK segments with the same centre/target but different time spans."""

    def __new__(cls, segs: list[Any]) -> Any:
        if len(segs) == 1:
            return segs[0]
        from skyfield.vectorlib import VectorFunction

        class Multi(VectorFunction):  # type: ignore[misc]
            center = segs[0].center
            target = segs[0].target

            def _at(self, t: Any) -> Any:
                # Excerpt summaries all claim the clipped range, but each segment only holds
                # data for part of it, so try them in turn.
                from skyfield.errors import EphemerisRangeError

                if np.ndim(t.tt) == 0:
                    err: Exception | None = None
                    for s in segs:
                        try:
                            return s._at(t)
                        except EphemerisRangeError as e:
                            err = e
                    assert err is not None
                    raise err
                # An array of times may span several segments: each takes the times it holds.
                n = len(t.tt)
                pos = np.full((3, n), np.nan)
                vel = np.full((3, n), np.nan)
                pending = np.arange(n)
                last: Exception | None = None
                for s in segs:
                    if not pending.size:
                        break
                    try:
                        p, v, _, _ = s._at(t[pending])
                        pos[:, pending], vel[:, pending] = p, v
                        pending = pending[:0]
                    except EphemerisRangeError as e:
                        last = e
                        out = np.asarray(e.time_mask, dtype=bool).reshape(-1)
                        inside = pending[~out]
                        if inside.size:
                            p, v, _, _ = s._at(t[inside])
                            pos[:, inside], vel[:, inside] = p, v
                        pending = pending[out]
                if pending.size:
                    assert last is not None
                    raise last
                return pos, vel, None, None

        return Multi()


def observer_vector(site: Site | None) -> Any:
    eph = kernels.load_planetary()
    earth = eph["earth"]
    if site is None:
        return earth
    from skyfield.api import wgs84

    return earth + wgs84.latlon(site.lat_deg, site.lon_deg, elevation_m=site.elevation_m)


def _context(planet: Planet, time: Time, site: Site | None) -> _Context:
    ts = kernels.timescale()
    t = ts.from_astropy(time)
    observer = observer_vector(site)
    planet_vf = planet_vector(planet)
    data = PLANETS[planet]

    astrometric = observer.at(t).observe(planet_vf)
    apparent = astrometric.apparent()
    tau_days = float(astrometric.light_time)
    t_emit = ts.tdb_jd(t.tdb - tau_days)
    d_emit = float(t_emit.tdb) - J2000_TDB_JD

    u_app = _unit(np.asarray(apparent.position.km, dtype=float))
    u_geo = _unit(np.asarray(astrometric.position.km, dtype=float))
    distance_km = float(astrometric.distance().km)

    pw = iau_pole_w(planet, d_emit)
    m = body_matrix(pw.ra_deg, pw.dec_deg, pw.w_deg)
    ra0, dec0 = math.radians(pw.ra_deg), math.radians(pw.dec_deg)
    pole = np.array(
        [math.cos(dec0) * math.cos(ra0), math.cos(dec0) * math.sin(ra0), math.sin(dec0)]
    )

    sun = kernels.load_planetary()["sun"]
    # Sun as seen from the planet at emission time: Sun -> planet light-time plus the
    # aberration caused by the planet's orbital velocity (first order, v/c).
    planet_at = planet_vf.at(t_emit)
    sun_astrometric = planet_at.observe(sun)
    sun_vec = np.asarray(sun_astrometric.position.km, dtype=float)
    v_planet = np.asarray(planet_at.velocity.km_per_s, dtype=float)
    sun_from_planet = (_unit(sun_vec) + v_planet / C_KM_S) * float(np.linalg.norm(sun_vec))

    date_m = np.asarray(t.M, dtype=float)
    north, east = _sky_basis(date_m @ u_app)
    return _Context(
        planet,
        data,
        t,
        t_emit,
        observer,
        planet_vf,
        u_app,
        u_geo,
        distance_km,
        m,
        pole,
        sun_from_planet,
        date_m,
        north,
        east,
        pw.w_deg,
        d_emit,
    )


def _longitude(lon_east: float, data: PlanetData) -> float:
    return lon_east % 360.0 if data.east_positive else (-lon_east) % 360.0


def planet_geometry(
    planet: Planet,
    time: Time,
    site: Site | None = None,
    systems: list[LongitudeSystem] | None = None,
) -> PlanetGeometry:
    ctx = _context(planet, time, site)
    return _geometry_from_context(ctx, time, site, systems)


def _geometry_from_context(
    ctx: _Context, time: Time, site: Site | None, systems: list[LongitudeSystem] | None
) -> PlanetGeometry:
    data = ctx.data
    f = data.flattening
    systems = systems if systems is not None else default_systems(ctx.planet)

    # Sub-observer point uses the light-time-corrected direction without aberration (the
    # convention of JPL Horizons' ObsSub-LON/LAT); position angles use the apparent sky.
    to_obs_body = ctx.body_matrix @ (-ctx.u_geo)
    lon_e, lat_c = _lonlat(to_obs_body)
    sun_body = ctx.body_matrix @ ctx.sun_from_planet_km
    slon_e, slat_c = _lonlat(sun_body)

    sign = 1.0 if data.east_positive else -1.0  # how a W change moves the planetographic longitude
    cm: dict[str, float] = {}
    sslon: dict[str, float] = {}
    for s in systems:
        dw = s.w(ctx.w_iau, ctx.d_emit) - ctx.w_iau
        cm[s.name] = (_longitude(lon_e, data) - sign * dw) % 360.0
        sslon[s.name] = (_longitude(slon_e, data) - sign * dw) % 360.0

    a, c = data.equatorial_radius_km, data.polar_radius_km
    eq_diam = 2.0 * math.asin(a / ctx.distance_km) * ARCSEC_PER_RAD
    cos_d = math.cos(math.radians(lat_c))
    e2 = 1.0 - (c / a) ** 2
    app_ratio = math.sqrt(1.0 - e2 * cos_d * cos_d)

    pole_pa = position_angle(ctx.date_matrix @ ctx.pole_icrf, ctx.north, ctx.east)
    sun_dir = _unit(ctx.sun_from_planet_km)
    obs_dir = -ctx.u_geo
    phase = math.degrees(math.acos(float(np.clip(sun_dir @ obs_dir, -1.0, 1.0))))
    limb_pa = position_angle(ctx.date_matrix @ sun_dir, ctx.north, ctx.east)

    u_date = ctx.date_matrix @ ctx.u_app
    ra = math.degrees(math.atan2(u_date[1], u_date[0])) % 360.0
    dec = math.degrees(math.asin(u_date[2]))

    return PlanetGeometry(
        planet=ctx.planet,
        time=time,
        site=site,
        light_time_s=(float(ctx.t.tdb) - float(ctx.t_emit.tdb)) * 86400.0,
        distance_au=ctx.distance_km / AU_KM,
        sun_distance_au=float(np.linalg.norm(ctx.sun_from_planet_km)) / AU_KM,
        eq_diameter_arcsec=eq_diam,
        polar_diameter_arcsec=eq_diam * app_ratio,
        apparent_flattening=1.0 - app_ratio,
        cm_deg=cm,
        de_centric_deg=lat_c,
        de_graphic_deg=centric_to_graphic(lat_c, f),
        ds_centric_deg=slat_c,
        ds_graphic_deg=centric_to_graphic(slat_c, f),
        sub_solar_lon_deg=sslon,
        pole_pa_deg=pole_pa,
        phase_angle_deg=phase,
        illuminated_fraction=(1.0 + math.cos(math.radians(phase))) / 2.0,
        bright_limb_pa_deg=limb_pa,
        ra_deg=ra,
        dec_deg=dec,
    )
