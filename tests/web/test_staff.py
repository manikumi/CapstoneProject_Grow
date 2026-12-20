import json

import pytest

from app.actions import gate
from app.db.payloads import payload_hash
from tests.agents.test_coordinator import PASS, facts_turn, good_draft, route
from tests.web.conftest import PASSWORD, WORKFLOW, Env


def snapshot(db):
    return {t: db.execute(f"SELECT * FROM {t}").fetchall() for (t,) in
            db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}


def ask_ok(env, c, csrf, text="What is the expense ratio of Alpha Equity Fund?"):
    env.script(orchestrator=[route()], rag=[facts_turn(), good_draft()], reviewer=[PASS])
    assert c.post("/questions", data={"text": text, "csrf": csrf}).status_code == 303


def first_draft(env, status="drafted"):
    db = env.db()
    try:
        return db.execute("SELECT d.draft_id, q.question_id FROM drafts d JOIN questions q USING (question_id)"
                          " WHERE q.status = ? ORDER BY d.created_at", (status,)).fetchone()
    finally:
        db.close()


def seed_actions(env):
    db = env.db()
    db.execute("INSERT INTO weekly_runs (run_id, started_at, status) VALUES ('run1','t','completed')")
    mail = json.dumps({"to": ["team@example.com"], "subject": "Pulse", "body": "Body"}, sort_keys=True)
    for kind, target, payload in (("doc_append_pulse", "DOC1", "Pulse text"), ("doc_append_explainer", "DOC1", "Exp"),
                                  ("gmail_draft", "team@example.com", mail)):
        db.execute("INSERT INTO actions (action_id, run_id, type, target, payload, payload_hash, created_at)"
                   " VALUES (?,?,?,?,?,?,'t')", (kind, "run1", kind, target, payload, payload_hash(payload)))
    db.commit()
    db.close()


def approve(env, c, csrf, action_id):
    """Press Approve: the form carries the hash of the content shown."""
    db = env.db()
    shown = gate.get(db, action_id)["payload_hash"]
    db.close()
    return c.post(f"/actions/{action_id}/approve", data={"csrf": csrf, "payload_hash": shown})


# ---- login, session, CSRF -----------------------------------------------------------------------------------
@pytest.mark.parametrize("path", ["/queue", "/pulse", "/sources", "/approvals", "/explainers", "/"])
def test_staff_views_need_a_login(env, path):
    r = env.client().get(path)
    assert r.status_code == 303 and r.headers["location"] == "/login"


@pytest.mark.parametrize("path", ["/questions", "/drafts/x/approve", "/actions/x/approve", "/runs/weekly",
                                  "/explainers/x/retire", "/actions/x/edit", "/explainers/x/approve"])
def test_staff_posts_need_a_login(env, path):
    assert env.client().post(path, data={"csrf": "x"}).status_code == 401


def test_wrong_password_is_refused_and_throttled(env):
    c = env.client()
    for _ in range(5):
        assert c.post("/login", data={"password": "nope"}).status_code == 401
    assert c.post("/login", data={"password": PASSWORD}).status_code == 429     # locked out for the minute


def test_no_password_configured_means_nobody_logs_in(index, tmp_path):
    e = Env(index, tmp_path)
    e.deps.settings = e.settings.__class__(**{**e.settings.__dict__, "staff_password": ""})
    from app.main import create_app
    app = create_app(e.deps)
    from fastapi.testclient import TestClient
    assert TestClient(app).post("/login", data={"password": ""}).status_code == 401


def test_post_without_the_csrf_token_is_refused(env):
    c, csrf = env.staff()
    assert c.post("/questions", data={"text": "hello"}).status_code == 403
    assert c.post("/questions", data={"text": "hello", "csrf": "wrong"}).status_code == 403
    db = env.db()
    assert db.execute("SELECT COUNT(*) FROM questions").fetchone() == (0,)


def test_a_forged_cookie_is_refused(env):
    c = env.client()
    c.cookies.set("staff_session", "eyJ1c2VyIjoic3RhZmYiLCJjc3JmIjoieCIsImV4cCI6OTk5OTk5OTk5OTl9.forged")
    assert c.get("/queue").status_code == 303


