"""Link ASICap captures and the PIPP / AutoStakkert!3 results made from them into testdata/.

    uv run python scripts/link_captures.py \
        ~/ASICAP/Saturn/2026-11-27Z/2026-11-27-2008_6-Saturn.AVI [...]

For every capture (AVI or SER) under ~/ASICAP/<Planet>/<YYYY-MM-DD>Z/:
  testdata/<planet>/<date>/captures/<capture> (+ its ASICap .txt log)
  testdata/<planet>/<date>/references/pipp/   PIPP SER, log and quality file of that capture
  testdata/<planet>/<date>/references/as3/<AS_Pnn>/  AS!3 stacks (+ .as3 session files) of it
Everything is a symlink (git-ignored); originals are never touched. A capture whose file name
lost its time stamp (".AVI") is linked under the UT start time from its log.
"""

from __future__ import annotations

import sys
from pathlib import Path

from derot.core.io.capture_log import read_capture_log, ut_stamp

TESTDATA = Path(__file__).resolve().parent.parent / "testdata"


def link(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink() or dst.exists():
        dst.unlink()
    dst.symlink_to(src)
    print(f"  {dst.relative_to(TESTDATA)} -> {src}")


def main(paths: list[str]) -> int:
    for arg in paths:
        cap = Path(arg).expanduser()
        night = cap.parent  # <Planet>/<YYYY-MM-DD>Z
        planet = night.parent.name.lower()
        date = night.name.rstrip("Z")
        log_file = cap.with_name(cap.name + ".txt")
        name = cap.name
        if name.startswith(".") and log_file.exists():  # ".AVI": name from the log's UT start
            ext = cap.suffix or cap.name  # Path(".AVI").suffix is ""
            name = f"{ut_stamp(read_capture_log(log_file))}-{night.parent.name}{ext}"
        stamp = name.split(f"-{night.parent.name}")[0]  # 2026-11-27-2008_6
        dest = TESTDATA / planet / date
        print(cap.name, "->", dest.relative_to(TESTDATA))
        link(cap, dest / "captures" / name)
        if log_file.exists():
            link(log_file, dest / "captures" / (name + ".txt"))
        for f in sorted(night.rglob(f"{stamp}-*")):
            rel = f.relative_to(night).parts
            if f == cap or (f.suffix == ".txt" and f.parent == night):
                continue
            if any(p.startswith("pipp_") for p in rel[:-1]) and not any(
                p.startswith("AS_P") for p in rel[:-1]
            ):
                link(f, dest / "references" / "pipp" / f.name)
            elif any(p.startswith("AS_P") for p in rel[:-1]):
                as_dir = next(p for p in rel[:-1] if p.startswith("AS_P"))
                origin = "pipp-" if any(p.startswith("pipp_") for p in rel[:-1]) else ""
                link(f, dest / "references" / "as3" / f"{origin}{as_dir}" / f.name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
