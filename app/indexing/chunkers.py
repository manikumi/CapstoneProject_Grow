"""Chunkers (chunking-embedding-architecture, section 4).

Chunks follow the structure of the content. Sizes are in tokens of the embedding
model: target 300, maximum 450 including the context line, overlap 50 (only when
a section has to be cut), minimum 40 (smaller pieces join a neighbour).
"""
import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass

from app.scraping.parsers import PAGE_MARK  # noqa: F401  (format of the page markers)

MAX_TOKENS = 450
TARGET = 300
OVERLAP = 50
MINIMUM = 40
CHUNKER_VERSION = "1"

Count = Callable[[str], int]
PAGE_RE = re.compile(r"^\[\[page (\d+)\]\]$")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
QUESTION_RE = re.compile(r"^(\d{1,3})\)\s+(.*)$")
HEADING_RE = re.compile(
    r"^(?:\d{1,2}(?:\.\d{1,2}){0,2}\.?|[A-Z]\.|PART\s+[IVX]+\.?|SECTION\s+[IVX]+\.?)"
    r"\s*[A-Za-z][A-Za-z0-9 ,/&()'\-:]{2,80}$")
FAQ_SOURCES = {"S02"}
KIM_SOURCES = {"S23": "kim", "S24": "sid"}


@dataclass
class Chunk:
    source_id: str
    doc_type: str        # help | faq | guide | kim | sid
    title: str           # source title, first part of the context line
    heading: str         # section path, second part of the context line
    text: str            # the passage as in the source
    fetched_on: str
    topic: str = ""
    scheme_isin: str = ""
    page: int | None = None
    chunk_id: str = ""

    @property
    def context(self) -> str:
        return f"{self.title} > {self.heading}" if self.heading else self.title

    @property
    def embed_text(self) -> str:
        return f"{self.context}\n{self.text}"

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.embed_text.encode("utf-8")).hexdigest()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "section"


# ---- splitting -------------------------------------------------------------

def _table_like(text: str) -> bool:
    lines = [ln for ln in text.split("\n") if ln.strip()]
    return len(lines) >= 3 and sum(" | " in ln for ln in lines) >= 0.6 * len(lines)


def _split_words(text: str, limit: int, count: Count) -> list[str]:
    pieces, current = [], []
    for word in text.split():
        if current and count(" ".join(current + [word])) > limit:
            pieces.append(" ".join(current))
            current = []
        current.append(word)
    if current:
        pieces.append(" ".join(current))
    return pieces


def explode(unit: str, limit: int, count: Count) -> list[str]:
    """Split one unit into parts of at most `limit` tokens.

    Order: table rows (header repeated), then lines, then sentences, then words.
    """
    if count(unit) <= limit:
        return [unit]
    if _table_like(unit):
        header, *rows = unit.split("\n")
        parts, current = [], [header]
        for row in rows:
            if len(current) > 1 and count("\n".join(current + [row])) > limit:
                parts.append("\n".join(current))
                current = [header]
            current.append(row)
        parts.append("\n".join(current))
        return [p for part in parts for p in explode(part, limit, count)]
    lines = unit.split("\n")
    if len(lines) > 1:
        return [p for ln in lines for p in explode(ln, limit, count)]
    sentences = [s for s in SENTENCE_RE.split(unit) if s]
    if len(sentences) > 1:
        return [p for s in sentences for p in explode(s, limit, count)]
    return _split_words(unit, limit, count)


def split_text(text: str, count: Count, budget: int, target: int = TARGET,
               overlap: int = OVERLAP, minimum: int = MINIMUM) -> list[str]:
    """Cut text into passages of at most `budget` tokens, aiming at `target`."""
    text = text.strip()
    if not text:
        return []
    if count(text) <= budget:
        return [text]
    target = min(target, budget)
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    units = [u for p in paragraphs for u in explode(p.strip(), budget, count)]
    sizes = [count(u) for u in units]

    pieces: list[list[int]] = []
    current: list[int] = []
    total = 0
    for i, size in enumerate(sizes):
        if current and total + size + 1 > target:
            pieces.append(current)
            carry, carried = [], 0
            for j in reversed(current):  # repeat trailing units, up to `overlap` tokens
                if carried + sizes[j] + 1 > overlap:
                    break
                carry.insert(0, j)
                carried += sizes[j] + 1
            if carry and carried + size + 1 > budget:
                carry, carried = [], 0
            current, total = carry, carried
        current = current + [i]
        total += size + 1
    if current:
        pieces.append(current)

    texts = ["\n".join(units[i] for i in piece) for piece in pieces]
    merged: list[str] = []
    for part in texts:
        if merged and count(part) < minimum and count(merged[-1] + "\n" + part) <= budget:
            merged[-1] = merged[-1] + "\n" + part
        else:
            merged.append(part)
    if len(merged) > 1 and count(merged[0]) < minimum and count(merged[0] + "\n" + merged[1]) <= budget:
        merged[1] = merged[0] + "\n" + merged[1]
        merged = merged[1:]
    return merged


