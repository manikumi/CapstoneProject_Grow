"""Fetch the listed pages and keep one record per URL in data/processed/.

Outputs (JSON Lines): schemes.jsonl, help_articles.jsonl, documents.jsonl,
plus failed_<kind>.csv with the reason for each page that could not be read.

A page that fails keeps its last good record and date (with the error noted),
so a bad day never removes content. The run can be stopped and rerun: saved
URLs are skipped unless --refetch is given. It stops when the site refuses
requests several times in a row.

Usage: python -m app.scraping.service [documents help schemes] [--limit N] [--refetch]
"""
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from app.config import ROOT
from app.scraping import parsers

SOURCES = ROOT / "data" / "sources"
OUT = ROOT / "data" / "processed"
UA = "Mozilla/5.0 (compatible; mf-faq-collector/1.0)"
DELAY = 1.0  # seconds between requests
MAX_REFUSALS = 5  # consecutive 403/429 answers before giving up
CHECKPOINT = 100  # rewrite the output file every N pages
HELP_TOPICS = {"mutual-funds", "payments", "my-account", "onboarding"}
FILES = {"schemes": "schemes.jsonl", "help": "help_articles.jsonl",
         "documents": "documents.jsonl"}


class Refused(RuntimeError):
    """The site keeps refusing requests."""


def fetch(url: str) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=60) as res:
        return res.read(), res.headers.get("Content-Type", "")


def _text(body: bytes) -> str:
    return body.decode("utf-8", errors="replace")


def parse_for(kind: str, url: str, body: bytes, content_type: str) -> dict:
    if kind == "schemes":
        return parsers.parse_scheme(_text(body))
    if kind == "help":
        return parsers.parse_help(_text(body), url)
    return parsers.parse_document(body, content_type)


def read_csv(name: str, sources: Path = SOURCES) -> list[dict]:
    with open(sources / name, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def jobs(kind: str, sources: Path = SOURCES) -> list[tuple[str, dict]]:
    if kind == "schemes":
        return [(r["url"], {}) for r in read_csv("groww_scheme_urls.csv", sources)]
    if kind == "help":
        rows = read_csv("groww_help_urls.csv", sources)
        return [(r["url"], {"topic": r["topic"]}) for r in rows
                if r["topic"] in HELP_TOPICS]
    rows = read_csv("official_sources.csv", sources)
    # Groww help links go through the help parser; the NAV file is already
    # stored as amfi_schemes.csv.
    return [(r["url"], {"id": r["id"], "publisher": r["publisher"],
                        "title": r["title"], "category": r["category"]})
            for r in rows
            if r["id"] != "S09" and "groww.in/help" not in r["url"]]


def load_records(path: Path) -> dict[str, dict]:
    records = {}
    if path.exists():
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    record = json.loads(line)
                    records[record["url"]] = record
    return records


def save_records(path: Path, records: dict[str, dict]) -> None:
    """Write the whole file atomically, so an interrupted run never truncates it."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for record in records.values():
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def apply_result(records: dict, url: str, meta: dict, today: str,
                 parsed: dict | None, error: str | None) -> None:
    """Store a fetch result. On failure the last good record is kept."""
    if parsed is not None:
        records[url] = {"url": url, **meta, **parsed, "fetched_on": today}
    elif url in records:
        records[url]["last_error"] = error
        records[url]["last_attempt"] = today


def run(kind: str, limit: int | None = None, refetch: bool = False,
        out: Path = OUT, sources: Path = SOURCES, delay: float = DELAY,
        fetcher=fetch) -> list[tuple[str, str]]:
    """Fetch pages of one kind. Returns the (url, reason) pairs that failed."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / FILES[kind]
    records = load_records(path)
    todo = [job for job in jobs(kind, sources) if refetch or job[0] not in records]
    todo = todo[:limit]
    print(f"{kind}: {len(records)} saved, {len(todo)} to fetch", flush=True)
    today = dt.date.today().isoformat()
    failures: list[tuple[str, str]] = []
    refusals = 0
    try:
        for number, (url, meta) in enumerate(todo, 1):
            parsed = error = None
            try:
                body, content_type = fetcher(url)
                parsed = parse_for(kind, url, body, content_type)
                refusals = 0
            except urllib.error.HTTPError as err:
                error = f"HTTP {err.code}"
                refusals = refusals + 1 if err.code in (403, 429) else 0
            except Exception as err:  # one bad page must not end the run
                error = f"{type(err).__name__}: {err}"[:150]
                refusals = 0
            apply_result(records, url, meta, today, parsed, error)
            if error:
                failures.append((url, error))
            if refusals >= MAX_REFUSALS:
                raise Refused("The site is refusing requests. Stopping.")
            if number % CHECKPOINT == 0:
                save_records(path, records)
                print(f"  {kind}: {number}/{len(todo)}, {len(failures)} failed", flush=True)
            time.sleep(delay)
    finally:
        save_records(path, records)  # also on Ctrl+C and on refusal
        with open(out / f"failed_{kind}.csv", "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["url", "reason"])
            writer.writerows(failures)
    print(f"{kind}: done, {len(failures)} failed", flush=True)
    return failures


def main(argv: list[str]) -> int:
    args = list(argv)
    limit = None
    if "--limit" in args:
        index = args.index("--limit")
        limit = int(args[index + 1])
        del args[index:index + 2]
    refetch = "--refetch" in args
    args = [a for a in args if a != "--refetch"]
    try:
        for kind in args or ["documents", "help", "schemes"]:
            run(kind, limit, refetch)
    except Refused as err:
        print(err, flush=True)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
