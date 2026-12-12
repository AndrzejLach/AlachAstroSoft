"""Camera catalog (core/capture/camera_catalog.json): valid, unique, one entry per brand."""

from typer.testing import CliRunner

from derot.cli.main import app
from derot.core.capture.camera_catalog import brands, catalog, find
from derot.core.capture.equipment import Equipment, Scope, Setup


def test_entries_are_valid_cameras():
    cams = catalog()
    assert len(cams) >= 50
    names = [c.name for c in cams]
    assert len(names) == len(set(names))
    for c in cams:
        c.camera().check()
        assert c.vendor in {"zwo", "playerone", "qhy", "svbony", "touptek"}
        assert c.sensor and c.model in c.name


def test_brands_and_search():
    assert brands() == ["ZWO", "Player One", "QHY", "SVBONY", "Altair"]
    hits = find("zwo", "462")
    assert {c.model for c in hits} == {"ASI462MC", "ASI462MM"}
    assert all(c.pixel_um == 2.9 for c in find(query="imx585"))


def test_catalog_camera_round_trips_through_equipment():
    cam = find("ZWO", "ASI462MC")[0].camera()
    eq = Equipment([Scope("S", 203, 2436)], [cam], [Setup("x", "S", cam.name)], "x")
    back = Equipment.from_json(eq.to_json())
    assert back.cameras[0] == cam and back.cameras[0].brand == "ZWO"
    assert 'brand = "ZWO"' in eq.to_toml()


def test_cli_lists_the_catalog():
    r = CliRunner().invoke(app, ["equipment", "cameras", "QHY", "--find", "585"])
    assert r.exit_code == 0 and "QHY5III585C" in r.output
