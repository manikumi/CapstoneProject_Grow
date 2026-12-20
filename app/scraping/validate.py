"""Coverage checks on a scrape, compared with the previous build.

A build is published only when `problems()` returns an empty list.

Usage: python -m app.scraping.validate [new_dir] [previous_dir]
"""
import sys
from pathlib import Path

from app.config import ROOT
from app.scraping.parsers import FORBIDDEN_FIELDS
from app.scraping.service import FILES, load_records

MAX_DROP = 0.05          # a kind may lose at most 5% of its records
MAX_STALE = 0.10         # share of records whose latest fetch failed
MIN_STALE = 3            # ...but always allow this many (small sets)
MIN_COMPLETE = 0.95      # share of scheme records with name and ISIN
THIN_TEXT = 200          # documents shorter than this count as thin
MAX_THIN = 0.25          # share of thin documents allowed


def problems(new_dir: Path, previous_dir: Path | None = None) -> list[str]:
    found: list[str] = []
    for kind, name in FILES.items():
        new = load_records(new_dir / name)
        if not new:
            found.append(f"{kind}: no records")
            continue

        if previous_dir is not None:
            before = len(load_records(previous_dir / name))
            if before and len(new) < before * (1 - MAX_DROP):
                found.append(f"{kind}: {len(new)} records, down from {before}")

        stale = sum(1 for r in new.values() if r.get("last_error"))
        if stale > max(MIN_STALE, MAX_STALE * len(new)):
            found.append(f"{kind}: {stale} of {len(new)} records are from before a failed fetch")

        if kind == "schemes":
            bad = {key for r in new.values() for key in r if key in FORBIDDEN_FIELDS}
            if bad:
                found.append(f"schemes: forbidden fields present: {sorted(bad)}")
            complete = sum(1 for r in new.values() if r.get("scheme_name") and r.get("isin"))
            if complete / len(new) < MIN_COMPLETE:
                found.append(f"schemes: only {complete} of {len(new)} have a name and ISIN")
        elif kind == "help":
            empty = sum(1 for r in new.values() if not r.get("answer"))
            if empty:
                found.append(f"help: {empty} records have no answer")
        else:
            thin = sum(1 for r in new.values() if len(r.get("text", "")) < THIN_TEXT)
            if thin / len(new) > MAX_THIN:
                found.append(f"documents: {thin} of {len(new)} have almost no text")
    return found


def main(argv: list[str]) -> int:
    new_dir = Path(argv[0]) if argv else ROOT / "data" / "processed"
    previous = Path(argv[1]) if len(argv) > 1 else None
    issues = problems(new_dir, previous)
    for issue in issues:
        print("PROBLEM:", issue)
    if not issues:
        print("Coverage checks passed.")
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
