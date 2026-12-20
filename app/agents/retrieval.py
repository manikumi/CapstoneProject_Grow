"""Hybrid retrieval over knowledge.db (chunking-embedding-architecture, section 9).

Keyword search (FTS5) and vector search each give their top 20; weighted
reciprocal rank fusion merges them. On the retrieval set (evals/retrieval_set.jsonl)
vector-only found the right source in the top 5 for 58 of 59 questions, hybrid
for 55 to 56 and keyword-only for fewer, so KEYWORD_WEIGHT is 0 and keyword
search is off by default (the FTS5 index is still built). A scheme filter keeps one fund's documents from answering a
question about another. If the best vector similarity is below the threshold the
question is "not covered".
"""
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app.indexing.embed import Embedder, from_blob

POOL = 20                 # candidates from each search
RRF_K = 60                # score = sum of 1 / (RRF_K + rank)
TOP = 5                   # chunks handed to the RAG agent
KEYWORD_WEIGHT = 0.0      # weight of keyword ranks in the fusion; vector ranks have weight 1
# Best cosine similarity needed to count as covered. On the retrieval set, 0.71 rejects all
# 12 off-topic questions and covers 56 of 59 answerable ones (very short queries score lower).
COVERAGE_THRESHOLD = 0.71
# Cosine similarity between a question and an explainer bullet needed to reuse the bullet. In a small check with
# bge-small, matching questions scored 0.65 to 0.86 and other questions up to 0.72; a miss only means a normal search.
EXPLAINER_THRESHOLD = 0.75
STOPWORDS = {
    "a", "an", "the", "is", "are", "am", "do", "does", "did", "can", "i", "my", "me", "to", "of",
    "in", "on", "for", "and", "or", "how", "what", "when", "why", "which", "it", "this", "that",
    "be", "with", "at", "by", "from", "as", "if", "there", "any", "get", "have", "has", "will",
}


class IndexMismatch(RuntimeError):
    """The index was built with a different embedding model from the one in use."""


@dataclass
class Hit:
    chunk_id: str
    source_id: str
    doc_type: str
    heading: str
    text: str
    scheme_isin: str
    page: int | None
    score: float          # fused rank score
    similarity: float     # cosine similarity to the question
    url: str
    title: str
    fetched_on: str


@dataclass
class SearchResult:
    hits: list[Hit] = field(default_factory=list)
    covered: bool = False
    best_similarity: float = 0.0
    searched: str = ""    # what was searched, for the "not covered" reply


class KnowledgeIndex:
    def __init__(self, path: Path, embedder: Embedder, threshold: float = COVERAGE_THRESHOLD):
        self.embedder = embedder
        self.threshold = threshold
        self.explainer_threshold = EXPLAINER_THRESHOLD
        # Copied into memory (about 10 MB) so a reload can replace the file; read-only, shared by request threads
        disk = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        try:
            disk.backup(self.db)
        finally:
            disk.close()
        self.db.execute("PRAGMA query_only = ON")
        self.meta = dict(self.db.execute("SELECT key, value FROM meta"))
        if self.meta.get("model_name") != embedder.model_name:
            raise IndexMismatch(f"index built with {self.meta.get('model_name')}, "
                                f"query model is {embedder.model_name}")
        rows = self.db.execute(
            "SELECT c.rowid, c.chunk_id, c.source_id, c.doc_type, c.heading, c.text, c.topic,"
            " c.scheme_isin, c.page, c.embedding, s.url, s.title, s.fetched_on"
            " FROM chunks c JOIN sources s USING (source_id) ORDER BY c.rowid").fetchall()
        self.rows = rows
        self.rowid_to_pos = {r[0]: i for i, r in enumerate(rows)}
        self.matrix = (np.vstack([from_blob(r[9]) for r in rows]) if rows
                       else np.zeros((0, embedder.dim), np.float32))
        self.topics = np.array([r[6] for r in rows])
        self.schemes = np.array([r[7] for r in rows])
        self.doc_types = np.array([r[3] for r in rows])

    def _allowed(self, scheme_isin: str | None, topic: str | None,
                 doc_types: tuple[str, ...] | None = None) -> np.ndarray:
        """Chunks of one scheme are searched only for that scheme; others only for general questions."""
        ok = (self.schemes == "") | (self.schemes == (scheme_isin or "\0"))
        if doc_types:
            ok &= np.isin(self.doc_types, doc_types)
        if topic:
            ok &= (self.topics == "") | (self.topics == topic)
        return ok

    def _keyword(self, query: str, allowed: np.ndarray) -> list[int]:
        words = [w for w in re.findall(r"[A-Za-z0-9]+", query.lower()) if w not in STOPWORDS]
        if not words:
            return []
        match = " OR ".join(f'"{w}"' for w in dict.fromkeys(words))
        found = self.db.execute(
            "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT 200",
            (match,)).fetchall()
        positions = [self.rowid_to_pos[r[0]] for r in found]
        return [p for p in positions if allowed[p]][:POOL]

    def search(self, question: str, scheme_isin: str | None = None, topic: str | None = None,
               top: int = TOP, keyword_weight: float | None = None,
               doc_types: tuple[str, ...] | None = None) -> SearchResult:
        weight = KEYWORD_WEIGHT if keyword_weight is None else keyword_weight
        scope = "general sources" if not scheme_isin else f"sources for scheme {scheme_isin}"
        searched = f"help articles and official documents ({scope})"
        if not len(self.rows):
            return SearchResult(searched=searched)
        allowed = self._allowed(scheme_isin, topic, doc_types)
        query = self.embedder.embed_query(question)
        sims = self.matrix @ query
        sims = np.where(allowed, sims, -1.0)
        order = np.argsort(-sims)[:POOL]
        vector = [int(i) for i in order if allowed[i]]
        keyword = self._keyword(question, allowed) if weight > 0 else []

        scores: dict[int, float] = {}
        for ranking, w in ((keyword, weight), (vector, 1.0)):
            for rank, pos in enumerate(ranking, 1):
                scores[pos] = scores.get(pos, 0.0) + w / (RRF_K + rank)
        best = float(sims[vector[0]]) if vector else 0.0
        fused = sorted(scores, key=scores.get, reverse=True)[:top]
        hits = []
        for pos in fused:
            r = self.rows[pos]
            hits.append(Hit(r[1], r[2], r[3], r[4], r[5], r[7], r[8], scores[pos], float(sims[pos]),
                            r[10], r[11], r[12]))
        return SearchResult(hits=hits, covered=best >= self.threshold, best_similarity=best,
                            searched=searched)

    def close(self) -> None:
        self.db.close()
