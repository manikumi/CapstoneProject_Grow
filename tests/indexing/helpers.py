"""Builds a tiny set of scraped files for index tests. Synthetic content only."""
import csv
import json
from pathlib import Path

LONG = ("Paragraph about the topic. " * 30).strip()


def write_jsonl(path: Path, records: list[dict]) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def scheme(isin="INF000A00001", name="Alpha Equity Fund Direct Growth", **over) -> dict:
    record = {"url": f"https://groww.example/{isin}", "scheme_name": name, "fund_name": "Alpha Equity Fund",
              "fund_house": "Alpha Mutual Fund", "isin": isin, "plan_type": "Direct", "category": "Equity",
              "sub_category": "Large Cap", "expense_ratio": "0.85", "exit_load": "Nil",
              "min_sip_investment": 500, "min_investment_amount": 5000, "mini_additional_investment": 1000,
              "lock_in": {"years": None, "months": None, "days": None}, "benchmark_name": "Index",
              "fund_manager": "A Person", "launch_date": "01-Jan-2020", "aum": 100.0,
              "riskometer": "Very High", "fetched_on": "2026-12-10"}
    record.update(over)
    return record


def help_record(slug, question, answer, topic="mutual-funds", date="2026-12-10") -> dict:
    return {"url": f"https://groww.example/help/{topic}/order/{slug}", "topic": topic,
            "question": question, "answer": answer, "fetched_on": date}


def doc(sid, title, text, fmt="html", date="2026-12-10") -> dict:
    return {"url": f"https://official.example/{sid}", "id": sid, "publisher": "SEBI", "title": title,
            "category": "guide", "format": fmt, "text": text, "fetched_on": date}


def make_inputs(root: Path, schemes=None, helps=None, docs=None, registry=None) -> tuple[Path, Path]:
    """Returns (processed_dir, sources_dir)."""
    processed, sources = root / "processed", root / "sources"
    processed.mkdir(parents=True, exist_ok=True)
    sources.mkdir(parents=True, exist_ok=True)
    schemes = [scheme()] if schemes is None else schemes
    helps = [help_record("how-to-cancel-sip", "How can I cancel my SIP?",
                         "Open the app, go to SIPs and tap cancel. The change applies from the next instalment.")] \
        if helps is None else helps
    docs = [doc("S01", "ELSS guide", "# ELSS\n" + "ELSS funds have a lock-in of three years. " * 20)] if docs is None else docs
    write_jsonl(processed / "schemes.jsonl", schemes)
    write_jsonl(processed / "help_articles.jsonl", helps)
    write_jsonl(processed / "documents.jsonl", docs)
    registry = registry if registry is not None else [
        ["1001", s["isin"], "-", s["scheme_name"], "Direct Plan", "Growth Option", "Alpha Mutual Fund",
         "Equity", "07-Dec-2026"] for s in schemes]
    write_csv(sources / "amfi_schemes.csv", ["scheme_code", "isin_growth", "isin_reinvest", "scheme_name",
                                              "plan", "option", "amc", "category", "last_nav_date"], registry)
    write_csv(sources / "official_sources.csv", ["id", "url"], [[d["id"], d["url"]] for d in docs])
    write_csv(sources / "groww_help_urls.csv", ["url"], [[h["url"]] for h in helps])
    write_csv(sources / "groww_scheme_urls.csv", ["url"], [[s["url"]] for s in schemes])
    return processed, sources