def test_logout_ends_the_session(env):
    c, csrf = env.staff()
    r = c.post("/logout", data={"csrf": csrf})
    assert r.status_code == 303
    assert c.get("/queue").status_code == 303


def test_the_workflow_token_opens_nothing_but_the_weekly_run(env):
    c = env.client()
    h = {"Authorization": f"Bearer {WORKFLOW}"}
    assert c.get("/queue", headers=h).status_code == 303
    assert c.post("/questions", headers=h, data={"text": "x"}).status_code == 401
    assert c.post("/actions/x/approve", headers=h).status_code == 401


# ---- queue -------------------------------------------------------------------------------------------------
def test_added_question_appears_in_the_queue_with_its_draft(env):
    c, csrf = env.staff()
    ask_ok(env, c, csrf)
    page = c.get("/queue").text
    assert "What is the expense ratio of Alpha Equity Fund?" in page and "0.85%" in page
    assert "Last updated from sources" in page


def test_queue_shows_the_oldest_waiting_question_first(env):
    c, csrf = env.staff()
    ask_ok(env, c, csrf, "first question about Alpha Equity Fund")
    ask_ok(env, c, csrf, "second question about Alpha Equity Fund")
    page = c.get("/queue").text
    assert page.index("first question") < page.index("second question")


def test_pii_added_by_staff_is_stored_only_redacted(env):
    c, csrf = env.staff()
    c.post("/questions", data={"text": "My PAN is ABCDE1234F what is KYC?", "csrf": csrf})
    db = env.db()
    dump = json.dumps(snapshot(db))
    assert "ABCDE1234F" not in dump and "[PAN]" in dump
    assert "ABCDE1234F" not in c.get("/queue").text and env.model.calls == []


def test_flagged_item_shows_flags_and_no_reply_and_cannot_be_approved(env):
    bad = good_draft(source_id="scheme:INF999Z99999")
    env.script(orchestrator=[route()], rag=[facts_turn(), bad, bad])
    c, csrf = env.staff()
    c.post("/questions", data={"text": "expense ratio of Alpha Equity Fund?", "csrf": csrf})
    page = c.get("/queue").text
    assert "No suggested answer" in page and "Flagged:" in page
    draft_id, _ = first_draft(env, "flagged")
    assert c.post(f"/drafts/{draft_id}/approve", data={"csrf": csrf}).status_code == 409


def test_approve_changes_only_its_own_question(env):
    c, csrf = env.staff()
    ask_ok(env, c, csrf, "first question about Alpha Equity Fund")
    ask_ok(env, c, csrf, "second question about Alpha Equity Fund")
    db = env.db()
    first = db.execute("SELECT draft_id, question_id FROM drafts ORDER BY created_at, rowid LIMIT 1").fetchone()
    before = snapshot(db)
    assert c.post(f"/drafts/{first[0]}/approve", data={"csrf": csrf}).status_code == 303
    after = snapshot(db)
    assert {t for t in after if after[t] != before[t]} == {"questions"}
    changed = [r for r in after["questions"] if r not in before["questions"]]
    assert [r[0] for r in changed] == [first[1]] and changed[0][6] == "approved"


def test_reject_marks_only_that_question(env):
    c, csrf = env.staff()
    ask_ok(env, c, csrf)
    draft_id, qid = first_draft(env)
    assert c.post(f"/drafts/{draft_id}/reject", data={"csrf": csrf}).status_code == 303
    db = env.db()
    assert db.execute("SELECT status FROM questions WHERE question_id=?", (qid,)).fetchone() == ("rejected",)
    assert c.post(f"/drafts/{draft_id}/approve", data={"csrf": csrf}).status_code == 409   # already decided


