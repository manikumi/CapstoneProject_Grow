import asyncio
import json
import re
from pathlib import Path

import pytest

from app.actions import gate
from app.actions.executor import TIMEOUT_NOTE, Executor
from app.actions.mcp_client import ALLOWED_TOOLS, McpClient, McpToolError, sse_url
from app.db.app_db import open_app_db
from app.db.payloads import payload_hash
from tests.fakes.mcp import FakeMcp

MAIL = json.dumps({"to": ["team@example.com"], "subject": "Weekly pulse", "body": "Pulse text"}, sort_keys=True)


@pytest.fixture
def db():
    d = open_app_db(":memory:")
    d.execute("INSERT INTO weekly_runs (run_id, started_at, status) VALUES ('run1','t','completed')")
    for kind, target, payload in (("doc_append_pulse", "DOC1", "Pulse text"),
                                  ("doc_append_explainer", "DOC1", "Explainer text"),
                                  ("gmail_draft", "team@example.com", MAIL)):
        d.execute("INSERT INTO actions (action_id, run_id, type, target, payload, payload_hash, status, created_at)"
                  " VALUES (?,?,?,?,?,?,'pending','t')", (kind, "run1", kind, target, payload, payload_hash(payload)))
    d.commit()
    yield d
    d.close()


def snapshot(db):
    out = {}
    for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        out[t] = db.execute(f"SELECT * FROM {t}").fetchall()
    return out


def changed_rows(before, after):
    return {t: [r for r in after[t] if r not in before[t]] for t in after if after[t] != before[t]}


def status(db, aid):
    return db.execute("SELECT status FROM actions WHERE action_id=?", (aid,)).fetchone()[0]


def test_approving_and_running_one_action_leaves_the_others_pending(db):
    mcp = FakeMcp()
    before = snapshot(db)
    gate.approve(db, "doc_append_pulse", "sam")
    result = Executor(db, mcp).execute("doc_append_pulse")
    assert result.status == "executed"
    assert status(db, "doc_append_explainer") == "pending" and status(db, "gmail_draft") == "pending"
    assert set(changed_rows(before, snapshot(db))) == {"actions"}
    assert [r[0] for r in changed_rows(before, snapshot(db))["actions"]] == ["doc_append_pulse"]
    assert mcp.calls == [("append_to_google_doc", {"documentId": "DOC1", "text": "\n\nPulse text"})]


def test_gmail_action_creates_a_draft_and_never_sends(db):
    mcp = FakeMcp()
    gate.approve(db, "gmail_draft", "sam")
    Executor(db, mcp).execute("gmail_draft")
    assert mcp.calls == [("create_gmail_draft", {"to": "team@example.com", "subject": "Weekly pulse", "body": "Pulse text"})]
    assert all(name != "send_gmail" for name, _ in mcp.calls)


def test_nothing_runs_without_approval(db):
    mcp = FakeMcp()
    with pytest.raises(gate.GateError):
        Executor(db, mcp).execute("doc_append_pulse")
    assert mcp.calls == [] and status(db, "doc_append_pulse") == "pending"


def test_an_executed_action_cannot_run_again(db):
    mcp = FakeMcp()
    gate.approve(db, "doc_append_pulse", "sam")
    ex = Executor(db, mcp)
    ex.execute("doc_append_pulse")
    with pytest.raises(gate.GateError):
        ex.execute("doc_append_pulse")
    with pytest.raises(gate.GateError):
        gate.approve(db, "doc_append_pulse", "sam")
    assert len(mcp.calls) == 1


def test_an_edit_returns_to_pending_with_a_new_hash_and_must_be_approved_again(db):
    gate.approve(db, "doc_append_pulse", "sam")
    old = gate.get(db, "doc_append_pulse")["payload_hash"]
    assert gate.edit(db, "doc_append_pulse", "Better pulse text", "sam") == []
    row = gate.get(db, "doc_append_pulse")
    assert row["status"] == "pending" and row["payload_hash"] != old and row["approved_hash"] is None
    mcp = FakeMcp()
    with pytest.raises(gate.GateError):
        Executor(db, mcp).execute("doc_append_pulse")
    assert mcp.calls == []


def test_a_payload_changed_after_approval_cannot_execute(db):
    gate.approve(db, "doc_append_pulse", "sam")
    db.execute("UPDATE actions SET payload='tampered' WHERE action_id='doc_append_pulse'")   # outside the gate
    mcp = FakeMcp()
    with pytest.raises(gate.GateError):
        Executor(db, mcp).execute("doc_append_pulse")
    assert mcp.calls == [] and status(db, "doc_append_pulse") == "pending"


def test_edit_with_personal_data_is_refused_and_changes_nothing(db):
    before = snapshot(db)
    problems = gate.edit(db, "doc_append_pulse", "Call me on 98765 43210", "sam")
    assert problems and snapshot(db) == before


def test_edit_of_an_email_needs_valid_json_and_addresses(db):
    assert gate.edit(db, "gmail_draft", "not json", "sam")
    assert gate.edit(db, "gmail_draft", json.dumps({"to": ["nope"], "subject": "s", "body": "b"}), "sam")
    assert gate.edit(db, "gmail_draft", json.dumps({"to": ["a@example.com"], "subject": "s", "body": "b"}), "sam") == []


def test_pulse_edit_over_250_words_is_refused(db):
    assert gate.edit(db, "doc_append_pulse", "word " * 260, "sam")


def test_reject_changes_only_that_action(db):
    before = snapshot(db)
    gate.reject(db, "gmail_draft", "sam")
    assert [r[0] for r in changed_rows(before, snapshot(db))["actions"]] == ["gmail_draft"]
    with pytest.raises(gate.GateError):
        gate.approve(db, "gmail_draft", "sam")


