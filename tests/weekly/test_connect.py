"""Phase 6: fingerprints, repeated questions in the pulse, and explainer approval, reuse and retiring."""
import json
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.agents.coordinator import Coordinator
from app.agents.fingerprint import concept_key, fingerprint
from app.agents.models import Draft, RouteDecision, Verdict
from app.config import Settings
from app.db.app_db import open_app_db
from app.deps import Deps
from app.guardrails import checks
from app.main import create_app
from app.weekly import explainer as E
from app.weekly import pulse as P
from app.weekly.run import WeeklyRun
from evals import demo_loop
from tests.fakes.mcp import FakeMcp
from tests.fakes.model import FakeModel
from tests.weekly.conftest import TODAY, full_script

QUESTION = "What is an exit load and when is it charged?"
CONCEPT = RouteDecision(intent="concept", route="rag")
PASS = Verdict(passed=True)
NO_ANSWER = Draft(status="not_covered")


# ---- fingerprints (6.1) ---------------------------------------------------------------------------------
def test_the_same_question_in_small_variations_has_one_concept_fingerprint():
    assert concept_key("What is an exit load?") == concept_key("exit loads meaning") == concept_key(
        "Please explain exit load in mutual funds") == "exit load"
    assert concept_key("What is NAV?") != concept_key("What is an exit load?")


def test_fingerprint_kinds(index):
    assert fingerprint(index, "scheme_fact", "q", isin="INF1", fields=["exit_load", "expense_ratio"]) == \
        "scheme_fact:INF1:exit_load+expense_ratio"
    assert fingerprint(index, "scheme_fact", "q", isin=None, fields=["exit_load"]) is None
    assert fingerprint(index, "concept", "What is an exit load?") == "concept:exit load"
    for intent in ("advice", "comparison", "performance", "out_of_scope"):
        assert fingerprint(index, intent, "q") is None


def test_process_questions_are_fingerprinted_by_help_article(tmp_path):
    from app.agents.retrieval import KnowledgeIndex
    from app.indexing import build
    from app.indexing.embed import FakeEmbedder
    from tests.indexing.helpers import help_record, make_inputs

    processed, sources = make_inputs(tmp_path, helps=[help_record(
        "cancel-sip", "How can I cancel my SIP?", "Open the SIP tab and tap cancel to stop the monthly SIP.")])
    embedder = FakeEmbedder()
    build.build(processed, sources, tmp_path / "k.db", embedder)
    idx = KnowledgeIndex(tmp_path / "k.db", embedder, threshold=0.2)
    one = fingerprint(idx, "process_help", "How can I cancel my SIP?")
    assert one.startswith("process:") and one == fingerprint(idx, "process_help", "cancel my SIP how")
    idx.close()


def test_coordinator_fingerprints_answered_questions_but_not_refused_or_personal_ones(index, db):
    model = FakeModel({"orchestrator": [CONCEPT], "rag": [NO_ANSWER]})
    c = Coordinator(index, db, model)
    c.handle("What is an exit load?")
    c.handle("Should I invest in Alpha Equity Fund?")
    c.handle("My PAN is ABCDE1234F, what is an exit load?")
    assert [r[0] for r in db.execute("SELECT fingerprint FROM questions ORDER BY rowid")] == \
        ["concept:exit load", None, None]


# ---- repeated questions (6.2) ---------------------------------------------------------------------------
def asked(db, n, key="concept:exit load", day=TODAY, status="drafted", prefix="q"):
    for i in range(n):
        db.execute("INSERT INTO questions (question_id, redacted_text, received_at, status, fingerprint) VALUES"
                   " (?,?,?,?,?)", (f"{prefix}{i}", "What is an exit load?", f"{day.isoformat()}T10:00:0{i % 10}",
                                    status, key))
    db.commit()


def test_four_repeats_do_not_appear_and_five_do(db):
    asked(db, 4)
    assert P.repeated_questions(db, TODAY) == []
    asked(db, 1, prefix="more")
    (item,) = P.repeated_questions(db, TODAY)
    assert item["count"] == 5 and len(item["question_ids"]) == 5 and item["answer"] is None