def test_a_good_edit_creates_a_new_version_and_keeps_the_question_open(env):
    c, csrf = env.staff()
    ask_ok(env, c, csrf)
    draft_id, qid = first_draft(env)
    r = c.post(f"/drafts/{draft_id}/edit", data={"body": "The expense ratio is 0.85%.", "csrf": csrf})
    assert r.status_code == 303
    db = env.db()
    versions = db.execute("SELECT version, kind, flags FROM drafts WHERE question_id=? ORDER BY version", (qid,)).fetchall()
    assert [v[0] for v in versions] == [1, 2] and json.loads(versions[1][2]) == ["edited"]
    assert db.execute("SELECT status FROM questions WHERE question_id=?", (qid,)).fetchone() == ("drafted",)
    assert c.post(f"/drafts/{draft_id}/approve", data={"csrf": csrf}).status_code == 409   # old version


@pytest.mark.parametrize("body,reason", [
    ("Call me on 98765 43210 for details.", "personal data"),
    ("You should buy this fund now.", "advice"),
    ("The expense ratio is 0.95%.", "numbers not in the evidence"),
    ("One. Two. Three. Four.", "sentences"),
    ("See https://evil.example for more.", "link"),
])
def test_a_bad_edit_is_refused_and_not_stored(env, body, reason):
    c, csrf = env.staff()
    ask_ok(env, c, csrf)
    draft_id, qid = first_draft(env)
    db = env.db()
    before = snapshot(db)
    r = c.post(f"/drafts/{draft_id}/edit", data={"body": body, "csrf": csrf})
    assert r.status_code == 422 and reason in r.text
    assert snapshot(db) == before
    assert "98765" not in r.text


def test_a_flagged_item_can_be_answered_by_editing_with_a_source(env):
    bad = good_draft(source_id="scheme:INF999Z99999")
    env.script(orchestrator=[route()], rag=[facts_turn(), bad, bad])
    c, csrf = env.staff()
    c.post("/questions", data={"text": "expense ratio of Alpha Equity Fund?", "csrf": csrf})
    draft_id, qid = first_draft(env, "flagged")
    assert c.post(f"/drafts/{draft_id}/edit", data={"body": "Expense ratio is 0.85%.", "csrf": csrf}).status_code == 422
    r = c.post(f"/drafts/{draft_id}/edit", data={"body": "Expense ratio is 0.85%.",
                                                  "source_id": "scheme:INF000A00001", "csrf": csrf})
    assert r.status_code == 303
    new_id = env.db().execute("SELECT draft_id FROM drafts WHERE question_id=? AND version=2", (qid,)).fetchone()[0]
    assert c.post(f"/drafts/{new_id}/approve", data={"csrf": csrf}).status_code == 303


# ---- approvals ---------------------------------------------------------------------------------------------
def test_approvals_screen_shows_exact_payload_and_destination(env):
    seed_actions(env)
    c, _ = env.staff()
    page = c.get("/approvals").text
    assert "Pulse text" in page and "DOC1" in page and "team@example.com" in page
    assert env.mcp.calls == []                              # looking is not approving


def test_approving_one_action_runs_only_that_one(env):
    seed_actions(env)
    c, csrf = env.staff()
    db = env.db()
    before = snapshot(db)
    r = approve(env, c, csrf, "doc_append_pulse")
    assert r.status_code == 303
    assert [n for n, _ in env.mcp.calls] == ["append_to_google_doc"]
    after = snapshot(db)
    assert [r[0] for r in after["actions"] if r not in before["actions"]] == ["doc_append_pulse"]
    assert {a: s for a, s in db.execute("SELECT action_id, status FROM actions")} == {
        "doc_append_pulse": "executed", "doc_append_explainer": "pending", "gmail_draft": "pending"}
    assert approve(env, c, csrf, "doc_append_pulse").status_code == 409
    assert len(env.mcp.calls) == 1


def test_gmail_approval_makes_a_draft_never_a_send(env):
    seed_actions(env)
    c, csrf = env.staff()
    approve(env, c, csrf, "gmail_draft")
    assert [n for n, _ in env.mcp.calls] == ["create_gmail_draft"]


def test_no_mcp_means_nothing_is_approved(env):
    seed_actions(env)
    env.deps.mcp = None
    c, csrf = env.staff()
    assert c.post("/actions/doc_append_pulse/approve", data={"csrf": csrf}).status_code == 503
    db = env.db()
    assert db.execute("SELECT status FROM actions WHERE action_id='doc_append_pulse'").fetchone() == ("pending",)


