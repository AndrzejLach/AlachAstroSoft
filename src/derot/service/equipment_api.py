"""Equipment (Settings -> Equipment): scopes, cameras, setups and what follows from them.

GET  /api/equipment          everything + derived optics per setup + measured barlow + kinds
POST /api/equipment          {scopes, cameras, setups, active}: save the whole set
POST /api/equipment/active   {name}: switch the active setup
GET  /api/equipment/planets  ?setup=: each planet's diameter now and its size in px
GET  /api/equipment/catalog  ?brand=&q=: cameras to pick from (core/capture/camera_catalog.json)
"""

from __future__ import annotations

from typing import Any

from astropy.time import Time

from derot.core.capture.equipment import (
    COLOURS,
    SCOPE_KINDS,
    Equipment,
    EquipmentError,
    equipment_path,
    load_equipment,
    measured_summary,
    save_equipment,
)
from derot.service.api import ApiError


def _load() -> Equipment:
    try:
        return load_equipment()
    except EquipmentError as e:
        raise ApiError(422, str(e)) from e


def state(eq: Equipment | None = None) -> dict[str, Any]:
    eq = eq or _load()
    optics, measured = {}, {}
    for st in eq.setups:
        try:
            o = eq.optics(st.name)
        except EquipmentError:
            continue
        optics[st.name] = o.to_json()
        measured[st.name] = measured_summary(st.name, o.barlow)
    p = equipment_path()
    return {
        **eq.to_json(),
        "optics": optics,
        "measured": measured,
        "path": str(p),
        "saved": p.exists(),
        "configured": bool(eq.setups),
        "kinds": SCOPE_KINDS,
        "colours": COLOURS,
    }


def save(body: dict[str, Any]) -> dict[str, Any]:
    try:
        eq = Equipment.from_json(body)
        save_equipment(eq)
    except EquipmentError as e:
        raise ApiError(400, str(e)) from e
    return state(eq)


def activate(name: str) -> dict[str, Any]:
    eq = _load()
    if name not in {s.name for s in eq.setups}:
        raise ApiError(404, f"no setup named {name!r}")
    eq.active = name
    save_equipment(eq)
    return state(eq)


def planets(setup: str | None, time: str | None = None) -> dict[str, Any]:
    """Disc size in px (and altitude when a site is set) of every planet for a setup."""
    from derot.core.config import default_site
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.geometry import planet_geometry

    eq = _load()
    try:
        o = eq.optics(setup or None)
    except EquipmentError as e:
        raise ApiError(404, str(e)) from e
    from derot.core.analysis.context import alt_az

    t = Time(time) if time else Time.now()
    site = default_site()
    rows = []
    for p in Planet:
        g = planet_geometry(p, t, site)
        alt = alt_az(g.ra_deg, g.dec_deg, t, site)[0] if site is not None else None
        rows.append({
            "planet": p.value, "diameter_arcsec": round(g.eq_diameter_arcsec, 2),
            "disc_px": round(o.disc_px(g.eq_diameter_arcsec), 1),
            "altitude_deg": None if alt is None else round(alt, 1),
        })  # fmt: skip
    return {"setup": o.setup, "time": t.isot[:16] + "Z", "site": site is not None, "planets": rows}


def site_state() -> dict[str, Any]:
    from derot.core.config import config_path, default_site, site_source

    try:
        site = default_site()
    except (ValueError, KeyError) as e:
        raise ApiError(400, f"observing site in {config_path()}: {e}") from e
    return {
        "lat": None if site is None else site.lat_deg,
        "lon": None if site is None else site.lon_deg,
        "elevation_m": None if site is None else site.elevation_m,
        "source": site_source(),
        "path": str(config_path()),
    }


def save_site_api(body: dict[str, Any]) -> dict[str, Any]:
    from derot.core.config import save_site
    from derot.core.ephem.geometry import Site

    try:
        if body.get("clear"):
            save_site(None)
        else:
            save_site(
                Site(float(body["lat"]), float(body["lon"]), float(body.get("elevation_m") or 0))
            )
    except (KeyError, TypeError, ValueError) as e:
        raise ApiError(400, str(e)) from e
    return site_state()


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "GET" and path == "/api/site":
        return site_state()
    if method == "POST" and path == "/api/site":
        return save_site_api(body)
    if not path.startswith("/api/equipment"):
        return None
    if method == "GET" and path == "/api/equipment":
        return state()
    if method == "GET" and path == "/api/equipment/catalog":
        from derot.core.capture.camera_catalog import brands, find

        found = find(q.get("brand"), q.get("q", ""))
        return {"brands": brands(), "cameras": [c.to_json() for c in found]}
    if method == "GET" and path == "/api/equipment/planets":
        return planets(q.get("setup"), q.get("time"))
    if method == "POST" and path == "/api/equipment":
        return save(body)
    if method == "POST" and path == "/api/equipment/active":
        return activate(str(body.get("name", "")))
    return None
