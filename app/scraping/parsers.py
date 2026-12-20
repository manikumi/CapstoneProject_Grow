"""Turn fetched pages into records. Pure functions: no network, easy to test.

Only whitelisted scheme fields are read. Returns, ratings, rankings, holdings
and peer comparisons never reach the output.
"""
import json
import re
import subprocess
import tempfile
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

SCHEME_FIELDS = [
    "scheme_name", "fund_name", "fund_house", "isin", "scheme_code",
    "plan_type", "scheme_type", "category", "sub_category", "description",
    "expense_ratio", "exit_load", "min_sip_investment",
    "min_investment_amount", "mini_additional_investment", "lock_in",
    "benchmark_name", "fund_manager", "launch_date", "aum", "stamp_duty",
    "registrar_agent", "sid_url", "closed_scheme", "available_for_investment",
]

# Keys that must never appear in any scraped scheme record.
FORBIDDEN_FIELDS = {
    "return_stats", "returns", "rating", "ratings", "rank", "ranking",
    "peer_comparison", "similar_funds", "holdings", "category_returns",
}

PII = [
    (re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "[PAN]"),
    (re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b"), "[AADHAAR]"),
    (re.compile(r"(?<!\d)(?:\+91[ -]?)?[6-9]\d{9}(?!\d)"), "[PHONE]"),
]

PAGE_MARK = "[[page {n}]]"


class NoAnswer(ValueError):
    """The page was fetched but holds no answer text."""


class Text(HTMLParser):
    """Visible text of an HTML document, one block per line.

    Headings become "# Title" lines, list items "- item" lines and table
    cells are separated by " | ".
    """

    SKIP = {"script", "style", "noscript", "svg", "nav", "header", "footer"}
    BLOCK = {"p", "div", "br", "tr", "table", "ul", "ol"}
    HEADINGS = {f"h{n}": n for n in range(1, 7)}
    CELLS = {"td", "th"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth += 1
        elif tag in self.HEADINGS:
            self.parts.append("\n" + "#" * self.HEADINGS[tag] + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1
        elif tag in self.CELLS:
            self.parts.append(" | ")
        elif tag in self.BLOCK or tag in self.HEADINGS or tag == "li":
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.depth:
            self.parts.append(data)


def to_text(markup: str) -> str:
    parser = Text()
    parser.feed(markup)
    lines = []
    for raw in "".join(parser.parts).splitlines():
        line = re.sub(r"[ \t\xa0]+", " ", raw).strip()
        line = re.sub(r"(\s*\|)+$", "", line).strip()  # trailing cell separator
        if line and line not in ("-", "#"):
            lines.append(line)
    return "\n".join(lines)


def redact(text: str) -> str:
    for pattern, label in PII:
        text = pattern.sub(label, text)
    return text


def parse_scheme(body: str) -> dict:
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', body, re.S)
    if not match:
        raise NoAnswer("no scheme data on page")
    data = json.loads(match.group(1))["props"]["pageProps"].get("mfServerSideData")
    if not data or not data.get("scheme_name"):
        raise NoAnswer("no scheme data on page")
    record = {key: data.get(key) for key in SCHEME_FIELDS}
    stats = data.get("return_stats") or [{}]
    record["riskometer"] = stats[0].get("risk")  # the only value read from stats
    return record


def _json_value_after(body: str, key: str, start: int, end: int):
    """Decode the JSON value of `"key":` found in body[start:end], else None."""
    found = re.compile(rf'"{key}"\s*:\s*').search(body, start, end)
    if not found:
        return None
    value, _ = json.JSONDecoder().raw_decode(body, found.end())
    return value


def parse_help(body: str, url: str) -> dict:
    slug = url.rstrip("/").split("/")[-1]
    title = re.search(r"<title[^>]*>(.*?)</title>", body, re.S)
    question = unescape(title.group(1)).split("|")[0].strip() if title else slug

    marker = re.compile(r'"questionId"\s*:\s*"' + re.escape(slug) + '"')
    answer = ""
    found = marker.search(body)
    while found and not answer:
        position = found.end()
        stop = body.find('"questionId"', position)
        stop = len(body) if stop < 0 else stop
        html_answer = _json_value_after(body, "answerHtml", position, stop)
        answer = to_text(html_answer) if html_answer else ""
        if not answer:  # some articles keep their text only in answerText
            plain = _json_value_after(body, "answerText", position, stop)
            answer = to_text(plain) if plain else ""
        found = marker.search(body, position)

    if not answer:
        if question in ("Help & Support", ""):
            raise NoAnswer("page has no answer (Groww serves an empty help shell)")
        raise NoAnswer("no answer text on page")
    return {"question": redact(question), "answer": redact(answer)}


def pdf_text(body: bytes) -> str:
    """Text of a PDF with a [[page N]] line before each page."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "doc.pdf"
        path.write_bytes(body)
        try:
            raw = subprocess.run(
                ["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
                capture_output=True, check=True,
            ).stdout.decode("utf-8", errors="replace")
        except FileNotFoundError as err:
            raise RuntimeError("pdftotext (poppler) is not installed") from err
    pages = []
    for number, page in enumerate(raw.split("\f"), 1):
        page = page.strip()
        if page:
            pages.append(PAGE_MARK.format(n=number) + "\n" + page)
    return "\n\n".join(pages)


def parse_document(body: bytes, content_type: str = "") -> dict:
    if "pdf" in content_type.lower() or body[:5] == b"%PDF-":
        return {"format": "pdf", "text": pdf_text(body)}
    return {"format": "html", "text": to_text(body.decode("utf-8", errors="replace"))}