def test_edit_over_http_changes_hash_and_needs_approval_again(env):
    seed_actions(env)
    c, csrf = env.staff()
    assert c.post("/actions/doc_append_pulse/edit", data={"payload": "Call 98765 43210", "csrf": csrf}).status_code == 422
    assert c.post("/actions/doc_append_pulse/edit", data={"payload": "Edited pulse", "csrf": csrf}).status_code == 303
    db = env.db()
    row = gate.get(db, "doc_append_pulse")
    assert row["payload"] == "Edited pulse" and row["payload_hash"] == payload_hash("Edited pulse")
    assert env.mcp.calls == []


def test_failed_action_can_be_retried_by_a_person(env):
    seed_actions(env)
    env.mcp.fail = RuntimeError("server down")
    c, csrf = env.staff()
    approve(env, c, csrf, "doc_append_pulse")
    assert "failed" in c.get("/approvals").text and "server down" in c.get("/approvals").text
    env.mcp.fail = None
    assert c.post("/actions/doc_append_pulse/retry", data={"csrf": csrf}).status_code == 303
    db = env.db()
    assert db.execute("SELECT status FROM actions WHERE action_id='doc_append_pulse'").fetchone() == ("executed",)


def test_reject_over_http(env):
    seed_actions(env)
    c, csrf = env.staff()
    assert c.post("/actions/gmail_draft/reject", data={"csrf": csrf}).status_code == 303
    assert env.mcp.calls == []


# ---- weekly pulse, sources, explainers ----------------------------------------------------------------------
def seed_weekly(env):
    db = env.db()
    db.execute("INSERT INTO weekly_runs (run_id, started_at, status, window_start, window_end) VALUES"
               " ('run1','2026-12-14T00:00:00','completed','2026-11-30','2026-12-14')")
    db.execute("INSERT INTO reviews VALUES ('r1','2026-12-10',1,'KYC is stuck','9','run1')")
    db.execute("INSERT INTO themes VALUES ('th1','run1',0,'KYC delays','KYC takes long',1,1)")
    db.execute("INSERT INTO review_labels VALUES ('run1','r1','th1')")
    db.execute("INSERT INTO pulses VALUES ('p1','run1','Weekly product pulse text',4,'pending','2026-12-14T00:00:00')")
    db.execute("INSERT INTO claims VALUES ('c1','pulse','p1','quote',NULL,'r1','KYC is stuck')")
    db.execute("INSERT INTO claims VALUES ('c2','draft','d1','Expense ratio is 0.85','scheme:INF000A00001',NULL,'expense_ratio: 0.85')")
    db.execute("INSERT INTO explainers VALUES ('e1','run1','exit load','[\"exit_load\"]',"
               "'[{\"text\":\"A fee\",\"source_id\":\"S01\"}]','[\"https://x.example/a\",\"https://x.example/b\"]','{}','active','t')")
    db.commit()
    db.close()


def test_pulse_view_with_counts_and_drill_down(env):
    seed_weekly(env)
    c, _ = env.staff()
    page = c.get("/pulse").text
    assert "Weekly product pulse text" in page and "KYC delays" in page and "1 reviews" in page
    drill = c.get("/pulse/themes/th1").text
    assert "KYC is stuck" in drill and "r1" in drill
    assert c.get("/pulse/themes/nope").status_code == 404


