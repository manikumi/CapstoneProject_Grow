"""Executor (task 5.2): runs an approved action, and only that one.

Rules: the action must be `approved`; its payload hash must equal the one approved; it is claimed with one
atomic update, so an action never runs twice; a timeout is marked failed with a note to check first.
The executor never approves, edits or starts another action.
"""
import json
import sqlite3
from dataclasses import dataclass
from typing import Protocol

from app.actions.gate import GateError, get
from app.db.payloads import payload_hash

TIMEOUT_NOTE = "Timed out. Check the Google Doc or mailbox before retrying."


class McpLike(Protocol):
    def call_tool(self, name: str, arguments: dict) -> str: ...


@dataclass
class ExecResult:
    action_id: str
    status: str                  # executed | failed
    note: str


def tool_call(action: dict) -> tuple[str, dict]:
    """The one MCP call for an action. Doc text starts with a blank line so sections stay apart."""
    if action["type"] in ("doc_append_pulse", "doc_append_explainer"):
        if not action["target"]:
            raise ValueError("no Google Doc is configured for this action")
        return "append_to_google_doc", {"documentId": action["target"], "text": "\n\n" + action["payload"]}
    if action["type"] == "gmail_draft":
        mail = json.loads(action["payload"])
        if not mail.get("to"):
            raise ValueError("no recipients are configured for this email")
        return "create_gmail_draft", {"to": ", ".join(mail["to"]), "subject": mail["subject"], "body": mail["body"]}
    raise ValueError("unknown action type")


class Executor:
    def __init__(self, db: sqlite3.Connection, mcp: McpLike):
        self.db, self.mcp = db, mcp

    def _finish(self, action_id: str, status: str, note: str) -> ExecResult:
        self.db.execute("UPDATE actions SET status=?, result=? WHERE action_id=?", (status, note, action_id))
        self.db.commit()
        return ExecResult(action_id, status, note)

    def execute(self, action_id: str) -> ExecResult:
        action = get(self.db, action_id)
        if action["status"] != "approved":
            raise GateError(f"only an approved action can run (this one is {action['status']})")
        current = payload_hash(action["payload"])
        if not (current == action["payload_hash"] == action["approved_hash"]):
            self.db.execute("UPDATE actions SET status='pending', approved_by=NULL, approved_at=NULL,"
                            " approved_hash=NULL WHERE action_id=?", (action_id,))
            self.db.commit()
            raise GateError("the payload no longer matches what was approved; approve it again")
        claimed = self.db.execute("UPDATE actions SET status='executing' WHERE action_id=? AND status='approved'",
                                  (action_id,)).rowcount
        self.db.commit()
        if claimed != 1:
            raise GateError("the action is already running or finished")
        try:
            name, args = tool_call(action)
            return self._finish(action_id, "executed", self.mcp.call_tool(name, args)[:300] or "ok")
        except (TimeoutError,):
            return self._finish(action_id, "failed", TIMEOUT_NOTE)
        except Exception as exc:
            return self._finish(action_id, "failed", f"{type(exc).__name__}: {str(exc)[:200]}")