def test_old_refused_and_unfingerprinted_questions_are_not_counted(db):
    asked(db, 5, day=TODAY - timedelta(days=7), prefix="old")
    asked(db, 5, status="refused", prefix="ref")
    asked(db, 5, key=None, prefix="none")
    assert P.repeated_questions(db, TODAY) == []


def test_the_approved_answer_is_shown_without_its_link_and_date(db):
    asked(db, 5)
    db.execute("UPDATE questions SET status='approved' WHERE question_id='q0'")
    db.execute("INSERT INTO drafts VALUES ('d','q0',1,'answer',?,'S01','x','[]','','t')",
               ("An exit load is a fee.\nhttps://a.example\nLast updated from sources: 2026-12-10",))
    assert P.repeated_questions(db, TODAY)[0]["answer"] == "An exit load is a fee."


def test_the_repeated_section_counts_toward_the_word_cap_and_shrinks_to_fit():
    items = [{"question": "word " * 40, "count": 9, "answer": "answer " * 60} for _ in range(12)]

    def pulse(lines):
        return "intro " * 60 + "\n".join(lines)

    lines = P._fit_repeated(items, pulse)
    assert lines and checks.words(pulse(lines)) <= checks.PULSE_WORDS


# ---- explainers (6.3 to 6.5) ----------------------------------------------------------------------------
class Loop:
    """A weekly run on the tiny index, then the web app over the same app.db."""

    def __init__(self, index, tmp_path, csv_path):
        index.explainer_threshold = 0.3
        self.index = index
        self.settings = Settings(staff_password="pw", session_secret="s" * 32, google_doc_id="DOC1",
                                 email_recipients=["team@example.com"], data_dir=tmp_path,
                                 app_db=tmp_path / "app.db")
        self.model = FakeModel(full_script())
        self.db = open_app_db(self.settings.app_db)
        self.run = WeeklyRun(self.db, index, self.model, self.settings, today=TODAY).start(csv_path)
        assert self.run.status == "completed"
        self.eid = self.run.explainer_id
        self.mcp = FakeMcp()
        self.web = TestClient(create_app(Deps(self.settings, index, self.model, self.mcp)), follow_redirects=False)
        self.web.post("/login", data={"password": "pw"})
        self.csrf = re.search(r'name="csrf" value="([^"]+)"', self.web.get("/queue").text).group(1)

    def post(self, path, **data):
        return self.web.post(path, data={"csrf": self.csrf, **data})

    def action(self):
        return self.db.execute("SELECT action_id, payload, payload_hash FROM actions WHERE type ="
                               " 'doc_append_explainer'").fetchone()

    def approve_action(self):
        action_id, _, shown = self.action()
        return self.post(f"/actions/{action_id}/approve", payload_hash=shown)

    def status(self):
        return self.db.execute("SELECT status FROM explainers WHERE explainer_id=?", (self.eid,)).fetchone()[0]

    def ask(self, question=QUESTION, **script):
        for role, items in {"orchestrator": [CONCEPT], **script}.items():
            self.model.script.setdefault(role, []).extend(items)
        return Coordinator(self.index, self.db, self.model).handle(question)


@pytest.fixture
def loop(index, tmp_path, csv_path):
    made = Loop(index, tmp_path, csv_path)
    yield made
    made.db.close()


def test_a_pending_explainer_is_never_used(loop):
    out = loop.ask(rag=[NO_ANSWER])
    assert loop.status() == "pending" and out.kind == "not_covered" and loop.eid not in out.routing_note


def test_approving_the_doc_action_activates_the_explainer_and_replies_use_it(loop):
    assert loop.approve_action().status_code == 303
    assert loop.status() == "active" and len(loop.mcp.calls) == 1
    before = len(loop.model.calls)
    out = loop.ask(reviewer=[PASS])
    assert out.kind == "answer" and f"used explainer {loop.eid}" in out.routing_note
    assert out.text.split("\n")[0].startswith("An exit load is a fee")
    assert out.url and "Last updated from sources: 2026-12-10" in out.text
    assert [c["role"] for c in loop.model.calls[before:]] == ["orchestrator", "reviewer"]    # no fresh search
    assert QUESTION in loop.web.get("/explainers").text                  # "drafts that used them"