def test_failure_is_recorded_and_retry_needs_a_person(db):
    gate.approve(db, "doc_append_pulse", "sam")
    res = Executor(db, FakeMcp(fail=RuntimeError("boom"))).execute("doc_append_pulse")
    assert res.status == "failed" and "boom" in res.note
    ok = FakeMcp()
    with pytest.raises(gate.GateError):
        Executor(db, ok).execute("doc_append_pulse")             # failed is not approved: nothing runs by itself
    gate.retry(db, "doc_append_pulse", "sam")
    assert Executor(db, ok).execute("doc_append_pulse").status == "executed" and len(ok.calls) == 1


def test_a_timeout_says_to_check_first(db):
    gate.approve(db, "doc_append_pulse", "sam")
    res = Executor(db, FakeMcp(fail=TimeoutError())).execute("doc_append_pulse")
    assert (res.status, res.note) == ("failed", TIMEOUT_NOTE)


def test_missing_target_or_recipients_fail_without_a_call(db):
    db.execute("UPDATE actions SET target='' WHERE action_id='doc_append_pulse'")
    gate.approve(db, "doc_append_pulse", "sam")
    mcp = FakeMcp()
    assert Executor(db, mcp).execute("doc_append_pulse").status == "failed" and mcp.calls == []


def test_retry_after_an_edit_is_refused(db):
    gate.approve(db, "doc_append_pulse", "sam")
    Executor(db, FakeMcp(fail=RuntimeError("x"))).execute("doc_append_pulse")
    gate.edit(db, "doc_append_pulse", "New text", "sam")
    with pytest.raises(gate.GateError):
        gate.retry(db, "doc_append_pulse", "sam")


# ---- the real client, with the network replaced ---------------------------------------------------------------
def test_url_is_normalised_to_the_sse_path():
    assert sse_url("host.example") == "https://host.example/sse"
    assert sse_url("https://host.example/") == "https://host.example/sse"
    assert sse_url("http://host.example/sse") == "http://host.example/sse"


def test_client_cannot_call_send_gmail():
    assert ALLOWED_TOOLS == {"append_to_google_doc", "create_gmail_draft"}
    with pytest.raises(PermissionError):
        McpClient("host.example", "t" * 40).call_tool("send_gmail", {})


def test_client_sends_the_bearer_token_and_returns_the_text(monkeypatch):
    import mcp
    import mcp.client.sse as sse
    seen = {}

    class Ctx:
        def __init__(self, value=None):
            self.value = value

        async def __aenter__(self):
            return self.value

        async def __aexit__(self, *a):
            return False

    def fake_sse(url, headers=None, **kw):
        seen["url"], seen["headers"] = url, headers
        return Ctx(("r", "w"))

    class Session(Ctx):
        def __init__(self, r, w):
            super().__init__(self)

        async def initialize(self):
            pass

        async def call_tool(self, name, args):
            seen["call"] = (name, args)
            return type("R", (), {"isError": False, "content": [type("C", (), {"text": "Draft created. Draft ID: 1"})()]})()

    monkeypatch.setattr(sse, "sse_client", fake_sse)
    monkeypatch.setattr(mcp, "ClientSession", Session)
    out = McpClient("host.example", "tok" * 15).call_tool("create_gmail_draft", {"to": "a@example.com"})
    assert out == "Draft created. Draft ID: 1"
    assert seen["headers"] == {"Authorization": "Bearer " + "tok" * 15} and seen["url"] == "https://host.example/sse"
    assert seen["call"][0] == "create_gmail_draft"


@pytest.mark.parametrize("failed", [True, False])
def test_a_tool_error_from_the_server_is_a_failure(monkeypatch, failed):
    """Uses the installed MCP result type, so a renamed field cannot make a failed call look successful."""
    import mcp
    import mcp.client.sse as sse
    from mcp import types

    result = types.CallToolResult.model_validate(
        {"content": [{"type": "text", "text": "Failed to append"}], "isError": failed})

    class Streams:
        async def __aenter__(self):
            return ("r", "w")

        async def __aexit__(self, *a):
            return False

    class Session:
        def __init__(self, r, w):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def initialize(self):
            pass

        async def call_tool(self, name, args):
            return result

    monkeypatch.setattr(sse, "sse_client", lambda *a, **k: Streams())
    monkeypatch.setattr(mcp, "ClientSession", Session)
    client = McpClient("host.example", "t" * 40)
    if failed:
        with pytest.raises(McpToolError, match="Failed to append"):
            client.call_tool("append_to_google_doc", {})
    else:
        assert client.call_tool("append_to_google_doc", {}) == "Failed to append"


def test_a_slow_server_times_out(monkeypatch):
    import mcp.client.sse as sse

    class Slow:
        async def __aenter__(self):
            await asyncio.sleep(5)

        async def __aexit__(self, *a):
            return False
    monkeypatch.setattr(sse, "sse_client", lambda *a, **k: Slow())
    with pytest.raises(TimeoutError):
        McpClient("host.example", "t" * 40, timeout=0.05).call_tool("append_to_google_doc", {})


def test_only_the_executor_module_uses_the_mcp_client():
    for path in Path("app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "mcp_client" in text and path.name not in ("mcp_client.py",):
            assert path.as_posix() in ("app/main.py",), path          # main only builds it at startup
    for folder in ("agents", "weekly", "chat", "guardrails"):
        for path in Path("app", folder).glob("*.py"):
            assert not re.search(r"(?m)^\s*(from|import)\s+app\.actions", path.read_text(encoding="utf-8")), path
