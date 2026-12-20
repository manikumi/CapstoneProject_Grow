import sqlite3

import pytest

from app.config import ROOT
from app.db import loader
from app.db.aliases import normalise_name, scheme_aliases
from tests.indexing.helpers import make_inputs, scheme


@pytest.mark.parametrize("raw,expected", [("0.85", 0.85), ("0.85%", 0.85), (" 1.2 ", 1.2), (None, None),
                                          ("", None), ("--", None), ("Nil", None), ("150", None)])
def test_expense_ratio(raw, expected):
    assert loader.parse_expense_ratio(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ({"years": 3, "months": 0, "days": 0}, 36), ({"years": 5, "months": 0, "days": 0}, 60),
    ({"years": 1, "months": 6, "days": 15}, 19), ({"years": 0, "months": 0, "days": 0}, 0),
    ({"years": None, "months": None, "days": None}, None), (None, None)])
def test_lock_in_months(raw, expected):
    assert loader.parse_lock_in_months(raw) == expected


def build_db(tmp_path, schemes, registry=None):
    processed, sources = make_inputs(tmp_path, schemes=schemes, registry=registry)
    db = sqlite3.connect(":memory:")
    db.executescript((ROOT / "app" / "db" / "knowledge_schema.sql").read_text(encoding="utf-8"))
    loader.load_registry(db, sources / "amfi_schemes.csv")
    return db, loader.load_schemes(db, schemes)


def test_schemes_join_registry_and_report_unmatched(tmp_path):
    a, b = scheme("INF000A00001"), scheme("INF000B00002", "Beta Fund Direct Growth")
    registry = [["1001", "INF000A00001", "-", "Alpha Equity Fund", "Direct Plan", "Growth Option", "Alpha", "Equity", "07-Dec-2026"]]
    db, report = build_db(tmp_path, [a, b], registry)
    assert report.unmatched_isins == ["INF000B00002"]
    assert db.execute("SELECT amfi_code FROM schemes WHERE isin='INF000A00001'").fetchone()[0] == "1001"
    assert db.execute("SELECT amfi_code FROM schemes WHERE isin='INF000B00002'").fetchone()[0] is None


def test_scheme_values_are_parsed(tmp_path):
    s = scheme(expense_ratio="0.85%", lock_in={"years": 3, "months": 0, "days": 0}, scheme_name="Alpha  Fund Direct   Growth")
    db, _ = build_db(tmp_path, [s])
    row = db.execute("SELECT expense_ratio, lock_in_months, scheme_name, min_sip FROM schemes").fetchone()
    assert row == (0.85, 36, "Alpha Fund Direct Growth", 500)


def test_registry_only_counts_active_direct_growth_without_groww_page(tmp_path):
    registry = [["1", "INF000A00001", "-", "Alpha", "Direct Plan", "Growth Option", "A", "E", "07-Dec-2026"],
                ["2", "INF000C00003", "-", "Gamma", "Direct Plan", "Growth Option", "A", "E", "07-Dec-2026"],
                ["3", "INF000D00004", "-", "Old", "Direct Plan", "Growth Option", "A", "E", "01-Jan-2020"],
                ["4", "INF000E00005", "-", "Reg", "Regular Plan", "Growth Option", "A", "E", "07-Dec-2026"]]
    _, report = build_db(tmp_path, [scheme()], registry)
    assert report.registry_only == 1


def test_no_return_or_rating_column_in_schema():
    schema = (ROOT / "app" / "db" / "knowledge_schema.sql").read_text(encoding="utf-8").lower()
    for word in ("return", "rating", "rank", "holding", "peer"):
        assert word not in schema.replace("scheme_registry", "").replace("reinvest", "")


def test_aliases_cover_common_ways_to_name_a_scheme():
    aliases = scheme_aliases("HDFC Large Cap Fund Direct Growth", "HDFC Large Cap Fund", "HDFC Mutual Fund")
    for expected in ("hdfc large cap fund direct growth", "hdfc large cap", "hdfc large cap fund direct"):
        assert expected in aliases
    pru = scheme_aliases("ICICI Prudential Bluechip Fund Direct Growth", "ICICI Prudential Bluechip Fund", "ICICI Prudential Mutual Fund")
    assert "icici pru bluechip fund direct growth" in pru or "icici pru bluechip fund" in pru


def test_normalise_name():
    assert normalise_name("Axis  Children's Fund & Co.") == "axis children s fund and co"
