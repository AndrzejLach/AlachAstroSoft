"""Catalog of popular planetary cameras for Settings -> Equipment -> Cameras (camera_catalog.json).

Sensor, pixel size and bit depth follow the makers' pages; sizes are nominal and the Bayer pattern
is the sensor's usual one (information only: captures take theirs from the log or SER header).
Adding a camera from the connected camera gives exact values from its SDK.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from derot.core.capture.equipment import Camera

CATALOG = Path(__file__).with_name("camera_catalog.json")


@dataclass(frozen=True)
class CatalogCamera:
    brand: str
    vendor: str  # the app's driver (zwo, playerone, qhy, svbony, touptek)
    model: str
    name: str
    sensor: str
    pixel_um: float
    width_px: int
    height_px: int
    colour: str
    bit_depth: int

    def camera(self) -> Camera:
        return Camera(
            self.name, self.pixel_um, self.width_px, self.height_px, self.colour, self.bit_depth,
            brand=self.brand, model=self.model,
        )  # fmt: skip

    def to_json(self) -> dict[str, Any]:
        return dict(self.__dict__)


@cache
def catalog() -> tuple[CatalogCamera, ...]:
    data = json.loads(CATALOG.read_text())
    return tuple(CatalogCamera(**c) for c in data["cameras"])


def brands() -> list[str]:
    return list(dict.fromkeys(c.brand for c in catalog()))


def find(brand: str | None = None, query: str = "") -> list[CatalogCamera]:
    q = query.lower().replace(" ", "")
    return [
        c
        for c in catalog()
        if (not brand or c.brand.lower() == brand.lower())
        and (not q or q in (c.name + c.sensor).lower().replace(" ", ""))
    ]
