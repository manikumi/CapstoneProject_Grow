"""Cleaning before chunking (chunking-embedding-architecture, section 3).

1. Normalise Unicode and spaces, keeping line breaks.
2. Remove page furniture: repeated PDF headers and footers, page numbers, menu text.
3. Redact PII.
4. Remove passages that state returns or performance.
5. Remove exact duplicate texts (done across sources by `dedupe`).
"""
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from app.scraping.parsers import PAGE_MARK, redact as redact_numbers

PAGE_RE = re.compile(r"^\[\[page (\d+)\]\]$")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
# Contact addresses of the AMC or Groww are not personal data, but cannot be told
# apart from a user's email by pattern, so all emails are redacted.

FURNITURE_LINES = {
    "home", "content", "menu", "search", "skip to main content", "back to top",
    "print", "share", "login", "sign in", "sign up", "accept all cookies",
}
FURNITURE_PATTERNS = [
    re.compile(r"cookies?\b.*\b(accept|consent|policy)", re.I),
    re.compile(r"^::.*::$"),
    re.compile(r"^\s*page \d+( of \d+)?\s*$", re.I),
    re.compile(r"^\s*\d{1,3}\s*$"),          # bare page number
    re.compile(r"\.{6,}"),                    # table of contents leaders
]

PERFORMANCE = [
    re.compile(r"\bpast performance (may|is|does|cannot|of)\b", re.I),   # disclaimers and claims
    re.compile(r"\bCAGR\b"),
    re.compile(r"\b(annuali[sz]ed|absolute|trailing|historical|benchmark)\s+returns?\b", re.I),
    re.compile(r"\bpeer (comparison|group)\b", re.I),
    re.compile(r"\b(top|best)[- ]performing\b", re.I),
]
# "returns" with a percentage within a few words of it, in either order
RETURN_WORD = r"(?:returns?|returned|delivered|generated|gained|grew|yield(?:ed|s)?)"
RETURNS_PERCENT = re.compile(
    rf"\b{RETURN_WORD}\b(?:\W+\w+){{0,5}}?\W+\d+(?:\.\d+)?\s*%|"
    rf"\d+(?:\.\d+)?\s*%(?:\W+\w+){{0,4}}?\W+{RETURN_WORD}\b", re.I)
NOT_PERFORMANCE = re.compile(r"\btax returns?\b|\breturn of (units|money|amount)\b|\bfiling\b", re.I)


@dataclass
class CleanReport:
    furniture_lines: int = 0
    performance_blocks: int = 0
    pii_redactions: int = 0
    duplicates: int = 0
    notes: list[str] = field(default_factory=list)


def redact(text: str) -> str:
    return EMAIL_RE.sub("[EMAIL]", redact_numbers(text))


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("�", "-").replace("\x00", "")
    text = text.replace("\r", "")
    return "\n".join(re.sub(r"[ \t]+$", "", ln) for ln in text.split("\n"))


def _is_table_line(line: str) -> bool:
    return bool(re.search(r"\S {3,}\S", line))


def _squash_line(line: str, fmt: str) -> str:
    line = line.strip()
    if fmt == "pdf" and _is_table_line(line):  # layout text: wide gaps separate table cells
        return re.sub(r" {2,}", " | ", line)
    return re.sub(r"[ \t]{2,}", " ", line)


def _shape(line: str) -> str:
    return re.sub(r"\d+", "#", line.strip().lower())


def _repeated_shapes(lines_by_page: list[list[str]]) -> set[str]:
    """Short lines that appear on many pages: running headers and footers."""
    pages = len(lines_by_page)
    if pages < 4:
        return set()
    seen = Counter()
    for lines in lines_by_page:
        seen.update({_shape(ln) for ln in lines if ln.strip() and len(ln.strip()) < 100})
    need = max(3, int(pages * 0.3))
    return {s for s, n in seen.items() if n >= need and not re.fullmatch(r"[#\W]*", s)}


def is_performance(block: str) -> bool:
    if NOT_PERFORMANCE.search(block):
        return False
    block = re.sub(r"total returns? index", "", block, flags=re.I)  # a benchmark name
    if any(p.search(block) for p in PERFORMANCE):
        return True
    return bool(RETURNS_PERCENT.search(block))


def clean_text(text: str, fmt: str, report: CleanReport | None = None) -> str:
    """Clean one document or article. `fmt` is 'pdf' or 'html' (help text counts as html)."""
    report = report or CleanReport()
    text = normalise(text)
    raw_lines = text.split("\n")

    # Group lines by PDF page so repeated headers and footers can be found.
    pages: list[list[str]] = [[]]
    for line in raw_lines:
        if PAGE_RE.match(line.strip()):
            pages.append([line])
        else:
            pages[-1].append(line)
    repeated = _repeated_shapes([[l for l in p if not PAGE_RE.match(l.strip())] for p in pages]) \
        if fmt == "pdf" else set()

    kept: list[str] = []
    for page in pages:
        for line in page:
            stripped = line.strip()
            if PAGE_RE.match(stripped):
                kept.append(stripped)
                continue
            if stripped:
                drop = (stripped.lower() in FURNITURE_LINES
                        or any(p.search(stripped) for p in FURNITURE_PATTERNS)
                        or _shape(stripped) in repeated)
                if drop:
                    report.furniture_lines += 1
                    continue
                line = _squash_line(line, fmt)
            kept.append(line.strip() if not stripped else line)

    # Performance passages: whole lines for html, blank-line paragraphs for pdf.
    joined = "\n".join(kept)
    sep = "\n\n" if fmt == "pdf" else "\n"
    blocks = re.split(r"\n\s*\n", joined) if fmt == "pdf" else joined.split("\n")
    out = []
    for block in blocks:
        if block.strip() and not PAGE_RE.match(block.strip()) and is_performance(block):
            report.performance_blocks += 1
            continue
        out.append(block)
    result = sep.join(out)

    redacted = redact(result)
    if redacted != result:
        report.pii_redactions += 1
    result = re.sub(r"\n{3,}", "\n\n", redacted)
    return result.strip()


def dedupe(texts: list[tuple[str, str]], report: CleanReport | None = None) -> list[int]:
    """Indexes of (key, text) pairs to keep: the first of any exact duplicate text."""
    seen, keep = set(), []
    for index, (_, text) in enumerate(texts):
        norm = re.sub(r"\s+", " ", text).strip().lower()
        if norm in seen:
            if report:
                report.duplicates += 1
            continue
        seen.add(norm)
        keep.append(index)
    return keep


def page_marker_text(n: int) -> str:
    return PAGE_MARK.format(n=n)
