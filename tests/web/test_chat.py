import json

import pytest

from app.agents.models import Draft
from app.chat import limits, sessions
from app.guardrails import templates
from tests.agents.test_coordinator import PASS, facts_turn, good_draft, route
from tests.web.conftest import CODE, Env

Q = "What is the expense ratio of Alpha Equity Fund?"


def say(c, text):
    return c.post("/chat/messages", json={"text": text})


def last(r):
    return r.json()["messages"][-1]


def answer_script(env):
    env.script(orchestrator=[route()], rag=[facts_turn(), good_draft()], reviewer=[PASS])


# ---- access -----------------------------------------------------------------------------------------------
def test_chat_page_loads_with_the_facts_only_notice(env):
    page = env.client().get("/chat").text
    assert "Facts only, no investment advice" in page and "Access code" in page


def test_chat_is_off_when_no_access_code_is_configured(index, tmp_path):
    e = Env(index, tmp_path, code="")
    c = e.client()
    assert "not available" in c.get("/chat").text
    assert c.post("/chat/access", json={"code": ""}).status_code == 503


def test_wrong_code_is_refused_and_attempts_are_limited(env):
    c = env.client()
    for _ in range(8):
        assert c.post("/chat/access", json={"code": "nope"}).status_code == 403
    assert c.post("/chat/access", json={"code": CODE}).status_code == 429


def test_the_right_code_gives_an_httponly_cookie_that_holds_only_a_random_token(env):
    c = env.client()
    r = c.post("/chat/access", json={"code": CODE})
    cookie = r.headers["set-cookie"]
    assert "chat_token=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=2592000" in cookie
    token = c.cookies.get("chat_token")
    db = env.db()
    (stored,) = db.execute("SELECT token_hash FROM conversations").fetchone()
    assert stored != token and len(token) >= 40


def test_no_cookie_no_messages(env):
    c = env.client()
    assert c.get("/chat/messages").status_code == 401
    assert say(c, Q).status_code == 401
    assert say(env.client(), Q).status_code == 401


def test_a_form_post_is_refused_so_other_sites_cannot_post_for_a_visitor(env):
    c = env.investor()
    assert c.post("/chat/messages", data={"text": Q}).status_code == 415
    assert env.model.calls == []


def test_bad_json_is_a_400_not_a_crash(env):
    c = env.investor()
    r = c.post("/chat/messages", content=b"{oops", headers={"content-type": "application/json"})
    assert r.status_code == 400


# ---- immediate templates -----------------------------------------------------------------------------------
def test_pii_gets_the_privacy_notice_at_once_and_is_shown_and_stored_redacted(env):
    c = env.investor()
    r = say(c, "My PAN is ABCDE1234F, why is KYC pending?")
    m = last(r)
    assert m["state"] == "answered" and m["reply"] == templates.PRIVACY
    assert m["question"] == "My PAN is [PAN], why is KYC pending?"
    assert env.model.calls == []
    db = env.db()
    dump = json.dumps([db.execute(f"SELECT * FROM {t}").fetchall() for t in ("questions", "drafts", "claims")])
    assert "ABCDE1234F" not in dump and "ABCDE1234F" not in r.text and "ABCDE1234F" not in c.get("/chat/messages").text


def test_advice_gets_a_refusal_with_a_link_at_once(env):
    m = last(say(env.investor(), "Should I invest in Alpha Equity Fund?"))
    assert m["state"] == "answered" and "sebi.gov.in" in m["reply"] and env.model.calls == []


def test_unknown_scheme_is_answered_at_once_and_names_what_was_searched(env):
    env.script(orchestrator=[route(mentions=("Zzyzx Quantum Fund",))],
               rag=[[("resolve_scheme", {"name": "Zzyzx Quantum Fund", "plan": "any"})], Draft(status="not_covered")])
    m = last(say(env.investor(), "exit load of Zzyzx Quantum Fund"))
    assert m["state"] == "answered" and "scheme list" in m["reply"]


def test_unclear_scheme_asks_which_one_at_once(env):
    env.script(orchestrator=[route(mentions=("Gamma",))],
               rag=[[("resolve_scheme", {"name": "Gamma", "plan": "any"})], Draft(status="needs_clarification")])
    m = last(say(env.investor(), "exit load of gamma fund"))
    assert m["state"] == "answered" and "Gamma Midcap Fund Direct Growth" in m["reply"]


# ---- answers and review ------------------------------------------------------------------------------------
def test_an_answer_that_passes_review_is_shown_at_once(env):
    answer_script(env)
    c = env.investor()
    m = last(say(c, Q))
    assert set(m) == {"question_id", "question", "state", "reply"}        # no flags, notes or reasoning
    assert m["state"] == "answered"
    assert "0.85%" in m["reply"] and "Last updated from sources: 2026-12-10" in m["reply"]
    assert m["reply"].count("http") == 1
    assert env.db().execute("SELECT status FROM questions").fetchone() == ("answered",)


