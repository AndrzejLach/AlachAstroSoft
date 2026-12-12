"""Sessions table of a map: which nights went into it (date, stacks, UT span, longitudes seen and
an optional link to each night's photo), as Markdown, plain text, CSV and HTML.

The HTML puts the borders and padding on every cell (inline styles): forum and blog editors drop
``<style>`` blocks when a table is pasted, but keep the cells' own styles.
"""

from __future__ import annotations

import csv
import html
import io
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

NIGHT_GAP_H = 8.0  # stacks further apart than this belong to different nights
DASH = "\u2013"  # en dash


@dataclass
class SessionRow:
    date: str  # YYYY-MM-DD (UT) of the night's first stack
    stacks: int
    first: datetime
    last: datetime
    seen: np.ndarray  # bool per degree of longitude
    link: str = ""

    @property
    def ut(self) -> str:
        return f"{self.first:%H:%M}{DASH}{self.last:%H:%M}"

    @property
    def coverage_pct(self) -> float:
        return round(100.0 * float(self.seen.mean()), 1)

    @property
    def longitudes(self) -> str:
        return lon_text(self.seen)


@dataclass
class SessionsTable:
    planet: str
    system: str  # e.g. "System III", "IAU", "Cloud tops (4 d)"
    rows: list[SessionRow] = field(default_factory=list)
    coverage_pct: float | None = None
    photos: bool = False  # a photo column (a link pattern is set)

    @property
    def stacks(self) -> int:
        return sum(r.stacks for r in self.rows)

    @property
    def title(self) -> str:
        if not self.rows:
            return f"{self.planet} map"
        a, b = self.rows[0].date, self.rows[-1].date
        span = a if a == b else f"{a} {DASH} {b}"
        cov = f", {self.coverage_pct:g}% of longitudes" if self.coverage_pct is not None else ""
        nights = "night" if len(self.rows) == 1 else "nights"
        return (
            f"{self.planet} map, {span} ({self.system}, {len(self.rows)} {nights}, "
            f"{self.stacks} stacks{cov})"
        )

    def header(self) -> list[str]:
        return ["Night", "Stacks", "UT", "Longitudes", *(["Photo"] if self.photos else [])]

    def cells(self, row: SessionRow) -> list[str]:
        return [
            row.date,
            str(row.stacks),
            row.ut,
            row.longitudes,
            *([row.link] if self.photos else []),
        ]


def lon_text(seen: np.ndarray) -> str:
    """Seen longitudes as "333°-141°" with an en dash (the smallest arc holding them), "all"
    or a dash."""
    if not seen.any():
        return DASH
    if seen.all():
        return "all"
    n = seen.size
    idx = np.flatnonzero(seen)
    gaps = np.diff(np.concatenate([idx, [idx[0] + n]]))
    j = int(np.argmax(gaps))
    start, end = idx[(j + 1) % idx.size], idx[j] + 1
    return f"{start * 360 // n}°{DASH}{(end * 360 // n) % 360}°"


def _seen_from_ranges(ranges: list[Any]) -> np.ndarray:
    seen = np.zeros(360, dtype=bool)
    for r in ranges:
        if not r:
            continue
        a, b = float(r[0]), float(r[1])
        cols = np.arange(int(np.floor(a)), int(np.ceil(b)) + 1) % 360
        seen[cols] = True
    return seen


def fill_link(pattern: str, date: str, planet: str) -> str:
    """``{date}`` (YYYY-MM-DD), ``{year}``, ``{month}``, ``{day}``, ``{planet}`` (lower case),
    ``{Planet}``."""
    if not pattern:
        return ""
    y, m, d = date.split("-")
    return (
        pattern.replace("{date}", date)
        .replace("{year}", y)
        .replace("{month}", m)
        .replace("{day}", d)
        .replace("{planet}", planet.lower())
        .replace("{Planet}", planet.capitalize())
    )


def table_from_log(log: dict[str, Any], link_pattern: str = "") -> SessionsTable:
    """Sessions of a map from its ``.map.json`` log: frames grouped into nights."""
    from derot.core.maps.sheet import facts_from_log

    planet = str(log.get("planet", "")).capitalize()
    frames = sorted(
        (datetime.fromisoformat(str(f["time"])[:19]), f.get("lon_range"))
        for f in log.get("frames", [])
        if f.get("time")
    )
    groups: list[list[tuple[datetime, Any]]] = []
    for t, rng in frames:
        if groups and (t - groups[-1][-1][0]).total_seconds() <= NIGHT_GAP_H * 3600:
            groups[-1].append((t, rng))
        else:
            groups.append([(t, rng)])
    rows = []
    for g in groups:
        date = f"{g[0][0]:%Y-%m-%d}"
        rows.append(
            SessionRow(
                date=date,
                stacks=len(g),
                first=g[0][0],
                last=g[-1][0],
                seen=_seen_from_ranges([r for _, r in g]),
                link=fill_link(link_pattern, date, planet),
            )
        )
    cov = log.get("longitude_covered_pct")
    return SessionsTable(
        planet=planet,
        system=facts_from_log(log).system_label,
        rows=rows,
        coverage_pct=float(cov) if cov is not None else None,
        photos=bool(link_pattern),
    )