def _budget(count: Count, context: str, extra: str = "") -> int:
    used = count(context) + (count(extra) if extra else 0) + 4
    return max(MAX_TOKENS - used, 60)


def _make(proto: Chunk, heading: str, pieces: list[str], page: int | None = None,
          prefix: str = "") -> list[Chunk]:
    out = []
    for position, piece in enumerate(pieces):
        out.append(Chunk(
            source_id=proto.source_id, doc_type=proto.doc_type, title=proto.title,
            heading=heading, text=(prefix + piece) if prefix else piece,
            fetched_on=proto.fetched_on, topic=proto.topic, scheme_isin=proto.scheme_isin,
            page=page, chunk_id=f"{proto.source_id}#{slug(heading)}#{position}"))
    return out


# ---- help articles and FAQ questions ---------------------------------------

def chunk_qa(proto: Chunk, heading: str, question: str, answer: str, count: Count,
             page: int | None = None) -> list[Chunk]:
    """Question and answer stay together; a long answer is cut by paragraph and the
    question is repeated in each part."""
    context = f"{proto.title} > {heading}"
    prefix = question.strip() + "\n"
    budget = _budget(count, context, question)
    pieces = split_text(answer, count, budget)
    return _make(proto, heading, pieces, page, prefix=prefix)


def chunk_help(record: dict, count: Count) -> list[Chunk]:
    proto = Chunk(source_id=record["source_id"], doc_type="help", title="Groww help",
                  heading="", text="", fetched_on=record["fetched_on"], topic=record.get("topic", ""))
    heading = record.get("topic", "").replace("-", " ") or "help"
    return chunk_qa(proto, heading, record["question"], record["answer"], count)


# ---- documents -------------------------------------------------------------

def _pages(text: str) -> list[tuple[int | None, list[str]]]:
    """Lines of a document grouped by PDF page (page None for html)."""
    out: list[tuple[int | None, list[str]]] = [(None, [])]
    for line in text.split("\n"):
        match = PAGE_RE.match(line.strip())
        if match:
            out.append((int(match.group(1)), []))
        else:
            out[-1][1].append(line)
    return [(p, ls) for p, ls in out if any(l.strip() for l in ls)]


def _merge_small(sections: list[dict], count: Count) -> list[dict]:
    """Join sections under MINIMUM tokens to a neighbour. Each is {heading, text, page}."""
    merged: list[dict] = []
    pending: dict | None = None
    for section in sections:
        if pending:
            section = {**section, "text": pending["text"] + "\n" + section["text"],
                       "page": pending["page"]}
            pending = None
        if count(section["text"]) < MINIMUM:
            if merged and count(merged[-1]["text"] + "\n" + section["text"]) <= TARGET:
                merged[-1]["text"] += "\n" + section["text"]
            else:
                pending = section
            continue
        merged.append(dict(section))
    if pending:
        if merged and count(merged[-1]["text"] + "\n" + pending["text"]) <= MAX_TOKENS - 60:
            merged[-1]["text"] += "\n" + pending["text"]
        else:
            merged.append(pending)
    return merged


def _emit_sections(proto: Chunk, sections: list[dict], count: Count) -> list[Chunk]:
    out = []
    seen: dict[str, int] = {}
    for section in _merge_small(sections, count):
        heading = section["heading"]
        context = f"{proto.title} > {heading}" if heading else proto.title
        pieces = split_text(section["text"], count, _budget(count, context))
        chunks = _make(proto, heading, pieces, section.get("page"))
        n = seen.get(slug(heading), 0)
        seen[slug(heading)] = n + 1
        if n:  # same heading twice in one document: keep ids unique
            for c in chunks:
                c.chunk_id = c.chunk_id.replace("#", f"#{n}-", 1)
        out.extend(chunks)
    return out


