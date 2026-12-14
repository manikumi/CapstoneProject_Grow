"""Scrape page content for the sources listed in data/sources/.

Outputs JSON Lines files in data/processed/:
  schemes.jsonl        facts from Groww scheme pages (whitelisted fields only)
  help_articles.jsonl  question and answer from Groww help articles
  documents.jsonl      text of the curated official pages and PDFs

Returns, ratings, rankings, holdings and peer comparisons are never read into
the output. The script can be stopped and rerun: saved URLs are skipped.
Usage: python scripts/scrape_sources.py [documents help schemes] [--limit N]
"""
import csv
import datetime as dt
import html
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "data" / "sources"
OUT = ROOT / "data" / "processed"
UA = "Mozilla/5.0 (compatible; mf-faq-collector/1.0)"
DELAY = 1.0  # seconds between requests
MAX_REFUSALS = 5  # consecutive 403/429 answers before giving up
HELP_TOPICS = {"mutual-funds", "payments", "my-account", "onboarding"}

SCHEME_FIELDS = [
    "scheme_name", "fund_name", "fund_house", "isin", "scheme_code",
    "plan_type", "scheme_type", "category", "sub_category", "description",
    "expense_ratio", "exit_load", "min_sip_investment",
    "min_investment_amount", "mini_additional_investment", "lock_in",
    "benchmark_name", "fund_manager", "launch_date", "aum", "stamp_duty",
    "registrar_agent", "sid_url", "closed_scheme", "available_for_investment",
]

PII = [
    (re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "[PAN]"),
    (re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b"), "[AADHAAR]"),
    (re.compile(r"(?<!\d)(?:\+91[ -]?)?[6-9]\d{9}(?!\d)"), "[PHONE]"),
]


class Text(HTMLParser):
    """Visible text of an HTML fragment, one block per line."""

    SKIP = {"script", "style", "noscript", "svg", "nav", "header", "footer"}
    BLOCK = {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4", "table"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.depth:
            self.parts.append(data)


def to_text(markup):
    parser = Text()
    parser.feed(markup)
    lines = (re.sub(r"[ \t\xa0]+", " ", ln).strip()
             for ln in "".join(parser.parts).splitlines())
    return "\n".join(ln for ln in lines if ln)


def redact(text):
    for pattern, label in PII:
        text = pattern.sub(label, text)
    return text


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=60) as res:
        return res.read(), res.headers.get("Content-Type", "")


def parse_scheme(url):
    body = fetch(url)[0].decode("utf-8", errors="replace")
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', body, re.S)
    if not match:
        raise ValueError("no scheme data on page")
    data = json.loads(match.group(1))["props"]["pageProps"].get("mfServerSideData")
    if not data or not data.get("scheme_name"):
        raise ValueError("no scheme data on page")
    record = {key: data.get(key) for key in SCHEME_FIELDS}
    stats = data.get("return_stats") or [{}]
    record["riskometer"] = stats[0].get("risk")  # the only value read from stats
    return record


def parse_help(url):
    body = fetch(url)[0].decode("utf-8", errors="replace")
    slug = url.rstrip("/").split("/")[-1]
    pattern = (r'"questionId":"' + re.escape(slug) +
               r'"[^{}]*?"answerHtml":"((?:[^"\\]|\\.)*)"')
    match = re.search(pattern, body)
    if not match:
        raise ValueError("no answer on page")
    answer = to_text(html.unescape(json.loads('"' + match.group(1) + '"')))
    title = re.search(r"<title[^>]*>(.*?)</title>", body, re.S)
    question = html.unescape(title.group(1)) if title else slug
    question = question.split("|")[0].strip()
    if not answer:
        raise ValueError("empty answer")
    return {"question": redact(question), "answer": redact(answer)}


def parse_document(url):
    body, content_type = fetch(url)
    if "pdf" in content_type.lower() or body[:5] == b"%PDF-":
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "doc.pdf"
            path.write_bytes(body)
            text = subprocess.run(
                ["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
                capture_output=True, check=True,
            ).stdout.decode("utf-8", errors="replace")
        return {"format": "pdf", "text": text}
    return {"format": "html", "text": to_text(body.decode("utf-8", errors="replace"))}


def read_csv(name):
    with open(SOURCES / name, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def jobs(kind):
    if kind == "schemes":
        return [(r["url"], {}) for r in read_csv("groww_scheme_urls.csv")], parse_scheme
    if kind == "help":
        rows = read_csv("groww_help_urls.csv")
        return [(r["url"], {"topic": r["topic"]}) for r in rows
                if r["topic"] in HELP_TOPICS], parse_help
    rows = read_csv("official_sources.csv")
    # Groww help links go through the help parser; the NAV file is already
    # stored as amfi_schemes.csv.
    return [(r["url"], {"id": r["id"], "publisher": r["publisher"],
                        "title": r["title"], "category": r["category"]})
            for r in rows
            if r["id"] != "S09" and "groww.in/help" not in r["url"]], parse_document


FILES = {"schemes": "schemes.jsonl", "help": "help_articles.jsonl",
         "documents": "documents.jsonl"}


def run(kind, limit=None):
    todo, parser = jobs(kind)
    path = OUT / FILES[kind]
    done = set()
    if path.exists():
        with open(path, encoding="utf-8") as fh:
            done = {json.loads(line)["url"] for line in fh}
    todo = [job for job in todo if job[0] not in done][:limit]
    print(f"{kind}: {len(done)} saved, {len(todo)} to fetch", flush=True)
    failures, refusals = [], 0
    with open(path, "a", encoding="utf-8") as fh:
        for number, (url, meta) in enumerate(todo, 1):
            try:
                record = {"url": url, **meta, **parser(url),
                          "fetched_on": dt.date.today().isoformat()}
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                fh.flush()
                refusals = 0
            except urllib.error.HTTPError as err:
                failures.append((url, f"HTTP {err.code}"))
                refusals = refusals + 1 if err.code in (403, 429) else 0
            except Exception as err:  # one bad page must not end the run
                failures.append((url, f"{type(err).__name__}: {err}"[:150]))
            if refusals >= MAX_REFUSALS:
                print("The site is refusing requests. Stopping.", flush=True)
                sys.exit(2)
            if number % 100 == 0:
                print(f"  {kind}: {number}/{len(todo)}, {len(failures)} failed", flush=True)
            time.sleep(DELAY)
    with open(OUT / f"failed_{kind}.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["url", "reason"])
        writer.writerows(failures)
    print(f"{kind}: done, {len(failures)} failed", flush=True)


if __name__ == "__main__":
    args = sys.argv[1:]
    limit = None
    if "--limit" in args:
        index = args.index("--limit")
        limit = int(args[index + 1])
        del args[index:index + 2]
    OUT.mkdir(parents=True, exist_ok=True)
    for kind in args or ["documents", "help", "schemes"]:
        run(kind, limit)