def to_markdown(t: SessionsTable) -> str:
    head = t.header()
    lines = [f"**{t.title}**", "", "| " + " | ".join(head) + " |"]
    lines.append("|" + "|".join("---:" if h == "Stacks" else "---" for h in head) + "|")
    for r in t.rows:
        c = t.cells(r)
        if t.photos:
            c[-1] = f"[photo]({r.link})" if r.link else DASH
        lines.append("| " + " | ".join(c) + " |")
    total = ["**Total**", f"**{t.stacks}**", "", f"{t.coverage_pct:g}%" if t.coverage_pct else ""]
    lines.append("| " + " | ".join(total + ([""] if t.photos else [])) + " |")
    return "\n".join(lines) + "\n"


def to_text(t: SessionsTable) -> str:
    """Plain text with aligned columns (links in full, so editors make them clickable)."""
    head = t.header()
    body = [t.cells(r) for r in t.rows]
    cov = f"{t.coverage_pct:g}%" if t.coverage_pct is not None else ""
    body.append(["Total", str(t.stacks), "", cov] + ([""] if t.photos else []))
    widths = [max(len(row[i]) for row in [head, *body]) for i in range(len(head))]

    def line(row: list[str]) -> str:
        parts = [
            v.rjust(widths[i]) if head[i] == "Stacks" else v.ljust(widths[i])
            for i, v in enumerate(row)
        ]
        return "  ".join(parts).rstrip()

    rule = "  ".join("-" * w for w in widths)
    out = [t.title, "", line(head), rule, *(line(r) for r in body[:-1]), rule, line(body[-1])]
    return "\n".join(out) + "\n"


def to_csv(t: SessionsTable) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        ["night", "stacks", "first_ut", "last_ut", "longitudes", "coverage_pct"]
        + (["photo"] if t.photos else [])
    )
    for r in t.rows:
        w.writerow(
            [r.date, r.stacks, r.first.isoformat(), r.last.isoformat(), r.longitudes]
            + [r.coverage_pct]
            + ([r.link] if t.photos else [])
        )
    return buf.getvalue()


_CELL = "border:1px solid #888;padding:6px 14px;"


def to_html(t: SessionsTable) -> str:
    """An HTML fragment (title + table) with inline styles on every cell, ready to paste."""
    e = html.escape

    def td(v: str, right: bool = False, bold: bool = False, head: bool = False) -> str:
        tag = "th" if head else "td"
        style = _CELL + ("text-align:right;" if right else "text-align:left;")
        v = f"<strong>{v}</strong>" if bold and v else v
        return f'<{tag} style="{style}">{v}</{tag}>'

    head = t.header()
    rows = ["<tr>" + "".join(td(e(h), head=True) for h in head) + "</tr>"]
    for r in t.rows:
        c = [e(v) for v in t.cells(r)]
        if t.photos:
            c[-1] = f'<a href="{e(r.link, quote=True)}">photo</a>' if r.link else DASH
        rows.append(
            "<tr>" + "".join(td(v, right=head[i] == "Stacks") for i, v in enumerate(c)) + "</tr>"
        )
    cov = f"{t.coverage_pct:g}%" if t.coverage_pct is not None else ""
    total = ["Total", str(t.stacks), "", cov] + ([""] if t.photos else [])
    rows.append(
        "<tr>"
        + "".join(td(v, right=head[i] == "Stacks", bold=True) for i, v in enumerate(total))
        + "</tr>"
    )
    table = (
        '<table border="1" cellpadding="6" cellspacing="0" '
        'style="border-collapse:collapse;border:1px solid #888;margin:8px 0 18px 0;">\n'
        + "\n".join(rows)
        + "\n</table>"
    )
    return f"<p><strong>{e(t.title)}</strong></p>\n{table}\n"


def sessions_stem(map_json: Path) -> Path:
    """``<map>.map.json`` -> ``<map>_sessions`` (suffixes added by the writers)."""
    return map_json.with_name(map_json.name.removesuffix(".map.json") + "_sessions")


def write_sessions(map_json: Path, link_pattern: str | None = None) -> list[Path]:
    """Write ``<map>_sessions.md/.txt/.csv/.html`` beside a map log; returns the paths."""
    from derot.core.config import photo_link

    log = json.loads(map_json.read_text())
    t = table_from_log(log, photo_link() if link_pattern is None else link_pattern)
    stem = sessions_stem(map_json)
    page = (
        '<!DOCTYPE html>\n<html><head><meta charset="utf-8">'
        f"<title>{html.escape(t.title)}</title></head>\n"
        '<body style="font-family:sans-serif">\n' + to_html(t) + "</body></html>\n"
    )
    out = {".md": to_markdown(t), ".txt": to_text(t), ".csv": to_csv(t), ".html": page}
    paths = []
    for suffix, text in out.items():
        p = stem.with_name(stem.name + suffix)
        p.write_text(text)
        paths.append(p)
    return paths
