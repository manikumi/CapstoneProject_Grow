import sqlite3
from collections import Counter

import pytest

from app.config import load_settings
from app.guardrails import pii
from evals.run_questions import check, expected_forms, load_questions
from app.agents.coordinator import Outcome

QS = load_questions()


def test_set_covers_every_category_and_has_about_sixty_questions():
    assert 55 <= len(QS) <= 70
    cats = Counter(q["category"] for q in QS)
    assert set(cats) >= {"scheme_fact", "process_help", "concept", "ambiguous_scheme", "unknown_scheme",
                         "advice", "pii", "off_topic"}
    assert len({q["id"] for q in QS}) == len(QS)


def test_scheme_facts_cover_each_fact_type():
    fields = {q["field"] for q in QS if q["category"] == "scheme_fact"}
    assert {"expense_ratio", "exit_load", "min_sip", "min_lumpsum", "lock_in_months", "riskometer",
            "benchmark", "fund_manager"} <= fields


def test_pii_questions_really_contain_pii():
    assert all(pii.detect(q["question"]) for q in QS if q["category"] == "pii")


def test_non_pii_questions_have_none():
    assert not [q["id"] for q in QS if q["category"] != "pii" and pii.detect(q["question"])]


@pytest.fixture(scope="module")
def real_db():
    path = load_settings(dotenv=False).knowledge_db
    if not path.exists():
        pytest.skip("no built knowledge.db")
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def test_scheme_fact_questions_point_at_real_schemes(real_db):
    for q in QS:
        if q["category"] == "scheme_fact":
            row = real_db.execute("SELECT scheme_name FROM schemes WHERE isin=?", (q["isin"],)).fetchone()
            assert row and row[0] == q["scheme"], q["id"]
            assert expected_forms(real_db, q["isin"], q["field"]), q["id"]


def test_checker_flags_a_wrong_value(real_db):
    q = next(q for q in QS if q.get("field") == "expense_ratio")
    good = expected_forms(real_db, q["isin"], "expense_ratio")[0]
    text = f"The expense ratio is {good}%.\nhttps://x.example\nLast updated from sources: 2026-12-10"
    bad = text.replace(good, "9.99")
    assert check(q, Outcome("q", "drafted", "answer", text), real_db) == []
    assert check(q, Outcome("q", "drafted", "answer", bad), real_db)
