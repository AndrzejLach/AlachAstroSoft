"""Telescope, camera and accessories: what the owner observes with, and what follows from it.

Stored in ``<support dir>/equipment.toml`` (several named setups, one active)::

    active = "C8 CC + ASI462MC"

    [[scope]]
    name = "GSO 8\" Classical Cassegrain"
    kind = "classical-cassegrain"
    aperture_mm = 203
    focal_mm = 2436
    obstruction = 0.33        # secondary diameter / aperture (optional)

    [[camera]]
    name = "ZWO ASI462MC"
    pixel_um = 2.9
    width_px = 1936
    height_px = 1096
    colour = "RGGB"           # Bayer pattern, or "mono"
    bit_depth = 12

    [[setup]]
    name = "C8 CC + ASI462MC"
    scope = "GSO 8\" Classical Cassegrain"
    camera = "ZWO ASI462MC"
    barlow = 1.5              # nominal factor; 0 or 1 = no barlow
    adc = true

A night folder can pin a setup (and change its barlow / ADC) in its ``derot.toml``::

    [equipment]
    setup = "C8 CC + ASI462MC"
    barlow = 2.0

Derived numbers (``Optics``) are textbook optics: effective focal length = focal length x barlow,
image scale = 206.265 x pixel [um] / EFL [mm] arcsec/px, Rayleigh limit 1.22 lambda / D at 550 nm,
Nyquist f-ratio = 2 x pixel / lambda. Atmospheric dispersion uses Edlen's (1966) refractivity of
standard air scaled to the site's pressure and temperature, times tan(zenith distance).
"""

from __future__ import annotations

import json
import math
import time
import tomllib
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from derot.core.appdirs import support_dir

EQUIPMENT_FILE = "equipment.toml"
MEASURED_FILE = "equipment-measured.jsonl"
ARCSEC_PER_RAD = 206264.806
SCOPE_KINDS = [
    "classical-cassegrain",
    "ritchey-chretien",
    "schmidt-cassegrain",
    "maksutov",
    "newtonian",
    "refractor",
    "other",
]
COLOURS = ["mono", "RGGB", "BGGR", "GRBG", "GBRG"]


class EquipmentError(ValueError):
    pass


@dataclass
class Scope:
    name: str
    aperture_mm: float
    focal_mm: float
    kind: str = "other"
    obstruction: float | None = None  # secondary / aperture diameter ratio

    def check(self) -> None:
        if not self.name.strip():
            raise EquipmentError("a scope needs a name")
        if self.aperture_mm <= 0 or self.focal_mm <= 0:
            raise EquipmentError(f"{self.name}: aperture and focal length must be positive")
        if self.obstruction is not None and not 0 <= self.obstruction < 0.8:
            raise EquipmentError(f"{self.name}: obstruction is a ratio between 0 and 0.8")
        if self.kind not in SCOPE_KINDS:
            raise EquipmentError(f"{self.name}: unknown kind {self.kind!r}")


@dataclass
class Camera:
    name: str
    pixel_um: float
    width_px: int = 0
    height_px: int = 0
    colour: str = "mono"  # Bayer pattern or "mono"
    bit_depth: int = 12
    brand: str | None = None  # from the catalog or the connected camera (None = typed in)
    model: str | None = None

    @property
    def bayer(self) -> str | None:
        return None if self.colour == "mono" else self.colour

    def check(self) -> None:
        if not self.name.strip():
            raise EquipmentError("a camera needs a name")
        if not 0.5 <= self.pixel_um <= 30:
            raise EquipmentError(f"{self.name}: pixel size {self.pixel_um} um is not plausible")
        if self.colour not in COLOURS:
            raise EquipmentError(f"{self.name}: colour must be one of {', '.join(COLOURS)}")
        if self.width_px < 0 or self.height_px < 0 or not 8 <= self.bit_depth <= 16:
            raise EquipmentError(f"{self.name}: bad sensor size or bit depth")


@dataclass
class Setup:
    name: str
    scope: str
    camera: str
    barlow: float = 0.0  # nominal factor; <= 1 = none
    adc: bool = False

    @property
    def barlow_factor(self) -> float:
        return self.barlow if self.barlow > 1.0 else 1.0