def test_run_now_starts_a_run_once_and_the_workflow_token_may_too(env):
    c, csrf = env.staff()
    assert c.post("/runs/weekly", data={"csrf": csrf}).status_code == 303
    assert env.started == [1]
    r = env.client().post("/runs/weekly", headers={"Authorization": f"Bearer {WORKFLOW}"})
    assert r.status_code == 202 and r.json()["status"] == "started" and len(env.started) == 2
    db = env.db()
    db.execute("INSERT INTO weekly_runs (run_id, started_at, status) VALUES ('busy', datetime('now'), 'running')")
    db.commit()
    assert env.client().post("/runs/weekly", headers={"Authorization": f"Bearer {WORKFLOW}"}).status_code == 409
    assert len(env.started) == 2
    assert env.client().post("/runs/weekly", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_sources_panel_links_claims_to_sources_and_reviews(env):
    seed_weekly(env)
    c, _ = env.staff()
    page = c.get("/sources").text
    assert "review r1" in page and "scheme:INF000A00001" in page and "expense_ratio: 0.85" in page
    assert "2026-12-10" in page                                   # last checked date of the scheme source
    only = c.get("/sources?owner=pulse").text
    assert "review r1" in only and "scheme:INF000A00001" not in only
    assert "built" in page.lower()


def test_sources_panel_warns_when_the_index_is_old(env, monkeypatch):
    c, _ = env.staff()
    assert "hours old" not in c.get("/sources").text
    monkeypatch.setattr("app.main._hours_old", lambda stamp: 40.0)
    assert "40 hours old" in c.get("/sources").text


def test_explainers_view_and_retire(env):
    seed_weekly(env)
    c, csrf = env.staff()
    assert "exit load" in c.get("/explainers").text and "active" in c.get("/explainers").text
    assert c.post("/explainers/e1/retire", data={"csrf": csrf}).status_code == 303
    db = env.db()
    assert db.execute("SELECT status FROM explainers").fetchone() == ("retired",)
    assert c.post("/explainers/e1/retire", data={"csrf": csrf}).status_code == 404


# ---- the approval screen matches what runs --------------------------------------------------------------------
def test_a_stale_approval_page_cannot_approve_changed_content(env):
    seed_actions(env)
    c, csrf = env.staff()
    old = payload_hash("Pulse text")
    assert old in c.get("/approvals").text
    c.post("/actions/doc_append_pulse/edit", data={"payload": "Changed in another tab", "csrf": csrf})
    r = c.post("/actions/doc_append_pulse/approve", data={"csrf": csrf, "payload_hash": old})
    assert r.status_code == 409 and "changed after this page was loaded" in r.text
    assert env.mcp.calls == []
    assert c.post("/actions/doc_append_pulse/approve", data={"csrf": csrf}).status_code == 409   # no hash at all


def test_editing_recipients_changes_the_destination_shown(env):
    seed_actions(env)
    c, csrf = env.staff()
    mail = json.dumps({"to": ["new@example.com"], "subject": "Pulse", "body": "Body"})
    assert c.post("/actions/gmail_draft/edit", data={"payload": mail, "csrf": csrf}).status_code == 303
    assert gate.get(env.db(), "gmail_draft")["target"] == "new@example.com"
    assert "<code>new@example.com</code>" in c.get("/approvals").text


def test_an_edited_explainer_keeps_its_bullet_cap_and_two_links(env):
    seed_actions(env)
    c, csrf = env.staff()
    links = "Sources: [1] https://a.example/x; [2] https://b.example/y"
    good = "Explainer: Exit load\r\n- An exit load is a fee. [1]\r\n" + links
    seven = "Explainer: Exit load\n" + "- A fee. [1]\n" * 7 + links
    one_link = "Explainer: Exit load\n- A fee. [1]\nSources: [1] https://a.example/x"
    for bad in (seven, one_link):
        r = c.post("/actions/doc_append_explainer/edit", data={"payload": bad, "csrf": csrf})
        assert r.status_code == 422
    assert c.post("/actions/doc_append_explainer/edit", data={"payload": good, "csrf": csrf}).status_code == 303
    assert "\r" not in gate.get(env.db(), "doc_append_explainer")["payload"]


def test_sources_panel_says_when_claims_are_cut_off(env, monkeypatch):
    seed_weekly(env)
    monkeypatch.setattr("app.main.CLAIM_LIMIT", 1)
    c, _ = env.staff()
    assert "Showing the newest 1 of 2 claims" in c.get("/sources").text


def test_run_now_says_what_happened(env):
    c, csrf = env.staff()
    r = c.post("/runs/weekly", data={"csrf": csrf})
    assert "Weekly run started" in c.get(r.headers["location"]).text
