import json

import pytest

from app.agents.retrieval import IndexMismatch, KnowledgeIndex
from app.indexing import build, checks
from app.indexing.embed import FakeEmbedder
from tests.indexing.helpers import doc, help_record, make_inputs, scheme

HELPS = [
    help_record("cancel-sip", "How can I cancel my SIP?", "Open the SIP tab and tap cancel to stop the monthly SIP instalment."),
    help_record("exit-load", "What is exit load?", "Exit load is a fee charged when units are redeemed within a set period of purchase."),
    help_record("kyc-fee", "Do you charge for KYC?", "There is no fee for completing the KYC verification process on the platform."),
]
KIM_A = doc("S23", "KIM - Alpha Equity Fund (May 2025)",
            "[[page 1]]\n1. Load Structure\nAlpha minimum application amount is five thousand rupees. " * 12, fmt="pdf")
KIM_B = doc("S24", "KIM - Beta Debt Fund (May 2025)",
            "[[page 1]]\n1. Load Structure\nBeta minimum application amount is ten thousand rupees. " * 12, fmt="pdf")


@pytest.fixture
def index(tmp_path):
    schemes = [scheme(), scheme("INF000B00002", "Beta Debt Fund Direct Growth", fund_name="Beta Debt Fund")]
    processed, sources = make_inputs(tmp_path, schemes=schemes, helps=HELPS, docs=[KIM_A, KIM_B])
    embedder = FakeEmbedder()
    path = tmp_path / "knowledge.db"
    build.build(processed, sources, path, embedder)
    idx = KnowledgeIndex(path, embedder, threshold=0.3)
    yield idx
    idx.close()


def test_finds_the_right_help_article(index):
    result = index.search("how do I cancel my monthly SIP")
    assert result.covered and result.hits[0].source_id == "help:mutual-funds/order/cancel-sip"
    assert result.hits[0].url.endswith("cancel-sip") and result.hits[0].fetched_on == "2026-12-10"


def test_scheme_filter_keeps_one_funds_document_from_answering_for_another(index):
    a = index.search("minimum application amount", scheme_isin="INF000A00001")
    b = index.search("minimum application amount", scheme_isin="INF000B00002")
    assert {h.source_id for h in a.hits if h.scheme_isin} == {"S23"}
    assert {h.source_id for h in b.hits if h.scheme_isin} == {"S24"}


def test_scheme_documents_are_not_searched_without_a_scheme(index):
    result = index.search("minimum application amount")
    assert all(h.scheme_isin == "" for h in result.hits)


def test_off_topic_question_is_not_covered_and_names_what_was_searched(index):
    result = index.search("qwerty zzz unrelated xylophone")
    assert not result.covered and "help articles" in result.searched


def test_keyword_search_can_be_switched_on(index):
    result = index.search("KYC", keyword_weight=1.0)
    assert result.hits[0].source_id.endswith("kyc-fee")


def test_index_from_a_different_model_is_refused(index, tmp_path):
    other = FakeEmbedder()
    other.model_name = "another-model"
    with pytest.raises(IndexMismatch):
        KnowledgeIndex(tmp_path / "knowledge.db", other)


def test_retrieval_scores_over_a_fixed_set(index, tmp_path):
    path = tmp_path / "set.jsonl"
    path.write_text("\n".join(json.dumps(q) for q in [
        {"question": "how can I cancel my SIP", "expected_sources": ["help:mutual-funds/order/cancel-sip"]},
        {"question": "what is exit load", "expected_sources": ["help:mutual-funds/order/exit-load"]},
        {"question": "qwerty zzz xylophone", "expected_sources": []}]), encoding="utf-8")
    top5, rejected, failures = checks.retrieval_scores(tmp_path / "knowledge.db", index.embedder, path, threshold=0.3)
    assert top5 == 1.0 and rejected == 1.0 and failures == []
