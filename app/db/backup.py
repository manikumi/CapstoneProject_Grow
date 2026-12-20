"""Back up app.db (task 7.9):  python -m app.db.backup [--out DIR] [--keep 7]

Uses SQLite's backup API, so the copy is consistent while the application is running. The backup holds user
questions and reviews: keep it out of the repository.
"""
import argparse
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from app.config import load_settings


def backup(app_db: Path, out_dir: Path, keep: int = 7) -> Path:
    if not app_db.is_file():
        raise FileNotFoundError(f"no database at {app_db}")
    if keep < 1:
        raise ValueError("keep must be 1 or more")
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"app-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}Z.db"
    source, copy = sqlite3.connect(app_db), sqlite3.connect(target)
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()
    for old in sorted(out_dir.glob("app-*Z.db"))[:-keep]:
        old.unlink()
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Back up app.db.")
    parser.add_argument("--out", type=Path, help="folder for backups (default: DATA_DIR/backups)")
    parser.add_argument("--keep", type=int, default=7, help="number of backups to keep")
    args = parser.parse_args(argv)
    settings = load_settings()
    print(backup(settings.app_db, args.out or settings.data_dir / "backups", args.keep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
