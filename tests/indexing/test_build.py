import json
import sqlite3

import pytest

from app.indexing import build, checks
from app.indexing.chunkers import MAX_TOKENS
from app.indexing.embed import FakeEmbedder
from tests.indexing.helpers import doc, help_record, make_inputs, scheme, write_jsonl


def run(tmp_path, embedder=None, previous=None, out="knowledge.db", **inputs):
    processed, sources = make_inputs(tmp_path, **inputs) if inputs or not (tmp_path / "processed").exists() else (
        tmp_path / "processed", tmp_path / "sources")
    embedder = embedder or FakeEmbedder()
    report = build.build(processed, sources, tmp_path / out, embedder, previous)
    return report, tmp_path / out, embedder


def rows(path, sql):
    db = sqlite3.connect(path)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


def test_build_produces_tables_chunks_and_passes_checks(tmp_path):
    report, path, embedder = run(tmp_path)
    assert report.chunks >= 2 and report.sources == 3          # scheme page, help article, guide
    assert rows(path, "SELECT COUNT(*) FROM schemes")[0][0] == 1
    assert rows(path, "SELECT COUNT(*) FROM chunks_fts")[0][0] == report.chunks
    assert rows(path, "SELECT value FROM meta WHERE key='model_name'")[0][0] == "fake"
    assert checks.problems(path) == []


def test_no_scheme_numbers_are_embedded(tmp_path):
    _, path, _ = run(tmp_path)
    assert rows(path, "SELECT COUNT(*) FROM chunks WHERE source_id LIKE 'scheme:%'")[0][0] == 0


def test_every_chunk_within_450_tokens(tmp_path):
    big = doc("S02", "FAQ", "# Guide\n" + "\n".join(f"Line {i} " + "word " * 30 for i in range(80)))
    _, path, _ = run(tmp_path, docs=[big])
    assert rows(path, "SELECT MAX(token_count) FROM chunks")[0][0] <= MAX_TOKENS


def test_unchanged_input_embeds_nothing_on_second_build(tmp_path):
    first, path, embedder = run(tmp_path)
    assert first.embedded == first.chunks
    before = embedder.calls
    second, _, _ = run(tmp_path, embedder, previous=path, out="knowledge2.db")
    assert second.embedded == 0 and second.reused == first.chunks and embedder.calls == before


def test_only_changed_chunks_are_embedded(tmp_path):
    first, path, embedder = run(tmp_path)
    processed = tmp_path / "processed"
    write_jsonl(processed / "help_articles.jsonl", [help_record(
        "how-to-cancel-sip", "How can I cancel my SIP?", "A new answer that says something different entirely.")])
    second, _, _ = run(tmp_path, embedder, previous=path, out="knowledge2.db")
    assert second.embedded == 1 and second.reused == first.chunks - 1


def test_changed_model_rebuilds_everything(tmp_path):
    first, path, _ = run(tmp_path)
    other = FakeEmbedder()
    other.model_version = "2"
    second, _, _ = run(tmp_path, other, previous=path, out="knowledge2.db")
    assert second.embedded == second.chunks


def test_failed_page_keeps_old_chunks_and_old_date(tmp_path):
    first, path, embedder = run(tmp_path)
    processed = tmp_path / "processed"
    write_jsonl(processed / "help_articles.jsonl", [])       # today's scrape lost the help page
    second, new, _ = run(tmp_path, embedder, previous=path, out="knowledge2.db")
    assert second.carried_sources == 1
    assert rows(new, "SELECT fetched_on FROM sources WHERE type='help'") == [("2026-12-10",)]
    assert rows(new, "SELECT COUNT(*) FROM chunks WHERE source_id LIKE 'help:%'")[0][0] >= 1
    assert rows(new, "SELECT COUNT(*) FROM chunks_fts")[0][0] == second.chunks