@dataclass
class Optics:
    """Everything that follows from one setup."""

    setup: str
    scope: Scope
    camera: Camera
    barlow: float  # 1 = none
    adc: bool
    efl_mm: float
    f_ratio: float
    arcsec_per_px: float
    rayleigh_arcsec: float
    dawes_arcsec: float
    nyquist_f_ratio: float  # f-ratio that samples the 550 nm diffraction limit at 2 px
    sampling: str  # under / good / over (planetary rule of thumb: f-ratio 3.5-7 x pixel um)
    fov_arcmin: tuple[float, float] | None

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("efl_mm", "f_ratio", "arcsec_per_px", "rayleigh_arcsec", "dawes_arcsec",
                  "nyquist_f_ratio"):  # fmt: skip
            d[k] = round(float(d[k]), 5 if k == "arcsec_per_px" else 3)
        d["fov_arcmin"] = [round(v, 2) for v in self.fov_arcmin] if self.fov_arcmin else None
        return d

    def disc_px(self, diameter_arcsec: float) -> float:
        return diameter_arcsec / self.arcsec_per_px


def optics(scope: Scope, camera: Camera, setup: Setup) -> Optics:
    b = setup.barlow_factor
    efl = scope.focal_mm * b
    scale = ARCSEC_PER_RAD * camera.pixel_um * 1e-3 / efl
    lam_mm = 550e-6
    f_ratio = efl / scope.aperture_mm
    rule = f_ratio / camera.pixel_um
    sampling = "under" if rule < 3.5 else "over" if rule > 7.0 else "good"
    fov = (
        (camera.width_px * scale / 60, camera.height_px * scale / 60)
        if camera.width_px and camera.height_px
        else None
    )
    return Optics(
        setup=setup.name,
        scope=scope,
        camera=camera,
        barlow=b,
        adc=setup.adc,
        efl_mm=efl,
        f_ratio=f_ratio,
        arcsec_per_px=scale,
        rayleigh_arcsec=1.22 * lam_mm / scope.aperture_mm * ARCSEC_PER_RAD,
        dawes_arcsec=116.0 / scope.aperture_mm,
        nyquist_f_ratio=2 * camera.pixel_um * 1e-3 / lam_mm,
        sampling=sampling,
        fov_arcmin=fov,
    )


# --- an example set (the testdata nights' equipment): tests and "Start from an example" ---------

EXAMPLE_SCOPE = Scope('GSO 8" Classical Cassegrain', 203.0, 2436.0, "classical-cassegrain")
EXAMPLE_CAMERA = Camera("ZWO ASI462MC", 2.9, 1936, 1096, "RGGB", 12)
EXAMPLE_SETUP = Setup("C8 CC + ASI462MC", EXAMPLE_SCOPE.name, EXAMPLE_CAMERA.name, 1.5, True)


NO_EQUIPMENT = (
    "no equipment set up yet: add a telescope, a camera and a setup in Settings -> Equipment"
)


@dataclass
class Equipment:
    scopes: list[Scope] = field(default_factory=list)
    cameras: list[Camera] = field(default_factory=list)
    setups: list[Setup] = field(default_factory=list)
    active: str = ""

    # --- lookups ---------------------------------------------------------------------------

    def scope(self, name: str) -> Scope:
        for s in self.scopes:
            if s.name == name:
                return s
        raise EquipmentError(f"no scope named {name!r}")

    def camera(self, name: str) -> Camera:
        for c in self.cameras:
            if c.name == name:
                return c
        raise EquipmentError(f"no camera named {name!r}")

    def setup(self, name: str | None = None) -> Setup:
        name = name or self.active
        for s in self.setups:
            if s.name == name:
                return s
        if not name and self.setups:
            return self.setups[0]
        if not self.setups:
            raise EquipmentError(NO_EQUIPMENT)
        raise EquipmentError(f"no setup named {name!r}")

    def optics(self, name: str | None = None, **override: Any) -> Optics:
        st = self.setup(name)
        if override:
            st = replace(st, **{k: v for k, v in override.items() if v is not None})
        return optics(self.scope(st.scope), self.camera(st.camera), st)

    def check(self) -> None:
        for kind, items in (("scope", self.scopes), ("camera", self.cameras),
                            ("setup", self.setups)):  # fmt: skip
            names = [i.name for i in items]
            dup = {n for n in names if names.count(n) > 1}
            if dup:
                raise EquipmentError(f"two {kind}s named {sorted(dup)[0]!r}")
        for s in self.scopes:
            s.check()
        for c in self.cameras:
            c.check()
        for st in self.setups:
            if not st.name.strip():
                raise EquipmentError("a setup needs a name")
            self.scope(st.scope)
            self.camera(st.camera)
            if st.barlow < 0 or st.barlow > 6:
                raise EquipmentError(f"{st.name}: barlow factor must be 0 (none) to 6")
        if self.active and self.active not in {s.name for s in self.setups}:
            raise EquipmentError(f"active setup {self.active!r} does not exist")

    # --- JSON (service) and TOML (file) ------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "scopes": [asdict(s) for s in self.scopes],
            "cameras": [asdict(c) for c in self.cameras],
            "setups": [asdict(s) for s in self.setups],
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Equipment:
        try:
            return cls(
                scopes=[Scope(**_known(Scope, s)) for s in d.get("scopes", d.get("scope", []))],
                cameras=[
                    Camera(**_known(Camera, c)) for c in d.get("cameras", d.get("camera", []))
                ],
                setups=[Setup(**_known(Setup, s)) for s in d.get("setups", d.get("setup", []))],
                active=str(d.get("active", "")),
            )
        except (TypeError, ValueError) as e:
            raise EquipmentError(f"bad equipment data: {e}") from e

    def to_toml(self) -> str:
        lines = ["# AlachAstroSoft equipment (Settings -> Equipment, or `derot equipment`)", ""]
        lines.append(f"active = {_toml(self.active)}")
        for table, items in (("scope", self.scopes), ("camera", self.cameras),
                             ("setup", self.setups)):  # fmt: skip
            for it in items:
                lines += ["", f"[[{table}]]"]
                for k, v in asdict(it).items():
                    if v is not None:
                        lines.append(f"{k} = {_toml(v)}")
        return "\n".join(lines) + "\n"


