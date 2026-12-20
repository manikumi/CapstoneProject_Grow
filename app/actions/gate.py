"""Approval gate (task 5.1): action types, states and the payload hash.

    pending -> approved -> executing -> executed | failed;  pending -> rejected;  failed -> approved (retry)

Each action is approved on its own; nothing here approves or runs another action. An edit changes the payload
hash and returns the action to `pending`.
"""
import json
import re
import sqlite3
from datetime import datetime, timezone

from app.db.payloads import payload_hash
from app.guardrails import advice, checks, pii

TYPES = ("doc_append_pulse", "doc_append_explainer", "gmail_draft")
EMAIL = re.compile(r"^[^@\s,]+@[^@\s,]+\.[A-Za-z]{2,}$")


class GateError(Exception):
    """The action is not in a state that allows this step."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get(db: sqlite3.Connection, action_id: str) -> dict:
    cur = db.execute("SELECT * FROM actions WHERE action_id = ?", (action_id,))
    row = cur.fetchone()
    if row is None:
        raise GateError("unknown action")
    return dict(zip([c[0] for c in cur.description], row))


def approve(db: sqlite3.Connection, action_id: str, user: str, shown_hash: str | None = None) -> dict:
    """pending -> approved, tied to the hash of the payload. `shown_hash` is the hash of what the approver saw."""
    action = get(db, action_id)
    if action["status"] != "pending":
        raise GateError(f"only a pending action can be approved (this one is {action['status']})")
    if payload_hash(action["payload"]) != action["payload_hash"]:
        raise GateError("the payload does not match its recorded hash")
    if shown_hash is not None and shown_hash != action["payload_hash"]:
        raise GateError("the content changed after this page was loaded; read it again before approving")
    done = db.execute("UPDATE actions SET status='approved', approved_by=?, approved_at=?, approved_hash=?"
                      " WHERE action_id=? AND status='pending' AND payload_hash=?",
                      (user, _now(), action["payload_hash"], action_id, action["payload_hash"])).rowcount
    db.commit()
    if done != 1:
        raise GateError("the action changed while it was being approved")
    return get(db, action_id)


def reject(db: sqlite3.Connection, action_id: str, user: str) -> dict:
    action = get(db, action_id)
    if action["status"] not in ("pending", "failed"):
        raise GateError(f"a {action['status']} action cannot be rejected")
    db.execute("UPDATE actions SET status='rejected', approved_by=NULL, approved_at=NULL, approved_hash=NULL,"
               " result=? WHERE action_id=?", (f"rejected by {user}", action_id))
    db.commit()
    return get(db, action_id)


def retry(db: sqlite3.Connection, action_id: str, user: str) -> dict:
    """failed -> approved (a person decided to try again, after checking the Doc or mailbox)."""
    action = get(db, action_id)
    if action["status"] != "failed":
        raise GateError("only a failed action can be retried")
    if not action["approved_hash"] or action["approved_hash"] != payload_hash(action["payload"]):
        raise GateError("the payload changed since approval; approve it again")
    db.execute("UPDATE actions SET status='approved', approved_by=?, approved_at=? WHERE action_id=?",
               (user, _now(), action_id))
    db.commit()
    return get(db, action_id)


def check_payload(kind: str, payload: str) -> list[str]:
    """Problems with an edited payload; empty means it can be saved."""
    problems: list[str] = []
    if not payload.strip():
        return ["the text is empty"]
    if kind == "doc_append_pulse":
        problems += checks.check_pulse(payload)
    elif kind == "doc_append_explainer":
        lines = [line.strip() for line in payload.splitlines()]
        bullets = [line[2:] for line in lines if line.startswith("- ")]
        links = [url.rstrip(".,;)") for url in checks.URL.findall(payload)]
        problems += checks.check_explainer(bullets, links)         # bullet cap, two links
        if pii.detect(payload):
            problems.append("personal data pattern in the explainer")
        if advice.classify("\n".join(x for x in lines if not x.startswith("- "))):    # bullets are checked above
            problems.append("advice wording in the explainer")
    elif kind == "gmail_draft":
        try:
            mail = json.loads(payload)
            to, subject, body = mail["to"], str(mail["subject"]), str(mail["body"])
        except (ValueError, KeyError, TypeError):
            return ["the email must be JSON with to, subject and body"]
        if not isinstance(to, list) or not to or not all(isinstance(t, str) and EMAIL.match(t) for t in to):
            problems.append("to must be a list of email addresses")
        if pii.detect(subject + "\n" + body):
            problems.append("personal data pattern in the email")
    else:
        problems.append("unknown action type")
    return problems


def edit(db: sqlite3.Connection, action_id: str, new_payload: str, user: str) -> list[str]:
    """Replace the payload. The hash changes and the action returns to pending, so it needs approval again.
    Returns the problems found; when there are any, nothing is changed."""
    action = get(db, action_id)
    if action["status"] not in ("pending", "approved", "failed"):
        raise GateError(f"a {action['status']} action cannot be edited")
    problems = check_payload(action["type"], new_payload)
    if problems:
        return problems
    target = action["target"]
    if action["type"] == "gmail_draft":                   # the screen must show where the draft will really go
        target = ",".join(json.loads(new_payload)["to"])
    db.execute("UPDATE actions SET payload=?, payload_hash=?, target=?, status='pending', approved_by=NULL, approved_at=NULL,"
               " approved_hash=NULL, result=? WHERE action_id=? AND status IN ('pending','approved','failed')",
               (new_payload, payload_hash(new_payload), target, f"edited by {user}", action_id))
    db.commit()
    return []
