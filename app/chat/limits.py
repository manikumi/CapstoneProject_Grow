"""Chat limits (task 5.18): message length, messages per minute per conversation, daily model calls."""
import re
import sqlite3
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from app.guardrails import advice, pii

MAX_CHARS = 500
PER_MINUTE = 5
DAILY_MODEL_CALLS = 300
ACCESS_ATTEMPTS = 8            # wrong access codes per minute per address


class RateLimiter:
    def __init__(self, per_minute: int = PER_MINUTE):
        self.per_minute = per_minute
        self._seen: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        window = self._seen[key]
        while window and window[0] <= now - 60:
            window.popleft()
        if len(window) >= self.per_minute:
            return False
        window.append(now)
        return True

    def count(self, key: str, now: float | None = None) -> int:
        now = time.time() if now is None else now
        return sum(1 for t in self._seen[key] if t > now - 60)


def too_long(text: str) -> bool:
    return len(text) > MAX_CHARS


def model_calls_today(db: sqlite3.Connection) -> int:
    """Questions today that reached the agents (the gates make no model call and do not count). A run that failed
    before it had an intent is flagged, and counts too: it may have called the model."""
    start = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return db.execute("SELECT COUNT(*) FROM questions WHERE received_at >= ? AND (intent IS NOT NULL OR status = 'flagged')",
                      (start,)).fetchone()[0]


def would_call_model(text: str) -> bool:
    """False when a code gate answers the question at once, so the daily cap never blocks refusals."""
    return not pii.detect(text) and advice.classify(re.sub(r"\s+", " ", text)) is None


def daily_cap_reached(db: sqlite3.Connection, text: str, cap: int = DAILY_MODEL_CALLS) -> bool:
    return would_call_model(text) and model_calls_today(db) >= cap
