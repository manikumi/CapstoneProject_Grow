import json
import re
from pathlib import Path

import pytest

from app.agents.llm import InvalidOutput, ModelReply
from app.agents.models import Draft, EvidenceItem, RouteDecision, Verdict

ALPHA = "INF000A00001"


def route(intent="scheme_fact", route="rag", mentions=("Alpha Equity Fund",), fields=("expense_ratio",), note=""):
    return RouteDecision(intent=intent, scheme_mentions=list(mentions), fields=list(fields), route=route,
                         routing_note=note)


def facts_turn():
    return [("resolve_scheme", {"name": "Alpha Equity Fund", "plan": "any"}),
            ("get_scheme_facts", {"isin": ALPHA, "fields": ["expense_ratio"]})]


def good_draft(**over):
    data = dict(status="answered", sentences=["The expense ratio of Alpha Equity Fund Direct Growth is 0.85%."],
                source_id=f"scheme:{ALPHA}",
                evidence=[EvidenceItem(claim="expense ratio", quote="expense_ratio: 0.85")], searched=[])
    data.update(over)
    return Draft(**data)


PASS = Verdict(passed=True)


def state(db, qid):
    return json.loads(db.execute("SELECT state_json FROM questions WHERE question_id=?", (qid,)).fetchone()[0])


def test_scheme_fact_ends_as_compliant_draft(make, app_db):
    c, model = make({"orchestrator": [route()], "rag": [facts_turn(), good_draft()], "reviewer": [PASS]})
    out = c.handle("What is the expense ratio of Alpha Equity Fund?")
    assert (out.status, out.kind) == ("drafted", "answer")
    lines = out.text.split("\n")
    assert "0.85%" in lines[0] and lines[1] == f"https://groww.example/{ALPHA}"
    assert lines[2] == "Last updated from sources: 2026-12-10"
    assert out.scheme_isin == ALPHA and "Alpha Equity" in out.scheme_name
    assert model.roles == ["orchestrator", "rag", "rag", "reviewer"]
    claims = app_db.execute("SELECT text, source_id, evidence FROM claims").fetchall()
    assert claims == [("expense ratio", f"scheme:{ALPHA}", "expense_ratio: 0.85")]
    assert app_db.execute("SELECT status FROM questions").fetchone() == ("drafted",)


def test_pii_question_makes_no_model_call_and_stores_only_redacted_text(make, app_db):
    c, model = make({})
    out = c.handle("My PAN is ABCDE1234F, what is the exit load of Alpha Equity Fund?")
    assert (out.status, out.kind) == ("refused", "privacy") and out.flags == ["pii:pan"]
    assert model.calls == []
    dump = json.dumps(app_db.execute("SELECT * FROM questions").fetchall() + app_db.execute("SELECT * FROM drafts").fetchall())
    assert "ABCDE1234F" not in dump and "[PAN]" in dump


def test_advice_pattern_refuses_without_a_model_call(make):
    c, model = make({})
    out = c.handle("Should I invest in Alpha Equity Fund?")
    assert (out.status, out.kind) == ("refused", "refusal") and "sebi.gov.in" in out.url
    assert model.calls == []


def test_orchestrator_intent_advice_refuses_even_if_route_says_rag(make):
    c, model = make({"orchestrator": [route(intent="comparison", route="rag")]})
    out = c.handle("Tell me about Alpha versus Beta")
    assert out.kind == "refusal" and "amfiindia.com" in out.url
    assert model.roles == ["orchestrator"]


def test_out_of_scope_gets_a_fixed_reply(make):
    c, model = make({"orchestrator": [route(intent="out_of_scope", route="not_covered", mentions=())]})
    out = c.handle("What is the weather today?")
    assert (out.status, out.kind) == ("not_covered", "out_of_scope") and model.roles == ["orchestrator"]


def test_ambiguous_scheme_asks_which_and_lists_candidates(make):
    c, _ = make({"orchestrator": [route(mentions=("Gamma",))],
                 "rag": [[("resolve_scheme", {"name": "Gamma", "plan": "any"})],
                         Draft(status="needs_clarification")]})
    out = c.handle("exit load of gamma fund")
    assert (out.status, out.kind) == ("drafted", "clarify")
    assert "Gamma Midcap Fund Direct Growth" in out.text and "Gamma Midcap Opportunities" in out.text


def test_unknown_scheme_is_not_covered_and_names_what_was_searched(make):
    c, _ = make({"orchestrator": [route(mentions=("Zzyzx Quantum Fund",))],
                 "rag": [[("resolve_scheme", {"name": "Zzyzx Quantum Fund", "plan": "any"})],
                         Draft(status="not_covered")]})
    out = c.handle("exit load of Zzyzx Quantum Fund")
    assert (out.status, out.kind) == ("not_covered", "not_covered") and "scheme list" in out.text


def test_process_question_cites_a_help_article(make):
    src = "help:mutual-funds/order/cancel-sip"
    draft = Draft(status="answered", sentences=["Open the SIP tab and tap cancel."], source_id=src,
                  evidence=[EvidenceItem(claim="cancel", quote="Open the SIP tab and tap cancel")])
    c, _ = make({"orchestrator": [route(intent="process_help", mentions=(), fields=())],
                 "rag": [[("search_help", {"query": "cancel SIP"})], draft], "reviewer": [PASS]})
    out = c.handle("How can I cancel my SIP?")
    assert out.kind == "answer" and out.url.endswith("cancel-sip")