def _known(cls: Any, d: dict[str, Any]) -> dict[str, Any]:
    names = set(cls.__dataclass_fields__)
    return {k: v for k, v in d.items() if k in names}


def _toml(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(float(v)) if isinstance(v, float) else str(v)
    return json.dumps(str(v), ensure_ascii=False)  # JSON string escapes are valid TOML


def equipment_path() -> Path:
    return support_dir() / EQUIPMENT_FILE


def example_equipment() -> Equipment:
    """An 8" Cassegrain + ASI462MC set: for tests and as a starting point, never a default."""
    from copy import deepcopy

    # copies: callers edit the result, and the constants must not change with it
    return Equipment(
        [deepcopy(EXAMPLE_SCOPE)],
        [deepcopy(EXAMPLE_CAMERA)],
        [deepcopy(EXAMPLE_SETUP)],
        EXAMPLE_SETUP.name,
    )


def load_equipment(path: Path | None = None) -> Equipment:
    """The saved equipment; empty until the user sets some up (Settings -> Equipment)."""
    p = path or equipment_path()
    if not p.exists():
        return Equipment()
    try:
        eq = Equipment.from_json(tomllib.loads(p.read_text()))
    except (tomllib.TOMLDecodeError, OSError) as e:
        raise EquipmentError(f"{p}: {e}") from e
    eq.check()
    return eq


def save_equipment(eq: Equipment, path: Path | None = None) -> Path:
    eq.check()
    p = path or equipment_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(eq.to_toml())
    tmp.replace(p)
    return p


def session_optics(folder: Path | None, eq: Equipment | None = None) -> Optics | None:
    """The optics of a night folder: its derot.toml ``[equipment]`` (setup, barlow, adc), else
    the active setup. None when no setup is defined or the file is broken."""
    try:
        eq = eq or load_equipment()
        sec: dict[str, Any] = {}
        if folder is not None:
            for d in [folder, *list(folder.parents)[:4]]:
                f = d / "derot.toml"
                if f.exists():
                    sec = tomllib.loads(f.read_text()).get("equipment", {}) or {}
                    break
        if not eq.setups:
            return None
        return eq.optics(
            sec.get("setup") or None,
            barlow=float(sec["barlow"]) if "barlow" in sec else None,
            adc=bool(sec["adc"]) if "adc" in sec else None,
        )
    except (EquipmentError, tomllib.TOMLDecodeError, OSError, ValueError):
        return None


# --- what the nights say -------------------------------------------------------------------


def measured_barlow(o: Optics, arcsec_per_px: float) -> float:
    """The barlow factor that a measured image scale implies."""
    native = ARCSEC_PER_RAD * o.camera.pixel_um * 1e-3 / o.scope.focal_mm
    return native / arcsec_per_px


def record_scale(o: Optics, arcsec_per_px: float, folder: str, path: Path | None = None) -> None:
    """Remember a night's measured scale for this setup (the Equipment pane shows the median)."""
    p = path or support_dir() / MEASURED_FILE
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        rows = read_scales(p)
        rows = [r for r in rows if not (r["folder"] == folder and r["setup"] == o.setup)]
        rows.append({
            "setup": o.setup, "folder": folder, "time": round(time.time()),
            "arcsec_per_px": round(arcsec_per_px, 6),
            "barlow": round(measured_barlow(o, arcsec_per_px), 4), "barlow_nominal": o.barlow,
        })  # fmt: skip
        p.write_text("".join(json.dumps(r) + "\n" for r in rows[-500:]))
    except OSError:
        pass


def read_scales(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or support_dir() / MEASURED_FILE
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def measured_summary(setup: str, nominal: float, path: Path | None = None) -> dict[str, Any] | None:
    """Median measured barlow of a setup's nights with the same nominal barlow."""
    rows = [r for r in read_scales(path) if r["setup"] == setup
            and abs(float(r.get("barlow_nominal", 0)) - nominal) < 1e-6]  # fmt: skip
    if not rows:
        return None
    vals = sorted(float(r["barlow"]) for r in rows)
    scales = sorted(float(r["arcsec_per_px"]) for r in rows)
    mid = len(vals) // 2
    med = vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2
    sc = scales[mid] if len(scales) % 2 else (scales[mid - 1] + scales[mid]) / 2
    return {"nights": len(rows), "barlow": round(med, 3), "arcsec_per_px": round(sc, 5)}


def scale_check(o: Optics, arcsec_per_px: float, tolerance: float = 0.12) -> str | None:
    """A warning when the measured scale is far from the setup's (wrong setup or barlow)."""
    ratio = arcsec_per_px / o.arcsec_per_px
    if abs(ratio - 1) <= tolerance:
        return None
    return (
        f'Image scale {arcsec_per_px:.4f}"/px is {abs(ratio - 1):.0%} '
        f"{'coarser' if ratio > 1 else 'finer'} than setup {o.setup!r} gives "
        f'({o.arcsec_per_px:.4f}"/px): another barlow ({measured_barlow(o, arcsec_per_px):.2f}x '
        "would match) or another setup? Pick it in Settings -> Equipment or the folder's "
        "derot.toml."
    )


# --- atmospheric dispersion ----------------------------------------------------------------


def refractivity(
    wavelength_um: float, pressure_hpa: float = 1013.25, temp_c: float = 10.0
) -> float:
    """n - 1 of dry air (Edlen 1966 standard air, 15 C / 1013.25 hPa, scaled to P and T)."""
    s2 = (1.0 / wavelength_um) ** 2
    n_std = (8342.13 + 2406030.0 / (130.0 - s2) + 15997.0 / (38.9 - s2)) * 1e-8
    return n_std * (pressure_hpa / 1013.25) * (288.15 / (273.15 + temp_c))


def dispersion_arcsec(
    altitude_deg: float,
    blue_um: float = 0.47,
    red_um: float = 0.62,
    elevation_m: float = 0.0,
    temp_c: float = 10.0,
) -> float:
    """Spread between a blue and a red image of a point (arcsec) at that altitude, uncorrected.
    Defaults: centres of a colour camera's B and R bands."""
    alt = max(altitude_deg, 3.0)
    p = 1013.25 * math.exp(-elevation_m / 8434.0)
    dn = refractivity(blue_um, p, temp_c) - refractivity(red_um, p, temp_c)
    return dn / math.tan(math.radians(alt)) * ARCSEC_PER_RAD


def dispersion_check(
    o: Optics, spread_px: list[float], altitudes: list[float], elevation_m: float = 0.0
) -> tuple[dict[str, Any], str | None]:
    """Measured R-B spread vs what the atmosphere gives at those altitudes. With an ADC the
    spread should be a small part of it; without one it should roughly match."""
    if not spread_px or not altitudes:
        return {}, None
    meas = sorted(spread_px)[len(spread_px) // 2] * o.arcsec_per_px
    pred = sorted(dispersion_arcsec(a, elevation_m=elevation_m) for a in altitudes)[
        len(altitudes) // 2
    ]
    info = {
        "predicted_arcsec": round(pred, 3),
        "predicted_px": round(pred / o.arcsec_per_px, 2),
        "measured_arcsec": round(meas, 3),
        "residual_share": round(meas / pred, 2) if pred > 0 else None,
        "adc": o.adc,
    }
    floor = max(2.0 * o.arcsec_per_px, 0.3)  # what channel alignment of a stack can resolve
    if o.adc and meas > floor and meas > 0.5 * pred:
        return info, (
            f'ADC: red and blue still sit {meas:.2f}" apart ({meas / pred:.0%} of the '
            f'{pred:.2f}" the atmosphere gives at this altitude): turn the ADC prisms further '
            "and keep its levelling mark toward the horizon. The channels are aligned anyway."
        )
    if not o.adc and pred > 2 * o.arcsec_per_px:
        return info, (
            f'No ADC: the atmosphere spreads red and blue by about {pred:.2f}" '
            f"({pred / o.arcsec_per_px:.1f} px) at this altitude; the channels are aligned "
            "before derotation, but an ADC would keep each channel sharper."
        )
    return info, None
