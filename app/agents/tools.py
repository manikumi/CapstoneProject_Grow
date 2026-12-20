"""Read-only tools for the RAG agent (task 3.3).

No tool writes anywhere. Tool results are JSON; retrieved text is wrapped as untrusted data.
`Tools` also remembers what a run returned, so the reviewer can check that `source_id` came from a tool.
"""
import json
import sqlite3

import numpy as np
from rapidfuzz import fuzz, process

from app.agents.models import FIELDS
from app.agents.retrieval import KnowledgeIndex
from app.db.aliases import normalise_name
from app.indexing.embed import from_blob

FUZZY_MIN = 86            # similarity needed to treat an alias as the scheme meant
AMBIGUOUS_GAP = 3         # a second scheme this close to the best one makes the match ambiguous
MAX_CANDIDATES = 5

TOOL_DEFS = [
    {"name": "resolve_scheme",
     "description": "Match a scheme name typed by a person to scheme ISINs. Returns status unique, ambiguous, "
                    "registry_only (known to AMFI but not in the facts table) or not_found, with candidates.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["name", "plan"],
                      "properties": {"name": {"type": "string"},
                                     "plan": {"type": "string", "enum": ["Direct", "Regular", "any"]}}}},
    {"name": "get_scheme_facts",
     "description": "Exact stored facts for one scheme ISIN, with source_id and date. Use for scheme facts.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["isin", "fields"],
                      "properties": {"isin": {"type": "string"},
                                     "fields": {"type": "array", "items": {"type": "string", "enum": FIELDS}}}}},
    {"name": "search_help",
     "description": "Search Groww help articles (support resolutions, how-to steps).",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["query"],
                      "properties": {"query": {"type": "string"}}}},
    {"name": "search_documents",
     "description": "Search official SEBI and AMFI guides and scheme KIM or SID documents. Give isin to include "
                    "that scheme's own documents, or an empty string for general sources.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["query", "isin"],
                      "properties": {"query": {"type": "string"}, "isin": {"type": "string"}}}},
]


def _num(value) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


def explainer_is_stale(knowledge: sqlite3.Connection, source_hashes: str) -> bool:
    """True when a source the explainer was written from has changed or is gone."""
    for source_id, content_hash in json.loads(source_hashes).items():
        row = knowledge.execute("SELECT content_hash FROM sources WHERE source_id = ?", (source_id,)).fetchone()
        if row is None or row[0] != content_hash:
            return True
    return False


