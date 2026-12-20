"""Checks on a built index (chunking-embedding-architecture, section 10).

`problems()` returns a list of failures; the workflow publishes only when it is empty.

Usage: python -m app.indexing.checks [knowledge.db] [previous.db]
"""
import json
import sqlite3
import sys
from pathlib import Path

from app.config import ROOT
from app.indexing.chunkers import MAX_TOKENS
from app.indexing.clean import redact

MAX_CHANGE = 0.20       # chunk and source counts may move by at most 20%
MIN_TOP5 = 0.90         # share of questions with the right source in the top 5
MIN_REJECTED = 0.90     # share of not-covered questions that are rejected


def _counts(path: Path) -> dict[str, int]:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("sources", "chunks")}
    finally:
        db.close()


def retrieval_scores(db_path: Path, embedder, questions_path: Path, threshold: float | None = None):
    """Run the fixed questions. Returns (top5_rate, rejected_rate, failures)."""
    from app.agents.retrieval import KnowledgeIndex
    index = KnowledgeIndex(db_path, embedder, **({"threshold": threshold} if threshold else {}))
    try:
        answerable = hit = unanswerable = rejected = 0
        failures = []
        for line in questions_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            q = json.loads(line)
            result = index.search(q["question"], scheme_isin=q.get("scheme_isin"))
            if q.get("expected_sources"):
                answerable += 1
                found = any(h.source_id in q["expected_sources"] for h in result.hits[:5]) and result.covered
                hit += found
                if not found:
                    failures.append(f"missed: {q['question']}")
            else:
                unanswerable += 1
                ok = not result.covered
                rejected += ok
                if not ok:
                    failures.append(f"not rejected: {q['question']}")
        return (hit / answerable if answerable else 1.0,
                rejected / unanswerable if unanswerable else 1.0, failures)
    finally:
        index.close()


def problems(db_path: Path, previous: Path | None = None, embedder=None,
             retrieval_set: Path | None = None) -> list[str]:
    found: list[str] = []
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        meta = dict(db.execute("SELECT key, value FROM meta"))
        for key in ("built_at", "model_name", "model_version", "chunker_version", "dim"):
            if not meta.get(key):
                found.append(f"meta: {key} missing")
        dim = int(meta.get("dim", 384))

        n_chunks = db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        if not n_chunks:
            return found + ["no chunks"]
        over = db.execute("SELECT COUNT(*) FROM chunks WHERE token_count > ?", (MAX_TOKENS,)).fetchone()[0]
        if over:
            found.append(f"{over} chunks are over {MAX_TOKENS} tokens")
        empty = db.execute("SELECT COUNT(*) FROM chunks WHERE trim(text) = ''").fetchone()[0]
        if empty:
            found.append(f"{empty} chunks are empty")
        bad_vec = db.execute("SELECT COUNT(*) FROM chunks WHERE length(embedding) != ?", (dim * 4,)).fetchone()[0]
        if bad_vec:
            found.append(f"{bad_vec} chunks do not have a {dim}-number vector")
        no_source = db.execute(
            "SELECT COUNT(*) FROM chunks c LEFT JOIN sources s USING (source_id) "
            "WHERE s.source_id IS NULL OR s.url = '' OR s.fetched_on = ''").fetchone()[0]
        if no_source:
            found.append(f"{no_source} chunks have no source with a URL and date")
        fts = db.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0]
        if fts != n_chunks:
            found.append(f"keyword index has {fts} rows for {n_chunks} chunks")

        pii = [cid for cid, text in db.execute("SELECT chunk_id, text FROM chunks") if redact(text) != text]
        if pii:
            found.append(f"PII pattern in {len(pii)} chunks, e.g. {pii[:3]}")

        for table in ("schemes", "scheme_registry", "scheme_aliases"):
            if not db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]:
                found.append(f"{table} is empty")
        no_alias = db.execute("SELECT COUNT(*) FROM schemes s WHERE NOT EXISTS "
                              "(SELECT 1 FROM scheme_aliases a WHERE a.isin = s.isin)").fetchone()[0]
        if no_alias:
            found.append(f"{no_alias} schemes have no alias")
    finally:
        db.close()

    if previous is not None and previous.exists():
        before, now = _counts(previous), _counts(db_path)
        for table in ("sources", "chunks"):
            if before[table] and abs(now[table] - before[table]) > MAX_CHANGE * before[table]:
                found.append(f"{table}: {now[table]}, was {before[table]} (more than 20% change)")

    if embedder is not None and retrieval_set is not None:
        top5, rejected, failures = retrieval_scores(db_path, embedder, retrieval_set)
        if top5 < MIN_TOP5:
            found.append(f"retrieval: correct source in top 5 for {top5:.0%}, need {MIN_TOP5:.0%}")
        if rejected < MIN_REJECTED:
            found.append(f"retrieval: {rejected:.0%} of not-covered questions rejected, need {MIN_REJECTED:.0%}")
    return found


def main(argv: list[str]) -> int:
    path = Path(argv[0]) if argv else ROOT / "data" / "processed" / "knowledge.db"
    previous = Path(argv[1]) if len(argv) > 1 else None
    issues = problems(path, previous)
    for issue in issues:
        print("PROBLEM:", issue)
    print("Index checks passed." if not issues else "")
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