def test_page_removed_from_source_list_is_not_carried(tmp_path):
    first, path, embedder = run(tmp_path)
    processed, sources = tmp_path / "processed", tmp_path / "sources"
    write_jsonl(processed / "help_articles.jsonl", [])
    (sources / "groww_help_urls.csv").write_text("url\n", encoding="utf-8")
    second, _, _ = run(tmp_path, embedder, previous=path, out="knowledge2.db")
    assert second.carried_sources == 0


def test_thin_documents_are_skipped(tmp_path):
    report, path, _ = run(tmp_path, docs=[doc("S13", "CAMS", "Short page.")])
    assert report.skipped_documents == ["S13"]
    assert rows(path, "SELECT COUNT(*) FROM sources WHERE source_id='S13'")[0][0] == 0


def test_kim_is_linked_to_its_scheme(tmp_path):
    kim = doc("S23", "KIM - Alpha Equity Fund (May 2025)",
              "[[page 1]]\n1. Name of Scheme\n" + "Alpha Equity Fund details. " * 30, fmt="pdf")
    _, path, _ = run(tmp_path, docs=[kim])
    assert rows(path, "SELECT DISTINCT scheme_isin FROM chunks WHERE source_id='S23'") == [("INF000A00001",)]


def test_performance_text_never_reaches_a_chunk(tmp_path):
    page = doc("S01", "Guide", "# Guide\nELSS lock-in is three years. " * 5 + "\nThe fund returned 14.2% in the last year.\n" + "More facts. " * 40)
    _, path, _ = run(tmp_path, docs=[page])
    assert rows(path, "SELECT COUNT(*) FROM chunks WHERE text LIKE '%14.2%'")[0][0] == 0


def test_checks_catch_a_broken_index(tmp_path):
    helps = [help_record(f"h{i}", f"Question number {i}?", f"Answer number {i} with some words.") for i in range(3)]
    _, path, _ = run(tmp_path, helps=helps)
    db = sqlite3.connect(path)
    db.execute("UPDATE chunks SET token_count = 900 WHERE rowid = 1")
    db.execute("UPDATE chunks SET text = 'Call 9876543210 now' WHERE rowid = 2")
    db.execute("UPDATE chunks SET embedding = x'00' WHERE rowid = 3")
    db.commit(); db.close()
    found = " ".join(checks.problems(path))
    assert "over 450" in found and "PII" in found and "384-number" in found


def test_checks_catch_big_count_change(tmp_path):
    _, old, _ = run(tmp_path)
    _, new, _ = run(tmp_path, docs=[doc("S01", "Guide", "# G\n" + "Fact sentence number one. " * 25)], out="knowledge2.db")
    # same chunk count within tolerance for tiny inputs is not guaranteed; force a change
    db = sqlite3.connect(new)
    db.execute("DELETE FROM chunks WHERE source_id LIKE 'help:%'")
    db.execute("DELETE FROM sources WHERE type='help'")
    db.commit(); db.close()
    assert any("more than 20% change" in p for p in checks.problems(new, old))


def test_broken_scrape_publishes_nothing(tmp_path):
    processed, sources = make_inputs(tmp_path)
    out = tmp_path / "published" / "knowledge.db"
    embedder = FakeEmbedder()
    assert build.main(["--processed", str(processed), "--sources", str(sources), "--out", str(out),
                       "--retrieval-set", str(tmp_path / "none.jsonl")], embedder) == 0
    good = out.read_bytes()
    # A broken scrape: help articles and documents vanish, schemes lose their ISINs.
    write_jsonl(processed / "help_articles.jsonl", [])
    write_jsonl(processed / "documents.jsonl", [])
    (sources / "groww_help_urls.csv").write_text("url\n", encoding="utf-8")
    (sources / "official_sources.csv").write_text("id,url\n", encoding="utf-8")
    status = build.main(["--processed", str(processed), "--sources", str(sources), "--out", str(out),
                         "--previous", str(out), "--retrieval-set", str(tmp_path / "none.jsonl")], embedder)
    assert status == 1
    assert out.read_bytes() == good                       # previous index untouched
    assert out.with_name("knowledge.db.rejected").exists()