def test_a_staff_question_still_waits_for_approval(env):
    answer_script(env)
    staff, csrf = env.staff()
    staff.post("/questions", data={"text": Q, "csrf": csrf})
    assert env.db().execute("SELECT status FROM questions").fetchone() == ("drafted",)


def flagged_script(env):
    bad = good_draft(source_id="scheme:INF999Z99999")
    env.script(orchestrator=[route()], rag=[facts_turn(), bad, bad])


def flagged_draft(env):
    return env.db().execute("SELECT draft_id FROM drafts ORDER BY version DESC").fetchone()[0]


def test_a_flagged_question_is_answered_after_staff_write_and_approve_a_reply(env):
    answer_script(env)
    c = env.investor()
    say(c, Q)
    source = env.db().execute("SELECT source_id FROM drafts").fetchone()[0]
    flagged_script(env)
    assert last(say(c, Q))["state"] == "waiting"
    staff, csrf = env.staff()
    qid = env.db().execute("SELECT question_id FROM questions WHERE status='flagged'").fetchone()[0]

    def newest():
        return env.db().execute("SELECT draft_id FROM drafts WHERE question_id=? ORDER BY version DESC",
                                (qid,)).fetchone()[0]

    staff.post(f"/drafts/{newest()}/edit",
               data={"body": "The expense ratio is 0.85% a year.", "source_id": source, "csrf": csrf})
    assert last(c.get("/chat/messages"))["state"] == "waiting"           # an edit alone is not approval
    staff.post(f"/drafts/{newest()}/approve", data={"csrf": csrf})
    m = last(c.get("/chat/messages"))
    assert m["state"] == "answered" and "a year" in m["reply"]


def test_rejected_draft_gives_the_fixed_message_with_an_official_link(env):
    flagged_script(env)
    c = env.investor()
    say(c, Q)
    staff, csrf = env.staff()
    staff.post(f"/drafts/{flagged_draft(env)}/reject", data={"csrf": csrf})
    m = c.get("/chat/messages").json()["messages"][-1]
    assert m["state"] == "rejected" and m["reply"] == templates.could_not_answer().text and "sebi.gov.in" in m["reply"]
    assert "0.85" not in m["reply"]


def test_a_flagged_item_never_shows_its_flags_or_reasoning(env):
    bad = good_draft(source_id="scheme:INF999Z99999")
    env.script(orchestrator=[route(note="secret routing note")], rag=[facts_turn(), bad, bad])
    c = env.investor()
    r = say(c, Q)
    assert last(r)["state"] == "waiting" and last(r)["reply"] == templates.SENT_FOR_REVIEW
    for leak in ("secret routing note", "flagged", "source_id", "INF999Z99999", "review failed"):
        assert leak not in r.text


def test_investor_view_only_lets_fixed_templates_and_approved_replies_through():
    s = sessions.investor_view
    assert s("drafted", "answer", "secret draft")[0] == "waiting" and "secret" not in s("drafted", "answer", "secret draft")[1]
    assert s("flagged", "flagged", "")[0] == "waiting"
    assert s("approved", "answer", "ok text") == ("answered", "ok text")
    assert s("answered", "answer", "ok text") == ("answered", "ok text")
    assert s("approved", "flagged", "x")[0] == "waiting"
    assert s("new", None, None)[0] == "waiting"
    assert s("drafted", "weird_kind", "text")[0] == "waiting"


# ---- isolation ---------------------------------------------------------------------------------------------
def test_one_conversation_cannot_read_another(env):
    env.script(orchestrator=[route(intent="out_of_scope", route="not_covered", mentions=())] * 2)
    a, b = env.investor(), env.investor()
    say(a, "alpha visitor asks the weather")
    say(b, "beta visitor asks the weather")
    assert "alpha visitor" in a.get("/chat/messages").text and "beta visitor" not in a.get("/chat/messages").text
    assert "beta visitor" in b.get("/chat/messages").text and "alpha visitor" not in b.get("/chat/messages").text


def test_a_made_up_or_stolen_looking_token_gets_nothing(env):
    env.investor()
    c = env.client()
    c.cookies.set("chat_token", "A" * 43)
    assert c.get("/chat/messages").status_code == 401


def test_chat_visitors_cannot_call_staff_routes(env):
    seed = env.db()
    seed.execute("INSERT INTO weekly_runs (run_id, started_at, status) VALUES ('r','t','completed')")
    seed.execute("INSERT INTO actions (action_id, run_id, type, target, payload, payload_hash, created_at) VALUES"
                 " ('a1','r','doc_append_pulse','DOC1','p','h','t')")
    seed.commit()
    c = env.investor()
    for path in ("/queue", "/pulse", "/sources", "/approvals", "/explainers"):
        assert c.get(path).status_code == 303
    for path in ("/questions", "/drafts/x/approve", "/drafts/x/edit", "/drafts/x/reject", "/actions/a1/approve",
                 "/actions/a1/reject", "/runs/weekly", "/explainers/x/retire"):
        assert c.post(path, data={"csrf": "x"}).status_code == 401
    assert env.mcp.calls == [] and env.started == []
    assert env.db().execute("SELECT status FROM actions").fetchone() == ("pending",)


