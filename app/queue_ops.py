"""Staff decisions on drafts (task 5.6, 5.11): approve, edit, reject. Each touches only its own question."""
import json
import sqlite3
import uuid
from datetime import datetime, timezone

from app.agents.render import render_reply
from app.agents.tools import Tools
from app.guardrails import checks, pii

MAX_EDIT_CHARS = 700


class QueueError(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _latest(db: sqlite3.Connection, draft_id: str) -> dict:
    row = db.execute("SELECT d.draft_id, d.question_id, d.version, d.kind, d.text, d.source_id, d.routing_note,"
                     " q.status, (SELECT MAX(version) FROM drafts WHERE question_id = d.question_id)"
                     " FROM drafts d JOIN questions q USING (question_id) WHERE d.draft_id = ?",
                     (draft_id,)).fetchone()
    if row is None:
        raise QueueError("unknown draft")
    keys = ("draft_id", "question_id", "version", "kind", "text", "source_id", "routing_note", "status", "newest")
    d = dict(zip(keys, row))
    if d["version"] != d["newest"]:
        raise QueueError("this is not the newest version of the draft")
    if d["status"] not in ("drafted", "flagged"):
        raise QueueError(f"the question is already {d['status']}")
    return d


def approve(db: sqlite3.Connection, draft_id: str) -> None:
    d = _latest(db, draft_id)
    if d["kind"] != "answer" or not d["text"].strip():
        raise QueueError("a flagged item has no reply to approve: edit it first")
    db.execute("UPDATE questions SET status='approved' WHERE question_id=?", (d["question_id"],))
    db.commit()


def reject(db: sqlite3.Connection, draft_id: str) -> None:
    d = _latest(db, draft_id)
    db.execute("UPDATE questions SET status='rejected' WHERE question_id=?", (d["question_id"],))
    db.commit()


def edit(db: sqlite3.Connection, tools: Tools, draft_id: str, body: str, source_id: str = "") -> list[str]:
    """A human edit passes the same gates as a model draft. Returns the problems; when there are any, nothing is saved
    (and the typed text is not kept)."""
    d = _latest(db, draft_id)
    body = body.strip()
    source_id = (source_id or d["source_id"] or "").strip()
    if len(body) > MAX_EDIT_CHARS:
        return [f"the reply is longer than {MAX_EDIT_CHARS} characters"]
    if pii.detect(body):                    # say so without echoing any of the typed digits
        return ["personal data pattern in the reply: remove it before saving"]
    text = tools.source_text(source_id) if source_id else None
    info = tools.source_info(source_id) if source_id else None
    if not source_id or text is None or info is None:
        return ["choose a source_id that exists in the index"]
    problems = checks.check_reply([body], source_id, [{"claim": "human edit", "quote": text}],
                                  returned_ids={source_id}, source_text=lambda _: text)
    if problems:
        return problems
    url, fetched_on = info
    reply = render_reply([body], url, fetched_on)
    draft_id_new = uuid.uuid4().hex
    db.execute("INSERT INTO drafts VALUES (?,?,?,?,?,?,?,?,?,?)",
               (draft_id_new, d["question_id"], d["version"] + 1, "answer", reply.text, source_id, fetched_on,
                json.dumps(["edited"]), d["routing_note"], _now()))
    db.execute("INSERT INTO claims VALUES (?,?,?,?,?,?,?)",
               (uuid.uuid4().hex, "draft", draft_id_new, body, source_id, None,
                "human edit, checked against the source text"))
    db.execute("UPDATE questions SET status='drafted' WHERE question_id=?", (d["question_id"],))
    db.commit()
    return []
