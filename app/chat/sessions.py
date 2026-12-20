"""Anonymous conversations (tasks 5.12 and 5.17) and what an investor may see (architecture 12.2).

A conversation is a random token in a cookie; only its SHA-256 hash is stored. There are no accounts and no
personal details. `visible_messages` is the only way chat text is read, and it returns only:
fixed templates (kinds in TEMPLATE_KINDS), chat answers that passed the reviewer (status 'answered') and replies
a person approved. Failed drafts, flags, routing notes and model reasoning are never selected.
"""
import hashlib
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

from app.db.aliases import normalise_name
from app.guardrails import templates

EXPIRY_DAYS = 30
COOKIE = "chat_token"
TEMPLATE_KINDS = {"privacy", "refusal", "not_covered", "out_of_scope", "clarify"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Sessions:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def create(self) -> tuple[str, str]:
        """Returns (token for the cookie, conversation_id)."""
        token, cid, now = secrets.token_urlsafe(32), uuid.uuid4().hex, _now()
        self.db.execute("INSERT INTO conversations VALUES (?,?,?,?,NULL)",
                        (cid, _hash(token), now.isoformat(timespec="seconds"),
                         (now + timedelta(days=EXPIRY_DAYS)).isoformat(timespec="seconds")))
        self.db.commit()
        return token, cid

    def lookup(self, token: str | None) -> str | None:
        """The conversation_id for a cookie token, or None when unknown or expired."""
        if not token:
            return None
        row = self.db.execute("SELECT conversation_id, expires_at FROM conversations WHERE token_hash = ?",
                              (_hash(token),)).fetchone()
        if row is None or datetime.fromisoformat(row[1]) <= _now():
            return None
        return row[0]

    def purge_expired(self) -> int:
        """Delete expired conversations and their questions' link to them (the questions stay for staff)."""
        now = _now().isoformat(timespec="seconds")
        ids = [r[0] for r in self.db.execute("SELECT conversation_id FROM conversations WHERE expires_at <= ?", (now,))]
        for cid in ids:
            self.db.execute("UPDATE questions SET conversation_id = NULL WHERE conversation_id = ?", (cid,))
            self.db.execute("DELETE FROM conversations WHERE conversation_id = ?", (cid,))
        self.db.commit()
        return len(ids)

    def set_last_scheme(self, conversation_id: str, isin: str | None) -> None:
        if isin:
            self.db.execute("UPDATE conversations SET last_scheme_isin = ? WHERE conversation_id = ?",
                            (isin, conversation_id))
            self.db.commit()

    def follow_scheme(self, conversation_id: str, isin: str | None, mentions: list[str], last_name: str | None) -> None:
        """Remember the scheme just discussed. If the question named another one that could not be pinned down,
        forget the old one, so "and its exit load?" is never read as the wrong scheme."""
        if isin:
            self.set_last_scheme(conversation_id, isin)
            return
        if not mentions or not last_name:
            return
        last = set(normalise_name(last_name).split())
        if not any(set(normalise_name(m).split()) <= last for m in mentions):
            self.db.execute("UPDATE conversations SET last_scheme_isin = NULL WHERE conversation_id = ?",
                            (conversation_id,))
            self.db.commit()

    def last_scheme_name(self, conversation_id: str, knowledge: sqlite3.Connection) -> str | None:
        """Name of the last scheme discussed, for follow-up questions such as "and its exit load?"."""
        row = self.db.execute("SELECT last_scheme_isin FROM conversations WHERE conversation_id = ?",
                              (conversation_id,)).fetchone()
        if not row or not row[0]:
            return None
        found = knowledge.execute("SELECT scheme_name FROM schemes WHERE isin = ?", (row[0],)).fetchone()
        return found[0] if found else None


def mark_answered(db: sqlite3.Connection, question_id: str) -> None:
    """A chat answer that passed review goes to the investor without staff approval."""
    db.execute("UPDATE questions SET status = 'answered' WHERE question_id = ? AND status = 'drafted'", (question_id,))
    db.commit()


def investor_view(status: str, kind: str | None, text: str | None) -> tuple[str, str]:
    """(state, text) an investor may see for one question. Anything not explicitly allowed is 'waiting'."""
    if status == "rejected":
        return "rejected", templates.could_not_answer().text
    if status in ("answered", "approved") and kind == "answer" and text:
        return "answered", text
    if kind in TEMPLATE_KINDS and status in ("refused", "not_covered", "drafted") and text:
        return "answered", text
    return "waiting", templates.SENT_FOR_REVIEW


def visible_messages(db: sqlite3.Connection, conversation_id: str) -> list[dict]:
    rows = db.execute(
        "SELECT q.question_id, q.redacted_text, q.status, d.kind, d.text FROM questions q"
        " LEFT JOIN drafts d ON d.question_id = q.question_id AND d.version ="
        " (SELECT MAX(version) FROM drafts WHERE question_id = q.question_id)"
        " WHERE q.conversation_id = ? ORDER BY q.received_at, q.rowid", (conversation_id,)).fetchall()
    out = []
    for qid, asked, status, kind, text in rows:
        state, reply = investor_view(status, kind, text)
        out.append({"question_id": qid, "question": asked, "state": state, "reply": reply})
    return out
