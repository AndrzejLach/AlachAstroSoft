"""Camera SDK manifest (scripts/camera_sdks.py): pins and the licence gate, no downloads."""

import importlib.util
import re
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "camera_sdks", Path(__file__).resolve().parents[1] / "scripts" / "camera_sdks.py"
)
assert spec and spec.loader
sdks = importlib.util.module_from_spec(spec)
sys.modules["camera_sdks"] = sdks  # dataclasses look the module up
spec.loader.exec_module(sdks)

HEX = re.compile(r"^[0-9a-f]{64}$")


def test_every_file_is_pinned():
    for s in sdks.SDKS.values():
        assert re.fullmatch(r"[0-9a-f]{40}", s.commit), s.vendor
        pins = [lib.sha256 for lib in s.libs] + list(s.headers.values())
        pins += [s.licence[1]] if s.licence else []
        assert pins and all(HEX.match(p) for p in pins), s.vendor
        assert len({lib.name for lib in s.libs}) == len(s.libs), s.vendor


def test_licence_gate():
    for s in sdks.SDKS.values():
        if s.bundle_ok:  # cleared only with a licence text that ships in the bundle
            assert s.licence is not None and s.licence_note, s.vendor
    assert not sdks.SDKS["qhy"].bundle_ok and not sdks.SDKS["svbony"].bundle_ok


def test_only_cleared_sdks_with_a_driver_are_bundled(monkeypatch):
    monkeypatch.setattr(sdks, "fetched", lambda s: True)
    names = {s.vendor for s in sdks.bundled()}
    assert names == {s.vendor for s in sdks.SDKS.values() if s.bundle_ok and s.driver}
    assert "zwo" in names and "qhy" not in names
    lines = sdks.notice_lines()
    assert any("libusb" in line for line in lines)
    assert all(f"LICENSE-{v}.txt" in "".join(lines) for v in names)


def test_downloadable_sdks_match_the_app_table():
    down = [s for s in sdks.SDKS.values() if s.downloadable]
    assert {s.vendor for s in down} == {"qhy", "svbony"}
    for s in down:  # downloaded by the app, never bundled
        assert s.driver and not s.bundle_ok and s.usb_vendors, s.vendor
        assert all(lib.size > 0 for lib in s.libs), s.vendor
    assert sdks.SWIFT.read_text() == sdks.swift_source(), (
        "run: uv run python scripts/camera_sdks.py swift"
    )
