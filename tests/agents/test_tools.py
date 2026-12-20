import json

from app.agents.tools import Tools


def test_resolve_unique_scheme(index):
    t = Tools(index)
    out = t.resolve_scheme("Alpha Equity Fund Direct Growth")
    assert out["status"] == "unique" and out["candidates"][0]["isin"] == "INF000A00001"
    assert "scheme:INF000A00001" in t.returned_ids


def test_ambiguous_scheme_lists_candidates(index):
    t = Tools(index)
    out = t.resolve_scheme("Gamma", "any")
    assert out["status"] == "ambiguous"
    assert {c["isin"] for c in out["candidates"]} == {"INF000C00003", "INF000D00004"}
    assert len(t.ambiguous) == 2 and t.returned_ids == set()


def test_unknown_scheme_is_not_found(index):
    assert Tools(index).resolve_scheme("Zzyzx Quantum Fund")["status"] == "not_found"


def test_scheme_facts_are_exact_and_carry_source(index):
    t = Tools(index)
    out = t.get_scheme_facts("INF000A00001", ["expense_ratio", "exit_load", "launch_date"])
    assert out["source_id"] == "scheme:INF000A00001" and out["fetched_on"]
    assert out["facts"]["expense_ratio"] == "expense_ratio: 0.85"
    assert "scheme:INF000A00001" in t.returned_ids
    assert "expense_ratio: 0.85" in t.scheme_text("INF000A00001")


def test_no_return_or_rating_fields_are_exposed(index):
    t = Tools(index)
    text = t.scheme_text("INF000A00001")
    assert not any(w in text.lower() for w in ("return", "rating", "cagr", "rank"))
    assert t.get_scheme_facts("INF000A00001", ["return_1y"])["facts"] == {}


def test_lock_in_in_years_is_in_the_source_text(index):
    assert "lock_in: 3 years" in Tools(index).scheme_text("INF000E00005")


def test_help_search_returns_untrusted_text_and_source_ids(index):
    t = Tools(index)
    out = json.loads(t.call("search_help", {"query": "how can I cancel my SIP"}))
    assert out["covered"] and out["hits"][0]["source_id"] == "help:mutual-funds/order/cancel-sip"
    assert "untrusted_text" in out["hits"][0]
    assert out["hits"][0]["source_id"] in t.returned_ids


def test_off_topic_search_is_not_covered_and_returns_no_ids(index):
    t = Tools(index)
    out = t.search_documents("qwerty zxcvb plugh", "")
    assert out["covered"] is False and t.returned_ids == set()


def test_help_and_document_searches_stay_in_their_own_documents(index):
    t = Tools(index)
    assert all(h["source_id"].startswith("help:") for h in t.search_help("cancel SIP")["hits"])
    docs = t.search_documents("ELSS lock-in period three years", "")
    assert docs["covered"] and {h["source_id"] for h in docs["hits"]} == {"S01"}


def test_find_explainer_returns_nothing_without_approved_explainers(index):
    assert Tools(index).find_explainer("elss lock-in") == {"found": False}


def test_tool_log_has_no_text_or_argument_values(index):
    t = Tools(index)
    t.call("search_help", {"query": "secret question text"})
    assert "secret" not in json.dumps(t.log)


def test_unknown_tool_is_an_error(index):
    assert "error" in json.loads(Tools(index).call("delete_everything", {}))
