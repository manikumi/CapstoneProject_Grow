"""Reviews (tasks 4.2 and 4.3): fetch for a rolling window to CSV, or accept a supplied CSV.

Only whitelisted columns are read, so reviewer names and avatars never enter the system. Text is redacted
by the PII gate before it is written to a CSV, stored or sent to a model.
"""
import csv
import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable

from app.guardrails import pii

APP_ID = "com.nextbillion.groww"
WINDOW_DAYS = 14
MIN_CHARS = 5
CSV_FIELDS = ["review_id", "posted_on", "rating", "text", "app_version"]
# accepted column names for each field; any other column (userName, userImage, ...) is ignored
ALIASES = {
    "review_id": ("review_id", "reviewid", "id"),
    "posted_on": ("posted_on", "at", "date", "review_date", "review submit date and time"),
    "rating": ("rating", "score", "star_rating", "star rating"),
    "text": ("text", "content", "review", "review_text", "review text"),
    "app_version": ("app_version", "reviewcreatedversion", "appversion", "app version name"),
}


@dataclass(frozen=True)
class Review:
    review_id: str
    posted_on: str            # ISO date
    rating: int | None
    text: str                 # redacted
    app_version: str | None


def _pick(row: dict, field: str) -> str:
    lowered = {str(k).strip().lower(): v for k, v in row.items()}
    for name in ALIASES[field]:
        if lowered.get(name) not in (None, ""):
            return str(lowered[name]).strip()
    return ""


def _parse_date(value: str) -> str | None:
    value = value.strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%d-%m-%Y", "%d/%m/%Y",
                "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def clean_rows(rows: Iterable[dict]) -> list[Review]:
    """Whitelist the columns, redact PII, drop empty and duplicate reviews."""
    out: list[Review] = []
    seen: set[str] = set()
    for row in rows:
        text = pii.redact(_squash(_pick(row, "text"))).text
        posted = _parse_date(_pick(row, "posted_on"))
        if posted is None or len(re.sub(r"\[[A-Z]+\]|\W", "", text)) < MIN_CHARS:
            continue                                   # no date, or empty once personal data is removed
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        raw_id = _pick(row, "review_id")
        rid = pii.redact(raw_id).text if raw_id else ""
        if not rid or rid != raw_id:
            rid = "r" + hashlib.sha1(f"{posted}|{key}".encode()).hexdigest()[:14]
        try:
            rating = int(float(_pick(row, "rating"))) if _pick(row, "rating") else None
        except ValueError:
            rating = None
        out.append(Review(rid, posted, rating, text, _pick(row, "app_version") or None))
    return out


def in_window(reviews: list[Review], today: date, window_days: int) -> list[Review]:
    start = (today - timedelta(days=window_days)).isoformat()
    return [r for r in reviews if start <= r.posted_on <= today.isoformat()]


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def write_csv(reviews: list[Review], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(CSV_FIELDS)
        for r in reviews:
            w.writerow([r.review_id, r.posted_on, r.rating if r.rating is not None else "", r.text,
                        r.app_version or ""])


def play_fetcher(app_id: str = APP_ID, count: int = 500) -> Callable[[], list[dict]]:
    """Fetch recent reviews with the `google-play-scraper` package.

    Off by default (see docs/sources.md): the package is not in requirements.txt, and automated collection
    must be allowed by Google's terms before it is turned on.
    """
    def fetch() -> list[dict]:
        try:
            from google_play_scraper import Sort, reviews as gp_reviews
        except ImportError as exc:
            raise RuntimeError("google-play-scraper is not installed; supply a reviews CSV instead") from exc
        rows, _ = gp_reviews(app_id, lang="en", country="in", sort=Sort.NEWEST, count=count)
        return [{"review_id": r["reviewId"], "posted_on": r["at"].isoformat(), "rating": r["score"],
                 "text": r["content"], "app_version": r.get("reviewCreatedVersion") or ""} for r in rows]
    return fetch


def fetch_to_csv(fetcher: Callable[[], list[dict]], path: Path, today: date,
                 window_days: int = WINDOW_DAYS) -> int:
    """Fetch, clean (so no raw text is written to disk), keep the window, save as CSV. Returns the row count."""
    reviews = in_window(clean_rows(fetcher()), today, window_days)
    write_csv(reviews, path)
    return len(reviews)


def load_reviews(db: sqlite3.Connection, run_id: str, reviews: list[Review]) -> None:
    """Store the reviews (already cleaned) and link them to the run."""
    for r in reviews:
        db.execute("INSERT OR IGNORE INTO reviews (review_id, posted_on, rating, redacted_text, app_version, run_id)"
                   " VALUES (?,?,?,?,?,?)", (r.review_id, r.posted_on, r.rating, r.text, r.app_version, run_id))
        db.execute("INSERT OR IGNORE INTO run_reviews VALUES (?,?)", (run_id, r.review_id))
    db.commit()


def run_reviews(db: sqlite3.Connection, run_id: str) -> list[Review]:
    rows = db.execute("SELECT r.review_id, r.posted_on, r.rating, r.redacted_text, r.app_version FROM reviews r"
                      " JOIN run_reviews x USING (review_id) WHERE x.run_id = ? ORDER BY r.posted_on, r.review_id",
                      (run_id,)).fetchall()
    return [Review(*r) for r in rows]
