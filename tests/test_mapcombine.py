"""Combine nights into one map: night scan, coverage, suggestion, folder, sessions table."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.time import Time, TimeDelta

from derot.core.ephem.bodies import Planet
from derot.core.maps.combine import Night, pick, suggest, windows
from derot.core.maps.sessions_table import (
    DASH,
    fill_link,
    lon_text,
    table_from_log,
    to_csv,
    to_html,
    to_markdown,
    to_text,
    write_sessions,
)
from tests.test_maps import JUPITER_II, frame, needs_kernels


def _stub_night(date: str, lo: int, hi: int, stacks: int = 10) -> Night:
    """A night seeing longitudes lo..hi (may wrap), without files."""
    seen = np.zeros(360, dtype=bool)
    seen[np.arange(lo, hi if hi > lo else hi + 360) % 360] = True
    t = Time(f"{date}T20:00:00", scale="utc")
    images = [
        SimpleNamespace(
            meas=SimpleNamespace(time=t + TimeDelta(60 * i, format="sec")),
            selected=True,
            path=Path(f"/x/{date}-20{i:02d}_0-Jupiter.tif"),
        )
        for i in range(stacks)
    ]
    return Night(Path(f"/nights/{date}"), Planet.JUPITER, "", images, seen)  # type: ignore[arg-type]


def test_suggest_shortest_run_reaching_the_target() -> None:
    nights = [
        _stub_night("2026-03-01", 0, 180),
        _stub_night("2026-03-04", 0, 120),
        _stub_night("2026-03-05", 120, 240),
        _stub_night("2026-03-06", 240, 360),  # 03-04..03-06: full in 2 days
        _stub_night("2026-03-20", 180, 360),  # 03-01 + 03-20 would also be full, in 19 days
    ]
    w = suggest(nights, 99.0)
    assert w.reached and w.coverage_pct == 100.0 and w.span_days == 2
    assert [n.date for n in w.nights] == ["2026-03-04", "2026-03-05", "2026-03-06"]
    assert w.stacks == 30
    # every window is listed with its own union
    assert len(windows(nights)) == 15
    # target out of reach within the day limit: the most coverage, shortest first
    w2 = suggest(nights, 99.0, max_days=1)
    assert not w2.reached and w2.coverage_pct == pytest.approx(66.7, abs=0.1)
    assert w2.span_days == 1


def test_pick_nights_by_date_folder_or_id() -> None:
    nights = [_stub_night("2026-03-04", 0, 90), _stub_night("2026-03-05", 90, 180)]
    assert pick(nights, ["03-05"]) == [nights[1]]
    assert pick(nights, ["2026-03-04"]) == [nights[0]]
    assert pick(nights, [nights[1].id]) == [nights[1]]
    with pytest.raises(ValueError):
        pick(nights, ["04-01"])


def _log() -> dict:
    """A map log over three nights, the middle one crossing midnight UT."""
    frames = []
    for day, hh, mm, lon in (
        ("2026-08-08", 23, 48, (300, 420)),
        ("2026-08-09", 0, 39, (310, 430)),
        ("2026-08-27", 22, 36, (100, 210)),
        ("2026-08-27", 23, 1, (110, 220)),
        ("2026-09-27", 19, 46, (200, 330)),
    ):
        frames.append({"time": f"{day}T{hh:02d}:{mm:02d}:00.000", "lon_range": list(lon)})
    return {
        "planet": "saturn",
        "system": "III",
        "frames": frames,
        "longitude_covered_pct": 96.4,
    }


def test_sessions_table_groups_nights_and_formats() -> None:
    t = table_from_log(_log(), "https://example.org/astro/#sky/{date}-{planet}")
    assert [r.date for r in t.rows] == ["2026-08-08", "2026-08-27", "2026-09-27"]
    assert [r.stacks for r in t.rows] == [2, 2, 1]
    assert t.rows[0].ut == f"23:48{DASH}00:39"  # one night across midnight
    assert t.rows[0].link == "https://example.org/astro/#sky/2026-08-08-saturn"
    assert t.rows[0].longitudes == f"300°{DASH}71°"  # wraps past 360
    assert t.title.startswith(f"Saturn map, 2026-08-08 {DASH} 2026-09-27 (System III, 3 nights")
    assert t.stacks == 5
    txt = to_text(t)
    assert "Total" in txt and "96.4%" in txt and "https://example.org/astro/#sky/2026-09-27" in txt
    md = to_markdown(t)
    assert md.count("\n|") == 6  # header, rule, 3 nights, total
    assert "[photo](https://example.org/astro/#sky/2026-08-27-saturn)" in md
    html = to_html(t)
    # every cell styled inline (forum editors drop <style> blocks)
    assert html.count("<td") + html.count("<th") == html.count('style="border:1px solid')
    assert '<a href="https://example.org/astro/#sky/2026-08-08-saturn">photo</a>' in html
    rows = to_csv(t).strip().splitlines()
    assert rows[0].startswith("night,stacks,first_ut") and len(rows) == 4
    # no link pattern: no photo column
    plain = table_from_log(_log(), "")
    assert "Photo" not in to_text(plain) and "photo" not in to_html(plain)


def test_link_pattern_and_longitude_text() -> None:
    assert fill_link("https://a.b/{year}/{month}/{day}/{Planet}", "2025-12-24", "jupiter") == (
        "https://a.b/2025/12/24/Jupiter"
    )
    assert fill_link("", "2025-12-24", "jupiter") == ""
    seen = np.zeros(360, dtype=bool)
    assert lon_text(seen) == DASH
    seen[10:50] = True
    assert lon_text(seen) == f"10°{DASH}50°"
    assert lon_text(np.ones(360, dtype=bool)) == "all"


def test_write_sessions_beside_the_map(tmp_path: Path) -> None:
    js = tmp_path / "2026-08-20-1200_0-Saturn_map_III.map.json"
    js.write_text(json.dumps(_log()))
    paths = write_sessions(js, "")
    assert sorted(p.name for p in paths) == sorted(
        f"2026-08-20-1200_0-Saturn_map_III_sessions{s}" for s in (".md", ".txt", ".csv", ".html")
    )
    assert paths[-1].read_text().startswith("<!DOCTYPE html>")


def test_photo_link_setting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from derot.core.config import photo_link, save_photo_link, save_site
    from derot.core.ephem.geometry import Site

    monkeypatch.setenv("DEROT_CONFIG", str(tmp_path / "config.toml"))
    assert photo_link() == ""
    save_site(Site(54.5, 18.5, 20))
    save_photo_link("https://example.org/#{date}-{planet}")
    assert photo_link() == "https://example.org/#{date}-{planet}"
    save_site(Site(50.0, 20.0, 200))  # the other table survives
    assert photo_link() == "https://example.org/#{date}-{planet}"
    save_photo_link("")
    assert photo_link() == ""
    with pytest.raises(ValueError):
        save_photo_link("ftp://example.org")


def _night(root: Path, day: str, start: Time, n: int) -> Path:
    import tifffile

    from derot.core.measure.model import save_sidecar
    from derot.core.measure.sharpness import METRIC_VERSION

    folder = root / day / "raw"
    folder.mkdir(parents=True)
    for k in range(n):
        t = start + TimeDelta(k * 1200, format="sec")
        f = frame(Planet.JUPITER, t, JUPITER_II)
        hhmm = str(t.isot)[11:16].replace(":", "")
        name = f"{str(t.isot)[:10]}-{hhmm}_0-Jupiter.tif"
        img = np.clip(f.data * 65535, 0, 65535).astype(np.uint16)
        tifffile.imwrite(folder / name, np.stack([img] * 3, axis=-1), photometric="rgb")
        f.meas.image = name
        f.meas.fit["sharpness_raw"] = 1.0  # synthetic stacks: no seeing to score
        f.meas.fit["sharpness_v"] = METRIC_VERSION
        save_sidecar(f.meas, folder / name)
    return folder


@needs_kernels
def test_combine_two_nights_end_to_end(tmp_path: Path) -> None:
    from derot.core.maps.combine import COMBINE_FILE, run_combine, scan_nights

    root = tmp_path / "season"
    # 24 h later Jupiter shows longitudes ~150 deg further on (System II, 9 h 55.5 min turns)
    a = _night(root, "11-08", Time("2026-11-08T20:30:00", scale="utc"), 3)
    b = _night(root, "11-09", Time("2026-11-09T20:30:00", scale="utc"), 3)
    scan = scan_nights([root])
    assert scan.planet is Planet.JUPITER and scan.system.name == "II"
    assert [n.folder for n in scan.nights] == [a, b]
    for n in scan.nights:
        assert len(n.chosen) == 3 and 40 < n.coverage_pct < 65
    run = run_combine([root], target_pct=99.0, projections=("cyl",), res_deg=1.0)
    assert run.window.span_days == 1 and len(run.window.nights) == 2
    folder = run.folder
    assert folder == root / "combined" / "jupiter-2026-11-08_2026-11-09"
    links = sorted(p for p in folder.iterdir() if p.suffix == ".tif")
    assert len(links) == 6 and all(p.is_symlink() for p in links)
    assert len(list((folder / "measurements").glob("*.derot.json"))) == 6
    info = json.loads((folder / COMBINE_FILE).read_text())
    assert [n["folder"] for n in info["nights"]] == [str(a), str(b)]
    js = next(p for p in run.map_paths if p.name.endswith(".map.json"))
    log = json.loads(js.read_text())
    assert len(log["frames"]) == 6
    union = max(n.coverage_pct for n in scan.nights)
    assert log["longitude_covered_pct"] > union + 15  # the second night adds longitudes
    assert len(run.sessions) == 4
    assert "2026-11-08" in run.sessions[1].read_text()
    # the nights' own folders are unchanged; the combined folder is not a night of its own
    assert sorted(p.name for p in a.iterdir()) == sorted(
        [*(p.name for p in a.glob("*.tif")), "measurements"]
    )
    again = scan_nights([root])
    assert [n.folder for n in again.nights] == [a, b]
    # running again refreshes the combined folder
    run2 = run_combine([root], names=["11-08"], projections=("cyl",), res_deg=1.0, out=folder)
    assert len([p for p in folder.iterdir() if p.suffix == ".tif"]) == 3
    assert not run2.window.reached
    with pytest.raises(ValueError):
        run_combine([root], out=a, projections=("cyl",), res_deg=1.0)  # a night folder


@needs_kernels
def test_combine_service_jobs(tmp_path: Path) -> None:
    import time

    from derot.service.combine_api import routes
    from derot.service.jobs import JobManager

    root = tmp_path / "season"
    _night(root, "11-08", Time("2026-11-08T20:30:00", scale="utc"), 2)
    _night(root, "11-09", Time("2026-11-09T20:30:00", scale="utc"), 2)

    def run(kind: str, params: dict) -> dict:
        job = JobManager().start(kind, params)
        end = time.time() + 120
        while job.state == "running" and time.time() < end:
            time.sleep(0.05)
        return job.events[-1]

    scan = run("combine-scan", {"roots": [str(root)], "planet": "jupiter"})
    assert scan["kind"] == "done", scan
    r = scan["result"]
    assert r["planet"] == "jupiter" and len(r["nights"]) == 2
    assert all(len(n["seen"]) == 360 for n in r["nights"])
    ids = [n["id"] for n in r["nights"]]
    done = run(
        "combine",
        {"roots": [str(root)], "planet": "jupiter", "ids": ids, "proj": "cyl", "res": 1.0},
    )
    assert done["kind"] == "done", done
    res = done["result"]
    assert res["nights"] == 2 and res["frames"] == 4 and Path(res["map"]).exists()
    t = routes("POST", "/api/map/sessions", {}, {"map": res["map"], "link": ""})
    assert t["nights"] == 2 and t["stacks"] == 4 and "<table" in t["html"]
    bad = run("combine", {"roots": [str(root)], "ids": []})
    assert bad["kind"] == "error"
