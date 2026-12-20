"""Build knowledge.db from the scraped files in data/processed/.

Usage: python -m app.indexing.build [--out PATH] [--previous PATH] [--processed DIR]

The index is written to a temporary file, checked, and only then moved to
`--out`. A failed check leaves the previous index in place and the new file
next to it as `<out>.rejected`.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

from app.config import ROOT
from app.db import loader
from app.db.aliases import normalise_name
from app.indexing import chunkers, clean
from app.indexing.embed import Embedder, embed_with_reuse
from app.scraping.service import FILES, load_records

SCHEMA = ROOT / "app" / "db" / "knowledge_schema.sql"
MIN_DOCUMENT_CHARS = 500


@dataclass
class BuildReport:
    sources: int = 0
    chunks: int = 0
    embedded: int = 0        # chunks embedded in this build
    reused: int = 0          # chunks whose vector came from the previous build
    carried_sources: int = 0  # sources kept from the previous build after a failed fetch
    skipped_documents: list[str] = field(default_factory=list)
    load: dict = field(default_factory=dict)
    cleaning: dict = field(default_factory=dict)
    unmatched_isins: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "unmatched_isins"}


def help_source_id(url: str) -> str:
    return "help:" + url.split("/help/", 1)[-1].strip("/")


def listed_urls(sources_dir: Path) -> set[str]:
    urls = set()
    for name in ("official_sources.csv", "groww_help_urls.csv", "groww_scheme_urls.csv"):
        urls |= {row["url"] for row in _read_csv(sources_dir / name)}
    return urls


def _read_csv(path: Path) -> list[dict]:
    import csv
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def previous_vectors(previous: Path | None, embedder: Embedder) -> tuple[dict[str, bytes], bool]:
    """Vectors of the previous build by content hash, and whether they can be reused."""
    if previous is None or not previous.exists():
        return {}, False
    db = sqlite3.connect(f"file:{previous}?mode=ro", uri=True)
    try:
        meta = dict(db.execute("SELECT key, value FROM meta"))
        same = (meta.get("model_name") == embedder.model_name
                and meta.get("model_version") == embedder.model_version
                and meta.get("chunker_version") == chunkers.CHUNKER_VERSION)
        if not same:
            return {}, False
        return dict(db.execute("SELECT content_hash, embedding FROM chunks")), True
    finally:
        db.close()


def scheme_for_title(db: sqlite3.Connection, title: str) -> str:
    """ISIN of the scheme a KIM or SID title names, or '' when it is not exactly one."""
    match = re.match(r"^(?:KIM|SID)\s*-\s*(.+?)(?:\s*\(.*\))?$", title)
    if not match:
        return ""
    rows = db.execute("SELECT DISTINCT isin FROM scheme_aliases WHERE alias = ?",
                      (normalise_name(match.group(1)),)).fetchall()
    return rows[0][0] if len(rows) == 1 else ""


def _carry_over(db: sqlite3.Connection, previous: Path, allowed: set[str]) -> int:
    """Keep sources (with chunks and scheme facts) that failed today, with their old dates."""
    db.execute("ATTACH DATABASE ? AS prev", (str(previous),))
    rows = db.execute("SELECT source_id, url FROM prev.sources WHERE source_id NOT IN "
                      "(SELECT source_id FROM main.sources)").fetchall()
    keep = [sid for sid, url in rows if url in allowed]
    for sid in keep:
        db.execute("INSERT INTO sources SELECT * FROM prev.sources WHERE source_id = ?", (sid,))
        db.execute("INSERT INTO chunks SELECT * FROM prev.chunks WHERE source_id = ?", (sid,))
        db.execute("INSERT OR IGNORE INTO schemes SELECT * FROM prev.schemes WHERE source_id = ?", (sid,))
        db.execute("INSERT OR IGNORE INTO scheme_aliases SELECT a.* FROM prev.scheme_aliases a "
                   "JOIN prev.schemes s ON s.isin = a.isin WHERE s.source_id = ?", (sid,))
    db.commit()
    db.execute("DETACH DATABASE prev")
    return len(keep)


def build(processed: Path, sources_dir: Path, out: Path, embedder: Embedder,
          previous: Path | None = None) -> BuildReport:
    report = BuildReport()
    docs = load_records(processed / FILES["documents"])
    helps = load_records(processed / FILES["help"])
    schemes = load_records(processed / FILES["schemes"])
    count = embedder.count_tokens

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript(SCHEMA.read_text(encoding="utf-8"))

    # Structured facts: registry, schemes, aliases.
    loader.load_registry(db, sources_dir / "amfi_schemes.csv")
    load_report = loader.load_schemes(db, list(schemes.values()))
    report.load = load_report.as_dict()
    report.unmatched_isins = load_report.unmatched_isins

    # Text sources and their chunks.
    cleaning = clean.CleanReport()
    chunks: list[chunkers.Chunk] = []
    for record in docs.values():
        text = clean.clean_text(record["text"], record["format"], cleaning)
        if len(text) < MIN_DOCUMENT_CHARS:
            report.skipped_documents.append(record["id"])
            continue
        db.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?)", (
            record["id"], record["url"], record["publisher"], "official", record["title"],
            record["fetched_on"], hashlib.sha256(text.encode()).hexdigest()))
        isin = scheme_for_title(db, record["title"])
        chunks += chunkers.chunk_document(
            {"source_id": record["id"], "title": record["title"], "text": text,
             "format": record["format"], "fetched_on": record["fetched_on"]}, count, isin)
    for record in helps.values():
        sid = help_source_id(record["url"])
        answer = clean.clean_text(record["answer"], "html", cleaning)
        if not answer:
            continue
        db.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?)", (
            sid, record["url"], "Groww", "help", record["question"], record["fetched_on"],
            hashlib.sha256((record["question"] + answer).encode()).hexdigest()))
        chunks += chunkers.chunk_help({**record, "source_id": sid, "answer": answer}, count)

    keep = clean.dedupe([(c.chunk_id, c.text) for c in chunks], cleaning)
    chunks = [chunks[i] for i in keep]
    ids = set()
    for c in chunks:  # chunk ids must be unique
        base, n = c.chunk_id, 1
        while c.chunk_id in ids:
            c.chunk_id, n = f"{base}~{n}", n + 1
        ids.add(c.chunk_id)
    report.cleaning = {k: v for k, v in cleaning.__dict__.items() if k != "notes"}

    # Embeddings: reuse by content hash.
    old, reusable = previous_vectors(previous, embedder)
    by_hash = {c.content_hash: c.embed_text for c in chunks}
    vectors, new = embed_with_reuse(by_hash, old, embedder)
    report.embedded = new
    report.reused = len(by_hash) - new
    db.executemany(
        "INSERT INTO chunks (chunk_id, source_id, doc_type, heading, text, topic, scheme_isin, page,"
        " content_hash, token_count, embedding, fetched_on) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [(c.chunk_id, c.source_id, c.doc_type, c.heading, c.text, c.topic, c.scheme_isin, c.page,
          c.content_hash, count(c.embed_text), vectors[c.content_hash], c.fetched_on) for c in chunks])
    db.commit()

    if reusable and previous is not None:
        report.carried_sources = _carry_over(db, previous, listed_urls(sources_dir))

    db.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
    report.sources = db.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    report.chunks = db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    meta = {
        "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "model_name": embedder.model_name, "model_version": embedder.model_version,
        "dim": str(embedder.dim), "chunker_version": chunkers.CHUNKER_VERSION,
        "latest_fetch": db.execute("SELECT MAX(fetched_on) FROM sources").fetchone()[0] or "",
        "report": json.dumps(report.as_dict()),
    }
    db.executemany("INSERT INTO meta VALUES (?,?)", meta.items())
    db.commit()
    db.execute("VACUUM")
    db.close()
    os.replace(tmp, out)
    return report


def main(argv: list[str], embedder: Embedder | None = None) -> int:
    from app.indexing import checks
    from app.indexing.embed import FastEmbedder

    parser = argparse.ArgumentParser()
    parser.add_argument("--processed", type=Path, default=ROOT / "data" / "processed")
    parser.add_argument("--sources", type=Path, default=ROOT / "data" / "sources")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "processed" / "knowledge.db")
    parser.add_argument("--previous", type=Path, default=None)
    parser.add_argument("--retrieval-set", type=Path, default=ROOT / "evals" / "retrieval_set.jsonl")
    args = parser.parse_args(argv)

    embedder = embedder or FastEmbedder()
    candidate = args.out.with_name(args.out.name + ".candidate")
    report = build(args.processed, args.sources, candidate, embedder, args.previous)
    print(json.dumps(report.as_dict(), indent=2))
    if report.unmatched_isins:
        print(f"{len(report.unmatched_isins)} Groww schemes not in the AMFI list, e.g. "
              f"{report.unmatched_isins[:5]}")

    issues = checks.problems(candidate, args.previous, embedder,
                             args.retrieval_set if args.retrieval_set.exists() else None)
    for issue in issues:
        print("PROBLEM:", issue)
    if issues:
        rejected = args.out.with_name(args.out.name + ".rejected")
        os.replace(candidate, rejected)
        print(f"Index rejected; kept as {rejected}. The previous index stays in place.")
        return 1
    os.replace(candidate, args.out)
    print(f"Index passed its checks: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