def _html_sections(text: str, title: str) -> list[dict]:
    sections: list[dict] = []
    path: list[tuple[int, str]] = []
    current = {"heading": title, "lines": [], "page": None}

    def close():
        body = "\n".join(current["lines"]).strip()
        if body:
            sections.append({"heading": current["heading"], "text": body, "page": None})

    for line in text.split("\n"):
        match = re.match(r"^(#{1,6}) (.+)$", line)
        if match:
            close()
            level, name = len(match.group(1)), match.group(2).strip()
            path = [(l, n) for l, n in path if l < level] + [(level, name)]
            names = []
            for _, n in path:
                if not names or names[-1] != n:  # "# X" followed by "## X" is one heading
                    names.append(n)
            current = {"heading": " > ".join(names), "lines": [], "page": None}
        else:
            current["lines"].append(line)
    close()
    return sections


def _pdf_page_sections(text: str) -> list[dict]:
    sections = []
    for page, lines in _pages(text):
        body = "\n".join(lines).strip()
        if body:
            sections.append({"heading": f"Page {page}" if page else "", "text": body, "page": page})
    return sections


def _numbered_sections(text: str) -> list[dict]:
    """KIM and SID: sections start at numbered or lettered heading lines."""
    sections: list[dict] = []
    current = {"heading": "Front matter", "lines": [], "page": None}

    def close():
        body = "\n".join(current["lines"]).strip()
        if body:
            sections.append({"heading": current["heading"], "text": body, "page": current["page"]})

    page = None
    for line in text.split("\n"):
        match = PAGE_RE.match(line.strip())
        if match:
            page = int(match.group(1))
            if current["page"] is None:
                current["page"] = page
            continue
        stripped = line.strip()
        if (HEADING_RE.match(stripped) and not stripped.endswith((".", ",", ";"))
                and " | " not in stripped and len(stripped.split()) <= 12):
            close()
            current = {"heading": stripped, "lines": [], "page": page}
        else:
            current["lines"].append(line)
    close()
    return sections


def _faq_chunks(proto: Chunk, text: str, count: Count) -> list[Chunk]:
    items: list[dict] = []
    intro = {"heading": "Introduction", "text": [], "page": None}
    current = None
    page = None
    for line in text.split("\n"):
        match = PAGE_RE.match(line.strip())
        if match:
            page = int(match.group(1))
            continue
        q = QUESTION_RE.match(line.strip())
        if q:
            current = {"n": int(q.group(1)), "question": [q.group(2)], "answer": [], "page": page,
                       "open": not q.group(2).rstrip().endswith("?")}
            items.append(current)
        elif current is not None:
            if current["open"] and len(current["question"]) < 4:
                current["question"].append(line.strip())
                current["open"] = not line.strip().endswith("?")
            else:
                current["open"] = False
                current["answer"].append(line)
        else:
            intro["text"].append(line)

    chunks: list[Chunk] = []
    intro_text = "\n".join(intro["text"]).strip()
    if intro_text:
        chunks += _emit_sections(proto, [{"heading": "Introduction", "text": intro_text, "page": None}], count)
    for item in items:
        question = " ".join(" ".join(item["question"]).split())
        answer = "\n".join(item["answer"]).strip()
        if answer:
            chunks += chunk_qa(proto, f"Question {item['n']}", question, answer, count, item["page"])
    return chunks


def doc_type_for(source_id: str) -> str:
    if source_id in FAQ_SOURCES:
        return "faq"
    return KIM_SOURCES.get(source_id, "guide")


def chunk_document(record: dict, count: Count, scheme_isin: str = "") -> list[Chunk]:
    """Chunk one official page or PDF. `record` has source_id, title, text, format, fetched_on."""
    source_id = record["source_id"]
    doc_type = doc_type_for(source_id)
    proto = Chunk(source_id=source_id, doc_type=doc_type, title=record["title"], heading="",
                  text="", fetched_on=record["fetched_on"], scheme_isin=scheme_isin)
    text = record["text"]
    if doc_type == "faq":
        return _faq_chunks(proto, text, count)
    if doc_type in ("kim", "sid"):
        return _emit_sections(proto, _numbered_sections(text), count)
    if record.get("format") == "pdf":
        return _emit_sections(proto, _pdf_page_sections(text), count)
    return _emit_sections(proto, _html_sections(text, record["title"]), count)