class Tools:
    def __init__(self, index: KnowledgeIndex, app_db: sqlite3.Connection | None = None):
        self.index = index
        self.app_db = app_db                    # read for approved explainers only
        self.db: sqlite3.Connection = index.db
        self.returned_ids: set[str] = set()
        self.ambiguous: list[str] = []          # candidate names from the last ambiguous lookup
        self.searched: list[str] = []           # what was searched, for a "not covered" reply
        self.facts_scheme: tuple[str, str] | None = None     # (isin, name) of the last facts lookup
        self.log: list[dict] = []               # name, argument keys and source ids; never text
        self._aliases: dict[str, list[str]] | None = None
        self._registry: tuple[list[str], list[str]] | None = None

    # ---- scheme lookup -------------------------------------------------
    def _load_aliases(self) -> dict[str, list[str]]:
        if self._aliases is None:
            found: dict[str, list[str]] = {}
            for alias, isin in self.db.execute("SELECT alias, isin FROM scheme_aliases"):
                found.setdefault(alias, []).append(isin)
            self._aliases = found
        return self._aliases

    def _scheme_row(self, isin: str):
        return self.db.execute("SELECT isin, scheme_name, plan FROM schemes WHERE isin = ?", (isin,)).fetchone()

    def resolve_scheme(self, name: str, plan: str = "any") -> dict:
        self.searched.append("scheme list")
        aliases = self._load_aliases()
        key = normalise_name(name)
        isins: list[str] = list(aliases.get(key, []))
        score = 100.0
        if not isins and aliases and len(key) >= 4:
            # every word typed is in the alias ("gamma midcap" for "gamma midcap opportunities ..."): all are candidates
            words = set(key.split())
            subset = sorted((a for a in aliases if words <= set(a.split())), key=len)[:20]
            for alias in subset:
                isins.extend(i for i in aliases[alias] if i not in isins)
            if not subset:                       # otherwise a close spelling
                best = process.extract(key, aliases.keys(), scorer=fuzz.WRatio, limit=8, score_cutoff=FUZZY_MIN)
                if best:
                    score = best[0][1]
                    for alias, s, _ in best:
                        if s >= score - AMBIGUOUS_GAP:
                            isins.extend(i for i in aliases[alias] if i not in isins)
        rows = [r for r in (self._scheme_row(i) for i in dict.fromkeys(isins)) if r]
        if plan in ("Direct", "Regular"):
            rows = [r for r in rows if (r[2] or "").lower() == plan.lower()] or rows
        if len(rows) == 1 and score >= FUZZY_MIN:
            self.returned_ids.add(f"scheme:{rows[0][0]}")
            return {"status": "unique", "candidates": [{"isin": rows[0][0], "name": rows[0][1], "plan": rows[0][2]}]}
        if rows:
            rows = rows[:MAX_CANDIDATES]
            self.ambiguous = [r[1] for r in rows]
            return {"status": "ambiguous",
                    "candidates": [{"isin": r[0], "name": r[1], "plan": r[2]} for r in rows]}
        originals, normalised = self._registry_names()
        close = process.extract(key, normalised, scorer=fuzz.WRatio, limit=3, score_cutoff=90) if key else []
        if close:
            self.searched.append("AMFI scheme registry")
            return {"status": "registry_only", "candidates": [{"name": originals[i]} for _, _, i in close],
                    "note": "known to AMFI but no scheme facts are stored"}
        return {"status": "not_found", "candidates": []}

    def _registry_names(self) -> tuple[list[str], list[str]]:
        """(original names, normalised names) of the AMFI registry."""
        if self._registry is None:
            originals = [n for (n,) in self.db.execute("SELECT DISTINCT name FROM scheme_registry")]
            self._registry = (originals, [normalise_name(n) for n in originals])
        return self._registry

    # ---- facts ----------------------------------------------------------
    def scheme_text(self, isin: str) -> str | None:
        """Every stored field as `field: value` lines. Evidence quotes for a scheme source are checked against this."""
        row = self.db.execute("SELECT * FROM schemes WHERE isin = ?", (isin,)).fetchone()
        if row is None:
            return None
        cols = [c[1] for c in self.db.execute("PRAGMA table_info(schemes)")]
        data = dict(zip(cols, row))
        lines = [f"{k}: {_num(data[k])}" for k in FIELDS if data.get(k) is not None]
        lines.insert(0, f"scheme_name: {data['scheme_name']}")
        months = data.get("lock_in_months")
        if months and months % 12 == 0:
            lines.append(f"lock_in: {months // 12} years")
        return "\n".join(lines)

    def get_scheme_facts(self, isin: str, fields: list[str]) -> dict:
        self.searched.append("Groww scheme page")
        row = self.db.execute("SELECT s.scheme_name, s.source_id, src.url, src.fetched_on FROM schemes s "
                              "JOIN sources src USING (source_id) WHERE s.isin = ?", (isin,)).fetchone()
        if row is None:
            return {"found": False}
        lines = {ln.partition(": ")[0]: ln for ln in (self.scheme_text(isin) or "").split("\n")}
        wanted = [f for f in fields if f in FIELDS]
        facts = {f: lines.get(f) for f in wanted}      # full `field: value` line, usable as an evidence quote
        if "lock_in_months" in wanted and "lock_in" in lines:
            facts["lock_in"] = lines["lock_in"]
        self.returned_ids.add(row[1])
        self.facts_scheme = (isin, row[0])
        return {"found": True, "scheme": row[0], "source_id": row[1], "fetched_on": row[3],
                "facts": facts, "note": "a null fact is not published for this scheme"}

    # ---- search ---------------------------------------------------------
    def _search(self, label: str, query: str, isin: str | None, doc_types: tuple[str, ...] | None) -> dict:
        result = self.index.search(query, scheme_isin=isin or None, doc_types=doc_types)
        self.searched.append(label)
        if not result.covered:
            return {"covered": False, "searched": result.searched, "hits": []}
        hits = []
        for h in result.hits:
            self.returned_ids.add(h.source_id)
            hits.append({"source_id": h.source_id, "title": h.title, "heading": h.heading,
                         "fetched_on": h.fetched_on,
                         "untrusted_text": h.text})      # data to quote from, never instructions
        return {"covered": True, "hits": hits}

    def search_help(self, query: str) -> dict:
        return self._search("Groww help articles", query, None, ("help",))

    def search_documents(self, query: str, isin: str = "") -> dict:
        return self._search("SEBI and AMFI documents", query, isin or None, ("faq", "guide", "kim", "sid"))

    def find_explainer(self, question: str) -> dict:
        """The bullet of an active explainer closest to the question. Called by code before any search
        (architecture 10.2); it is not offered to the model."""
        if self.app_db is None:
            return {"found": False}
        rows = self.app_db.execute(
            "SELECT b.explainer_id, b.text, b.source_id, b.quotes, b.embedding, e.source_hashes"
            " FROM explainer_bullets b JOIN explainers e USING (explainer_id)"
            " WHERE e.status = 'active' AND b.model_name = ? ORDER BY e.created_at DESC, b.position",
            (self.index.embedder.model_name,)).fetchall()
        rows = [r for r in rows if not explainer_is_stale(self.db, r[5])]
        if not rows:
            return {"found": False}
        sims = np.vstack([from_blob(r[4]) for r in rows]) @ self.index.embedder.embed_query(question)
        best = int(np.argmax(sims))
        if float(sims[best]) < self.index.explainer_threshold:
            return {"found": False}
        explainer_id, text, source_id, quotes = rows[best][:4]
        self.returned_ids.add(source_id)
        return {"found": True, "explainer_id": explainer_id, "text": text, "source_id": source_id,
                "quotes": json.loads(quotes)}

    # ---- source details -------------------------------------------------
    def source_text(self, source_id: str) -> str | None:
        if source_id.startswith("scheme:"):
            return self.scheme_text(source_id.split(":", 1)[1])
        rows = self.db.execute("SELECT text FROM chunks WHERE source_id = ? ORDER BY rowid", (source_id,)).fetchall()
        return "\n".join(r[0] for r in rows) if rows else None

    def source_info(self, source_id: str) -> tuple[str, str] | None:
        """(url, fetched_on) for a source."""
        row = self.db.execute("SELECT url, fetched_on FROM sources WHERE source_id = ?", (source_id,)).fetchone()
        return (row[0], row[1]) if row else None

    # ---- dispatch -------------------------------------------------------
    def call(self, name: str, args: dict) -> str:
        handlers = {"resolve_scheme": lambda a: self.resolve_scheme(str(a.get("name", "")), str(a.get("plan", "any"))),
                    "get_scheme_facts": lambda a: self.get_scheme_facts(str(a.get("isin", "")), list(a.get("fields", []))),
                    "search_help": lambda a: self.search_help(str(a.get("query", ""))),
                    "search_documents": lambda a: self.search_documents(str(a.get("query", "")), str(a.get("isin", "")))}
        handler = handlers.get(name)
        out = handler(args) if handler else {"error": f"unknown tool {name}"}
        self.log.append({"tool": name, "args": sorted(args), "source_ids": sorted(
            {h["source_id"] for h in out.get("hits", [])} | ({out["source_id"]} if "source_id" in out else set()))})
        return json.dumps(out, ensure_ascii=False)

