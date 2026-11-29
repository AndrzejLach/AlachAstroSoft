"""Phase 6a: AVI reader (ASICap quirks included), ASICap capture logs, video sources, ingest."""

from __future__ import annotations

import struct
from pathlib import Path

import cv2
import numpy as np
import pytest
from astropy.time import Time

from derot.core.io.avi import AviError, AviReader
from derot.core.io.capture_log import capture_times, read_capture_log, ut_stamp
from derot.core.io.frames import ColorLayout
from derot.core.io.video import frame_times, open_video
from derot.core.stack.ingest import (
    IngestOptions,
    IngestResult,
    crop_frame,
    ingest,
    iter_crops,
    write_cropped_ser,
)

TD = Path(__file__).resolve().parent.parent / "testdata"


# --- a synthetic AVI writer (uncompressed DIB, like ASICap) ---------------------------------------


def _chunk(fcc: bytes, data: bytes) -> bytes:
    return fcc + struct.pack("<I", len(data)) + data + (b"\0" if len(data) & 1 else b"")


def _list(kind: bytes, body: bytes) -> bytes:
    return b"LIST" + struct.pack("<I", len(body) + 4) + kind + body


def write_avi(
    path: Path, frames: list[np.ndarray], fps: float = 50.0, asicap_bug: bool = False
) -> Path:
    """frames: H x W (8-bit, grey palette) or H x W x 3 RGB (24-bit). Stored bottom-up (DIB).
    ``asicap_bug``: split into RIFF 'AVI ' + RIFF 'AVIX' + a part without its RIFF header,
    with a wrong first movi size - the layout ASICap writes for files over 2 GB."""
    h, w = frames[0].shape[:2]
    bits = 24 if frames[0].ndim == 3 else 8
    stride = ((w * bits + 31) // 32) * 4

    def payload(f: np.ndarray) -> bytes:
        a = f[..., ::-1] if f.ndim == 3 else f  # BGR on disk
        a = a[::-1].reshape(h, -1)  # bottom-up
        out = np.zeros((h, stride), np.uint8)
        out[:, : a.shape[1]] = a
        return out.tobytes()

    avih = struct.pack("<10I", int(1e6 / fps), 0, 0, 0x10, len(frames), 0, 1, 0, w, h) + bytes(16)
    strh = b"vids" + b"DIB " + bytes(48)
    strf = struct.pack("<IiiHHIIiiII", 40, w, h, 1, bits, 0, stride * h, 0, 0, 0, 0)
    if bits == 8:
        strf += bytes(b for i in range(256) for b in (i, i, i, 0))
    hdrl = _list(
        b"hdrl",
        _chunk(b"avih", avih) + _list(b"strl", _chunk(b"strh", strh) + _chunk(b"strf", strf)),
    )
    chunks = [_chunk(b"00db", payload(f)) for f in frames]
    if not asicap_bug:
        movi = _list(b"movi", b"".join(chunks))
        body = b"AVI " + hdrl + movi
        path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
        return path
    a, b = len(chunks) // 3, 2 * len(chunks) // 3
    movi1 = b"LIST" + struct.pack("<I", 4) + b"movi" + b"".join(chunks[:a])  # wrong size
    part1 = b"AVI " + hdrl + movi1
    movi2 = _list(b"movi", b"".join(chunks[a:b]))
    part2 = b"AVIX" + movi2
    part3 = b"AVIX" + _list(b"movi", b"".join(chunks[b:]))  # no 'RIFF' + size before it
    path.write_bytes(
        b"RIFF" + struct.pack("<I", len(part1)) + part1
        + b"RIFF" + struct.pack("<I", len(part2)) + part2 + part3
    )  # fmt: skip
    return path


def planet_frames(
    n: int = 60, size: int = 160, r: float = 22.0, rgb: bool = True, seed: int = 0
) -> tuple[list[np.ndarray], list[tuple[float, float]]]:
    """A banded disc drifting across the frame, with noise; returns frames and true centres."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    frames, centres = [], []
    for i in range(n):
        cx, cy = 70 + 0.3 * i + 3 * np.sin(i / 5), 80 + 2 * np.cos(i / 7)
        d = np.hypot(xx - cx, yy - cy)
        disc = np.clip(r + 0.5 - d, 0, 1) * (180 + 30 * np.sin((yy - cy) / 3))
        img = 8 + disc + rng.normal(0, 2, disc.shape)
        f = np.clip(img, 0, 255).astype(np.uint8)
        frames.append(
            np.stack([f, (f * 0.9).astype(np.uint8), (f * 0.7).astype(np.uint8)], -1) if rgb else f
        )
        centres.append((float(cx), float(cy)))
    return frames, centres


# --- AVI ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("bug", [False, True])
def test_avi_reader_rgb_and_mono_bottom_up_and_asicap_layout(tmp_path: Path, bug: bool) -> None:
    frames, _ = planet_frames(12)
    p = write_avi(tmp_path / "x.AVI", frames, asicap_bug=bug)
    with AviReader(p) as r:
        assert len(r) == 12 and r.meta.layout is ColorLayout.RGB and r.fps == pytest.approx(50)
        for i in (0, 5, 11):
            assert np.array_equal(r.frame(i).data, frames[i])  # RGB order, top-down
    mono = [f[..., 0] for f in frames]
    with AviReader(write_avi(tmp_path / "m.AVI", mono, asicap_bug=bug)) as r:
        assert r.meta.layout is ColorLayout.MONO and np.array_equal(r.frame(7).data, mono[7])
    with AviReader(tmp_path / "m.AVI", bayer="RGGB") as r:
        assert r.meta.layout is ColorLayout.BAYER_RGGB
    (tmp_path / "bad.avi").write_bytes(b"RIFF\0\0\0\0WAVE")
    with pytest.raises(AviError):
        AviReader(tmp_path / "bad.avi")


# --- ASICap logs ----------------------------------------------------------------------------------

LOG = """[ZWO ASI462MC]
Colour Format = RAW8
Debayer Type = RGGB
EndCapture = 2026-11-27T21:10:17.456Z
Exposure = 20ms
FrameCount = 5000
Gain = 290
StartCapture = 2026-11-27T21:08:37.430Z
TimeZone = +1
"""


def test_capture_log_local_time_is_detected_from_the_file_name(tmp_path: Path) -> None:
    f = tmp_path / "2026-11-27-2008_6-Saturn.AVI.txt"
    f.write_text(LOG)
    log = read_capture_log(f)
    assert log.camera == "ZWO ASI462MC" and log.bayer == "RGGB" and log.frame_count == 5000
    assert log.exposure_ms == 20 and log.gain == 290 and log.tz_hours == 1
    ct = capture_times(log, tmp_path / "2026-11-27-2008_6-Saturn.AVI")
    assert ct is not None and ct.start.isot.startswith("2026-11-27T20:08:37.43")
    assert "local" in ct.note and "matches the file name" in ct.note
    t = ct.frame_times(5000)
    assert abs((t[1] - t[0]).sec - 100.026 / 5000) < 1e-6 and t[0] > ct.start and t[-1] < ct.end
    # a log that really is UTC (time matches the name as written)
    f.write_text(LOG.replace("21:08:37", "20:08:37").replace("21:10:17", "20:10:17"))
    ct2 = capture_times(read_capture_log(f), tmp_path / "2026-11-27-2008_6-Saturn.AVI")
    assert (
        ct2 is not None and ct2.start.isot.startswith("2026-11-27T20:08:37") and "UTC" in ct2.note
    )
    # no stamp in the name: ASICap's habit (local time) is assumed, and said
    ct3 = capture_times(
        read_capture_log(tmp_path / "2026-11-27-2008_6-Saturn.AVI.txt"), tmp_path / ".AVI"
    )
    assert ct3 is not None and "assumed local" in ct3.note
    assert ut_stamp(read_capture_log(f)) in ("2026-11-27-2008_6", "2026-11-27-1908_6")


def test_video_source_times_from_log_or_name(tmp_path: Path) -> None:
    frames, _ = planet_frames(10)
    p = write_avi(tmp_path / "2026-11-27-2008_6-Saturn.AVI", frames)
    src = open_video(p)
    ft = frame_times(src)
    assert ft.source == "filename" and ft.uncertain and ft.times is not None
    assert abs((ft.times[0] - Time("2026-11-27T20:08:36", scale="utc")).sec - 0.01) < 1e-3
    src.close()
    (tmp_path / "2026-11-27-2008_6-Saturn.AVI.txt").write_text(LOG.replace("5000", "10"))
    src = open_video(p)
    ft = frame_times(src)
    assert ft.source == "log" and not ft.uncertain
    assert src.meta.layout is ColorLayout.RGB  # 24-bit: Debayer Type does not apply
    src.close()


# --- ingest ---------------------------------------------------------------------------------------


def test_ingest_centres_and_rejects_with_reasons(tmp_path: Path) -> None:
    frames, centres = planet_frames(80)
    frames[10] = np.full_like(frames[10], 8)  # planet missing
    frames[20] = np.roll(frames[20], 70, axis=1)  # pushed against / over the edge
    frames[30] = (frames[30].astype(np.float32) * 0.35 + 5).astype(np.uint8)  # clouds
    frames[40] = cv2.GaussianBlur(frames[40], (0, 0), 6)  # extreme blur
    p = write_avi(tmp_path / "2026-11-27-2008_6-Saturn.AVI", frames)
    r = ingest(p, IngestOptions(window=21))
    reasons = {f.index: f.reason for f in r.frames if f.reason}
    assert reasons.get(10) == "planet missing"
    assert reasons.get(20) == "planet partly outside the frame"
    assert reasons.get(30) == "brightness drop (clouds?)"
    assert reasons.get(40) == "extreme blur"
    assert len(reasons) == 4, reasons
    err = [np.hypot(f.x - centres[f.index][0], f.y - centres[f.index][1]) for f in r.used]
    assert max(err) < 0.5  # centroid within half a pixel
    assert r.crop % 16 == 0 and r.crop <= 160 and r.times_source == "filename"
    assert r.mid_utc is not None and r.frames_per_s > 0
    back = IngestResult.load(r.save(tmp_path / "x.ingest.json"))
    assert back.rejected_counts == r.rejected_counts and len(back.frames) == 80


def test_crops_are_centred_and_bayer_is_debayered(tmp_path: Path) -> None:
    frames, _ = planet_frames(6)
    p = write_avi(tmp_path / "2026-11-27-2008_6-Saturn.AVI", frames)
    r = ingest(p, IngestOptions(crop=64))
    for _rec, c in iter_crops(r):
        assert c.shape == (64, 64, 3)
        lum = c.astype(np.float32).mean(axis=2) - 8
        ys, xs = np.mgrid[0:64, 0:64]
        w = np.clip(lum, 0, None)
        assert (
            abs((w * xs).sum() / w.sum() - 31.5) < 1.0
            and abs((w * ys).sum() / w.sum() - 31.5) < 1.0
        )
    # raw Bayer: a grey disc mosaicked as RGGB comes back as an RGB crop, the window on even pixels
    grey = frames[0][..., 1]
    out = crop_frame(grey, ColorLayout.BAYER_RGGB, 71.0, 80.0, 32)
    assert out.shape == (32, 32, 3)
    ser = write_cropped_ser(r, tmp_path / "c.ser")
    with open_video(ser) as s:  # type: ignore[attr-defined]
        assert len(s) == len(r.used) and s.meta.width == 64 and s.has_frame_timestamps


def test_ingest_cli(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from derot.cli.main import app

    frames, _ = planet_frames(30)
    write_avi(tmp_path / "2026-11-27-2008_6-Saturn.AVI", frames)
    write_avi(tmp_path / "2026-11-27-2010_0-Saturn.AVI", frames)
    res = CliRunner().invoke(
        app, ["ingest", str(tmp_path), "--out", str(tmp_path / "o"), "--workers", "1"]
    )
    assert res.exit_code == 0, res.output
    assert (
        len(list((tmp_path / "o").glob("*.ingest.json"))) == 2 and "30/30 frames used" in res.output
    )


# --- real captures (testdata, linked with scripts/link_captures.py) -------------------------------


REAL = sorted(TD.glob("*/*/captures/*.AVI"))


@pytest.mark.skipif(not REAL, reason="no captures linked into testdata")
@pytest.mark.parametrize("cap", REAL, ids=lambda p: p.name)
def test_real_capture_frames_times_and_planet(cap: Path) -> None:
    from derot.core.io.capture_log import log_for
    from derot.core.io.timestamps import time_from_filename

    log = log_for(cap)
    assert log is not None
    r = ingest(cap, IngestOptions(max_frames=600))
    src = open_video(cap)
    assert len(src) == log.frame_count  # every frame found despite ASICap's broken RIFF parts
    src.close()
    first = Time(r.frames[0].mjd, format="mjd")
    stamp = time_from_filename(cap)
    assert stamp is not None and abs((first - stamp.time).sec) < 6.1  # the name is to 6 s
    assert len(r.used) >= 0.5 * len(r.frames)  # 1958_2 is partly clouded