def test_the_staff_cookie_does_not_open_a_conversation(env):
    staff, _ = env.staff()
    assert staff.get("/chat/messages").status_code == 401


def test_expired_conversations_stop_working(env):
    c = env.investor()
    db = env.db()
    db.execute("UPDATE conversations SET expires_at = '2000-01-01T00:00:00+00:00'")
    db.commit()
    assert c.get("/chat/messages").status_code == 401
    assert sessions.Sessions(db).purge_expired() == 1
    assert db.execute("SELECT COUNT(*) FROM conversations").fetchone() == (0,)


def test_conversations_last_30_days(env):
    env.investor()
    db = env.db()
    created, expires = db.execute("SELECT created_at, expires_at FROM conversations").fetchone()
    from datetime import datetime
    assert (datetime.fromisoformat(expires) - datetime.fromisoformat(created)).days == 30


# ---- follow-ups ----------------------------------------------------------------------------------------------
def test_follow_up_uses_the_last_scheme_discussed(env):
    answer_script(env)
    c = env.investor()
    say(c, Q)
    env.script(orchestrator=[route(intent="out_of_scope", route="not_covered", mentions=())])
    say(c, "and its exit load?")
    assert "Last scheme discussed: Alpha Equity Fund Direct Growth" in env.model.calls[-1]["messages"]
    other = env.investor()
    env.script(orchestrator=[route(intent="out_of_scope", route="not_covered", mentions=())])
    say(other, "and its exit load?")
    assert "Last scheme discussed" not in env.model.calls[-1]["messages"]      # not carried between conversations


# ---- limits -----------------------------------------------------------------------------------------------
def test_long_messages_are_refused_before_anything_is_stored(env):
    c = env.investor()
    r = say(c, "x" * (limits.MAX_CHARS + 1))
    assert r.status_code == 413 and env.db().execute("SELECT COUNT(*) FROM questions").fetchone() == (0,)
    assert say(c, "   ").status_code == 400


def test_messages_per_minute_are_limited(env):
    c = env.investor()
    codes = [say(c, "Should I invest in Alpha Equity Fund?").status_code for _ in range(limits.PER_MINUTE + 1)]
    assert codes[:-1] == [200] * limits.PER_MINUTE and codes[-1] == 429


def test_daily_model_cap_blocks_model_questions_but_not_gates(env, monkeypatch):
    monkeypatch.setattr(limits, "model_calls_today", lambda db: limits.DAILY_MODEL_CALLS)
    c = env.investor()
    assert say(c, Q).status_code == 503 and env.model.calls == []
    assert say(c, "Should I invest in Alpha Equity Fund?").status_code == 200       # refusals cost no model call
    assert say(c, "My PAN is ABCDE1234F").status_code == 200


def test_model_calls_today_counts_only_questions_that_reached_the_model(env):
    env.script(orchestrator=[route(intent="out_of_scope", route="not_covered", mentions=())])
    c = env.investor()
    say(c, "Should I invest in Alpha Equity Fund?")
    say(c, "what is the weather")
    assert limits.model_calls_today(env.db()) == 1


def test_the_page_uses_text_nodes_so_typed_html_cannot_run(env):
    page = env.client().get("/chat").text
    assert "textContent" in page and "innerHTML" not in page


def last_scheme(env):
    return env.db().execute("SELECT last_scheme_isin FROM conversations").fetchone()[0]


def test_a_question_about_another_unresolved_scheme_forgets_the_old_one(env):
    answer_script(env)
    c = env.investor()
    say(c, Q)
    first = last_scheme(env)
    assert first
    env.script(orchestrator=[route(intent="out_of_scope", route="not_covered", mentions=("Alpha Equity",))])
    say(c, "something else about Alpha Equity")
    assert last_scheme(env) == first                          # the same scheme, written shorter
    env.script(orchestrator=[route(intent="out_of_scope", route="not_covered", mentions=("Zzyzx Quantum Fund",))])
    say(c, "something about Zzyzx Quantum Fund")
    assert last_scheme(env) is None
    env.script(orchestrator=[route(intent="out_of_scope", route="not_covered", mentions=())])
    say(c, "and its exit load?")
    assert "Last scheme discussed" not in env.model.calls[-1]["messages"]


def test_a_flagged_answer_still_counts_as_the_scheme_discussed(env):
    bad = good_draft(source_id="scheme:INF999Z99999")
    env.script(orchestrator=[route()], rag=[facts_turn(), bad, bad])
    say(env.investor(), Q)
    assert last_scheme(env)


def test_a_failed_agent_run_counts_towards_the_daily_cap(env):
    say(env.investor(), Q)                                    # no script: the orchestrator call fails
    assert env.db().execute("SELECT status, intent FROM questions").fetchone() == ("flagged", None)
    assert limits.model_calls_today(env.db()) == 1


def test_text_that_is_not_a_string_is_refused(env):
    c = env.investor()
    assert c.post("/chat/messages", json={"text": None}).status_code == 400
