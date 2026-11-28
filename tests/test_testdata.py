"""Phase 0 acceptance: every file in testdata/ loads and its UTC time matches the notes.

Large image files are git-ignored symlinks; tests needing them skip when they are absent.
"""

from datetime import UTC
from pathlib import Path

import numpy as np
import pytest

from derot.core.io.frames import ColorLayout
from derot.core.io.images import read_image
from derot.core.io.timestamps import TimeSource, capture_time
from derot.core.io.winjupos import read_ims, read_ims_xml

SATURN = Path(__file__).parent.parent / "testdata" / "saturn" / "2026-11-08"
RAW = SATURN / "raw"
WJ = SATURN / "winjupos"

tifs = sorted(RAW.glob("*.tif")) if RAW.exists() else []
pngs = sorted(p for p in WJ.glob("*.png") if p.exists())
xmls = sorted(WJ.glob("*.ims.xml"))
stack_ims = sorted(p for p in WJ.glob("*.ims") if p.name[15] == ".")  # HHMM.T = source stacks

needs_images = pytest.mark.skipif(not tifs, reason="testdata images not present (symlinks)")


def test_reference_files_present() -> None:
    assert len(xmls) == 7
    assert len(stack_ims) == 15


@needs_images
def test_all_stacks_load() -> None:
    assert len(tifs) == 16
    for p in tifs:
        f = read_image(p)
        assert (f.meta.width, f.meta.height) == (640, 480), p.name
        assert f.meta.layout is ColorLayout.RGB and f.data.dtype == np.uint16
        assert f.data.max() > 1000, f"{p.name}: looks empty"


@pytest.mark.skipif(not pngs, reason="WinJUPOS PNG outputs not present (symlinks)")
def test_all_winjupos_outputs_load() -> None:
    assert len(pngs) == 9  # 7 derotated outputs + 2 wavelet-sharpened (_WS) versions
    for p in pngs:
        f = read_image(p)
        assert (f.meta.width, f.meta.height) == (480, 480), p.name
        assert f.meta.bit_depth == 16


@needs_images
def test_stack_times_from_filename_match_winjupos() -> None:
    """UT parsed from each stack's name agrees with WinJUPOS' stored JD to within 1 s."""
    by_key = {p.name[11:17].replace(".", "_"): p for p in stack_ims}
    matched = 0
    for tif in tifs:
        ts = capture_time(tif)
        assert ts.source is TimeSource.FILENAME and not ts.uncertain
        ims = by_key.get(tif.name[11:17])
        if ims is None:  # 2038_3 was never measured in WinJUPOS
            continue
        ref = read_ims(ims)
        assert abs((ts.time - ref.time).sec) <= 1.0, tif.name
        matched += 1
    assert matched == 15


def test_ims_and_xml_agree() -> None:
    for x in xmls:
        a = read_ims_xml(x)
        b = read_ims(x.with_suffix(""))  # foo.ims.xml -> foo.ims
        assert abs((a.time - b.time).sec) < 1.0
        assert b.center_x == pytest.approx(a.center_x, abs=1e-6)
        assert b.center_y == pytest.approx(a.center_y, abs=1e-6)
        assert b.equatorial_radius == pytest.approx(a.equatorial_radius, abs=0.05)
        assert b.rotation_deg == pytest.approx(a.rotation_deg, abs=1e-3)
        assert (b.geo_lon_deg, b.geo_lat_deg) == (a.geo_lon_deg, a.geo_lat_deg)
        assert b.mirrored is a.mirrored is False
        assert a.body == "Saturn"


def test_xml_time_matches_its_filename() -> None:
    for x in xmls:
        ts = capture_time(x)
        ref = read_ims_xml(x)
        assert abs((ts.time - ref.time).sec) <= 3.0, x.name  # name has 6 s resolution


def test_stack_measurements_match_notes() -> None:
    """Spot-check the decoded table in notes.md."""
    m = read_ims(WJ / "2026-11-08-2044.8-Saturn_pipp_lapl6_ap42_conv.ims")
    assert m.time.to_datetime(timezone=UTC).strftime("%H:%M:%S") == "20:44:47"
    assert m.center_x + 0.5 == pytest.approx(320.02, abs=0.01)
    assert m.center_y + 0.5 == pytest.approx(240.36, abs=0.01)
    assert m.equatorial_radius == pytest.approx(61.587, abs=1e-3)
    assert m.rotation_deg == pytest.approx(-0.250, abs=1e-3)
    assert all(read_ims(p).mirrored for p in stack_ims)  # stacks are E-W mirrored
    assert m.image_path is not None and m.image_path.endswith(
        "2044_8-Saturn_pipp_lapl6_ap42_conv.tif"
    )