def test_an_unrelated_question_does_not_use_the_explainer(loop):
    loop.approve_action()
    loop.index.explainer_threshold = 0.6
    out = loop.ask("How do I change my nominee details?", rag=[NO_ANSWER])
    assert loop.eid not in out.routing_note and out.kind == "not_covered"


def test_a_scheme_question_never_uses_an_explainer(loop):
    loop.approve_action()
    scheme_concept = RouteDecision(intent="concept", route="rag", scheme_mentions=["Alpha Equity Fund"])
    out = loop.ask(orchestrator=[scheme_concept], rag=[NO_ANSWER])
    assert loop.eid not in out.routing_note


def test_a_reused_bullet_that_fails_review_falls_back_to_a_search(loop):
    loop.approve_action()
    out = loop.ask(reviewer=[Verdict(passed=False, flags=["other"], reason="off the point")], rag=[NO_ANSWER])
    assert out.kind == "not_covered" and loop.eid not in out.routing_note


def test_a_retired_explainer_is_never_used(loop):
    loop.approve_action()
    assert loop.post(f"/explainers/{loop.eid}/retire").status_code == 303
    assert loop.ask(rag=[NO_ANSWER]).kind == "not_covered"


def test_an_explainer_is_retired_when_a_source_changes(loop):
    loop.approve_action()
    loop.db.execute("UPDATE explainers SET source_hashes=?", (json.dumps({"S01": "changed"}),))
    loop.db.commit()
    assert loop.ask(rag=[NO_ANSWER]).kind == "not_covered"            # skipped at once
    assert E.retire_stale(loop.db, loop.index) == 1 and loop.status() == "retired"


def test_a_newer_explainer_on_the_same_topic_replaces_the_old_one(loop, csv_path):
    loop.approve_action()
    for role, items in full_script().items():
        loop.model.script.setdefault(role, []).extend(items)
    second = WeeklyRun(loop.db, loop.index, loop.model, loop.settings, today=TODAY).start(csv_path)
    assert loop.status() == "active"                                   # pending replaces nothing
    assert loop.post(f"/explainers/{second.explainer_id}/approve").status_code == 303
    assert loop.status() == "retired"


def test_the_edited_text_is_what_gets_reused(loop):
    action_id, payload, _ = loop.action()
    edited = payload.replace("An exit load is a fee charged", "An exit load is a charge applied")
    assert loop.post(f"/actions/{action_id}/edit", payload=edited).status_code == 303
    loop.approve_action()
    assert "charge applied" in loop.ask(reviewer=[PASS]).text


def test_editing_after_approval_needs_approval_again(loop):
    loop.mcp.fail = RuntimeError("server down")
    loop.approve_action()                                             # approved, but the Doc append failed
    action_id, payload, _ = loop.action()
    assert loop.status() == "active"
    loop.post(f"/actions/{action_id}/edit", payload=payload.replace("within a stated period", "in a stated period"))
    assert loop.status() == "pending"


def test_an_explainer_that_cannot_be_read_back_is_not_approved(loop):
    action_id, payload, _ = loop.action()
    loop.post(f"/actions/{action_id}/edit", payload=payload.replace("[1]", "(one)"))
    response = loop.approve_action()
    assert response.status_code == 409 and "Not approved" in response.text
    assert loop.status() == "pending" and loop.mcp.calls == []
    assert loop.db.execute("SELECT status FROM actions WHERE action_id=?", (action_id,)).fetchone() == ("pending",)


def test_rejecting_the_doc_action_retires_the_explainer(loop):
    action_id = loop.action()[0]
    assert loop.post(f"/actions/{action_id}/reject").status_code == 303
    assert loop.status() == "retired"
    assert loop.post(f"/explainers/{loop.eid}/approve").status_code == 409


# ---- both demonstrations (6.6) --------------------------------------------------------------------------
def test_both_demonstrations_run(capsys):
    assert demo_loop.main([]) == 0
    printed = capsys.readouterr().out
    assert "used explainer" in printed and "Repeated questions" in printed and "asked 5 times" in printed
