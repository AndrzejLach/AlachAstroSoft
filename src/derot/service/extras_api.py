"""Command-line features the app offers too (docs/design/ux-audit.md F22).

- ``POST /api/winjupos/import`` {folder, planet?}: WinJUPOS ``.ims`` measurements -> sidecars
  (as ``derot import-winjupos``); returns how many and why others were skipped.
- ``POST /api/refmaps/add`` {picture, planet, system, epoch?, lon_left?, lon_increasing?,
  lon_positive?, lat?, lat_top?, lat_bottom?}: your own map as a reference map
  (``derot refmaps add``).
- ``POST /api/night/preset/save`` {name, title?, description?, base?, values}: a user preset
  (``<presets dir>/<name>.toml``) on top of a built-in one; it then shows in every preset list.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from derot.service.api import ApiError


def import_winjupos_folder(folder: str, planet: str | None = None) -> dict[str, Any]:
    from derot.core.ephem.bodies import Planet
    from derot.core.ephem.table import guess_planet
    from derot.core.io.winjupos import read_ims
    from derot.core.measure.model import save_sidecar
    from derot.core.measure.session import import_winjupos

    root = Path(folder).expanduser()
    if not root.is_dir():
        raise ApiError(404, f"not a folder: {folder}")
    imported: list[str] = []
    skipped: list[str] = []
    for ims in sorted(root.rglob("*.ims")):
        try:
            w = read_ims(ims)
        except Exception as e:  # a damaged or foreign .ims never stops the rest
            skipped.append(f"{ims.name}: {e}")
            continue
        name = Path((w.image_path or "").replace("\\", "/")).name
        cands = list(root.rglob(name)) if name else []
        if not cands:
            skipped.append(f"{ims.name}: image {name or '?'} not found")
            continue
        img = cands[0]
        pl = Planet.parse(planet) if planet else guess_planet(img)
        if pl is None:
            skipped.append(f"{ims.name}: cannot tell the planet")
            continue
        save_sidecar(import_winjupos(ims, img, pl), img, None)
        imported.append(img.name)
    return {"imported": len(imported), "files": imported, "skipped": skipped}


def add_refmap(body: dict[str, Any]) -> dict[str, Any]:
    from derot.core.ephem.bodies import Planet
    from derot.core.simulate import refmaps

    pic = Path(str(body.get("picture", ""))).expanduser()
    if not pic.is_file():
        raise ApiError(404, f"not a file: {pic}")
    try:
        planet = Planet.parse(str(body["planet"]))
    except (KeyError, ValueError) as e:
        raise ApiError(400, f"planet: {e}") from e
    conv = refmaps.SourceConvention(
        str(body.get("system", "III")),
        str(body.get("lon_positive", "west")),
        str(body.get("lon_increasing", "left")),
        float(body.get("lon_left", 360.0)),
        str(body.get("lat", "planetographic")),
        float(body.get("lat_top", 90.0)),
        float(body.get("lat_bottom", -90.0)),
    )
    epoch = body.get("epoch") or None
    tif = refmaps.add_map(pic, planet, conv, epoch, title=body.get("title") or None)
    return {"map": str(tif)}


_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")


def save_preset(body: dict[str, Any]) -> dict[str, Any]:
    from derot.core.batch import presets as presets_mod

    name = str(body.get("name", "")).strip().lower().replace(" ", "-")
    if not _NAME.match(name):
        raise ApiError(400, "a preset name is letters, digits, - and _ (up to 40)")
    if name in presets_mod.BUILTIN:
        raise ApiError(400, f"{name} is a built-in preset; choose another name")
    base = str(body.get("base") or "series-20m")
    avail = presets_mod.available()
    if base not in avail:
        raise ApiError(404, f"no preset {base}")
    values: dict[str, Any] = {k: v for k, v in (body.get("values") or {}).items() if v is not None}
    values["title"] = str(body.get("title") or name)
    values["description"] = str(body.get("description") or f"Saved from the app (based on {base})")
    try:  # check before writing: unknown keys or bad values are refused
        presets_mod._coerce(values, avail[base])
    except (TypeError, ValueError) as e:
        raise ApiError(400, str(e)) from e
    base_vals = avail[base].to_dict()
    out = {**base_vals, **values, "name": name}
    d = presets_mod.presets_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{name}.toml"
    path.write_text(_toml(out), encoding="utf-8")
    return {"name": name, "file": str(path)}


def _toml(d: dict[str, Any]) -> str:
    def val(v: Any) -> str:
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, int | float):
            return repr(v)
        if isinstance(v, list | tuple):
            return "[" + ", ".join(val(x) for x in v) + "]"
        s = str(v).replace("\\", "\\\\").replace('"', '\\"')
        return f'"{s}"'

    lines = ["# Saved by AlachAstroSoft (Night → Save as preset)"]
    lines += [f"{k} = {val(v)}" for k, v in d.items() if v is not None and not isinstance(v, dict)]
    return "\n".join(lines) + "\n"


def routes(method: str, path: str, q: dict[str, str], body: dict[str, Any]) -> Any:
    if method == "POST" and path == "/api/winjupos/import":
        return import_winjupos_folder(str(body["folder"]), body.get("planet") or None)
    if method == "POST" and path == "/api/refmaps/add":
        return add_refmap(body)
    if method == "POST" and path == "/api/night/preset/save":
        return save_preset(body)
    return None