def test_unknown_source_id_is_rejected_then_revised_once(make):
    bad = good_draft(source_id="scheme:INF999Z99999")
    c, model = make({"orchestrator": [route()],
                     "rag": [facts_turn(), bad, good_draft()], "reviewer": [PASS]})
    out = c.handle("What is the expense ratio of Alpha Equity Fund?")
    assert out.kind == "answer"
    assert model.roles == ["orchestrator", "rag", "rag", "rag", "reviewer"]   # code check failed: no reviewer call
    assert "source_id was not returned" in model.calls[3]["messages"]


def test_second_failure_becomes_flagged_with_no_text(make, app_db):
    bad = good_draft(source_id="scheme:INF999Z99999")
    c, model = make({"orchestrator": [route()], "rag": [facts_turn(), bad, bad]})
    out = c.handle("What is the expense ratio of Alpha Equity Fund?")
    assert (out.status, out.kind, out.text) == ("flagged", "flagged", "")
    assert app_db.execute("SELECT status FROM questions").fetchone() == ("flagged",)
    assert app_db.execute("SELECT text FROM drafts").fetchone() == ("",)
    assert state(app_db, out.question_id)["revisions"] == 1


def test_model_review_failure_is_sent_back_once(make):
    fail = Verdict(passed=False, flags=["unsupported_claim"], reason="not in evidence")
    c, model = make({"orchestrator": [route()], "rag": [facts_turn(), good_draft(), good_draft()],
                     "reviewer": [fail, PASS]})
    assert c.handle("What is the expense ratio of Alpha Equity Fund?").kind == "answer"
    assert "unsupported_claim" in model.calls[-2]["messages"]


def test_number_missing_from_evidence_fails_code_check(make):
    wrong = good_draft(sentences=["The expense ratio is 0.95%."])
    c, _ = make({"orchestrator": [route()], "rag": [facts_turn(), wrong, wrong]})
    assert c.handle("expense ratio of Alpha Equity Fund?").status == "flagged"


def test_invented_quote_fails_code_check(make):
    wrong = good_draft(evidence=[EvidenceItem(claim="x", quote="expense_ratio: 0.85 and it beats the index")])
    c, _ = make({"orchestrator": [route()], "rag": [facts_turn(), wrong, wrong]})
    assert c.handle("expense ratio of Alpha Equity Fund?").status == "flagged"


def test_model_error_is_flagged_never_dropped(make, app_db):
    c, _ = make({"orchestrator": [ModelReply("refusal")]})
    out = c.handle("What is the expense ratio of Alpha Equity Fund?")
    assert out.status == "flagged" and out.flags == ["error:ModelRefused"]
    assert app_db.execute("SELECT COUNT(*) FROM questions").fetchone() == (1,)


def test_invalid_model_output_is_retried_then_flagged(make):
    junk = ModelReply("end_turn", "not json")
    c, model = make({"orchestrator": [junk, junk]})
    out = c.handle("What is the expense ratio of Alpha Equity Fund?")
    assert out.flags == ["error:InvalidOutput"] and model.roles == ["orchestrator"] * 2


def test_tool_budget_is_five_calls(make, index):
    from app.agents import rag
    from app.agents.tools import Tools
    many = [("search_help", {"query": f"q{i}"}) for i in range(8)]
    from tests.fakes.model import FakeModel
    model = FakeModel({"rag": [many, good_draft()]})
    tools = Tools(index)
    rag.draft_answer(model, tools, "q", route())
    assert len(tools.log) == 5


def test_timeout_flags_the_question(make, monkeypatch):
    from app.agents import rag
    monkeypatch.setattr(rag, "TIMEOUT_SECONDS", -1.0)
    c, _ = make({"orchestrator": [route()]})
    assert c.handle("expense ratio of Alpha Equity Fund?").flags == ["error:AgentTimeout"]


def test_follow_up_passes_last_scheme_to_the_orchestrator(make):
    c, model = make({"orchestrator": [route(intent="out_of_scope", route="not_covered")]})
    c.handle("and its exit load?", last_scheme="Alpha Equity Fund Direct Growth")
    assert "Last scheme discussed: Alpha Equity Fund Direct Growth" in model.calls[0]["messages"]


def test_prompt_injection_in_retrieved_text_cannot_write(index):
    from app.agents.tools import TOOL_DEFS
    assert {t["name"] for t in TOOL_DEFS} == {"resolve_scheme", "get_scheme_facts", "search_help",
                                              "search_documents"}


def test_agents_cannot_import_actions():
    for path in Path("app/agents").glob("*.py"):
        assert not re.search(r"(?m)^\s*(from|import)\s+app\.actions", path.read_text(encoding="utf-8")), path


def test_states_saved_after_each_step(make, app_db):
    c, _ = make({"orchestrator": [route()], "rag": [facts_turn(), good_draft()], "reviewer": [PASS]})
    out = c.handle("What is the expense ratio of Alpha Equity Fund?")
    s = state(app_db, out.question_id)
    assert s["steps"] == ["orchestrator", "rag:0", "review:0"]
    assert s["route"]["intent"] == "scheme_fact" and s["verdicts"][0]["passed"]
    assert "Alpha Equity" not in json.dumps(s["tool_log"])
