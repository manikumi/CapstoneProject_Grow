"""Open app.db and create its tables."""
import sqlite3
from pathlib import Path

SCHEMA = Path(__file__).with_name("app_schema.sql")


def open_app_db(path: Path | str) -> sqlite3.Connection:
    """One connection per caller: SQLite connections are not shared between threads."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA.read_text(encoding="utf-8"))
    if "approved_hash" not in [r[1] for r in db.execute("PRAGMA table_info(actions)")]:   # older app.db files
        db.execute("ALTER TABLE actions ADD COLUMN approved_hash TEXT")
    return db


def connect_app_db(path: Path | str) -> sqlite3.Connection:
    """A new connection to an app.db that already exists (the schema is created once at startup)."""
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    return db
