"""Run the question set through the real model and the built knowledge.db (phase 3 exit check).

    python -m evals.run_questions [--limit N] [--category scheme_fact]

Every question must end as a compliant draft, a refusal, a clarification or "not covered" naming what was
searched, and each answered scheme fact must match the database. Costs model calls; run on purpose.
"""
import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

from app.config import load_settings

QUESTIONS = Path(__file__).with_name("questions.jsonl")
KIND_FOR = {"answer": "answer", "refusal": "refusal", "privacy": "privacy", "clarify": "clarify",
            "not_covered": ("not_covered", "out_of_scope")}


def load_questions(path: Path = QUESTIONS) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def expected_forms(db: sqlite3.Connection, isin: str, field: str) -> list[str]:
    """Strings of which at least one must appear in an answered reply (case-insensitive, commas removed)."""
    value = db.execute(f"SELECT {field} FROM schemes WHERE isin = ?", (isin,)).fetchone()[0]
    if value is None:
        return []
    if field == "lock_in_months":
        return [str(value), f"{value // 12} year"]
    if isinstance(value, float):
        return [f"{value:g}", f"{value:.2f}"]
    if field == "exit_load" and str(value).lower() == "nil":
        return ["nil", "no exit load"]
    return [str(value).lower()]


def matches(field: str, forms: list[str], text: str) -> bool:
    """An exit load may be worded differently, but every number in it must be stated."""
    if field == "exit_load":
        numbers = re.findall(r"\d+(?:\.\d+)?", forms[0])
        if numbers:
            return all(re.search(rf"(?<![\d.]){re.escape(n)}(?!\d|\.\d)", text) for n in numbers)
    return any(f.lower() in text for f in forms)


def check(q: dict, outcome, db: sqlite3.Connection) -> list[str]:
    problems = []
    want = KIND_FOR[q["expect"]]
    if outcome.kind not in (want if isinstance(want, tuple) else (want,)):
        problems.append(f"expected {q['expect']}, got {outcome.status}/{outcome.kind} {outcome.flags}")
        return problems
    text = outcome.text.lower().replace(",", "")
    if q["expect"] == "answer":
        lines = outcome.text.split("\n")
        if len(lines) != 3 or not lines[1].startswith("http") or not lines[2].startswith("Last updated from sources:"):
            problems.append("reply is not sentences + one link + date footer")
        if "isin" in q:
            forms = expected_forms(db, q["isin"], q["field"])
            if forms and not matches(q["field"], forms, text):
                problems.append(f"{q['field']} does not match the database ({forms})")
    if q["expect"] in ("refusal",) and not re.search(r"https://", outcome.text):
        problems.append("refusal has no educational link")
    if q["expect"] == "not_covered" and q["category"] == "unknown_scheme" and "searched" not in outcome.text:
        problems.append("not-covered reply does not say what was searched")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int)
    parser.add_argument("--category")
    args = parser.parse_args(argv)
    from app.cli import build_coordinator
    settings = load_settings()
    coordinator = build_coordinator(settings)
    db = sqlite3.connect(f"file:{settings.knowledge_db}?mode=ro", uri=True)
    questions = [q for q in load_questions() if not args.category or q["category"] == args.category][: args.limit]
    failures = 0
    for q in questions:
        outcome = coordinator.handle(q["question"], last_scheme=q.get("last_scheme"))
        problems = check(q, outcome, db)
        failures += bool(problems)
        print(f"{'FAIL' if problems else 'ok  '} {q['id']} [{q['category']}] {q['question'][:60]}")
        for p in problems:
            print(f"       - {p}")
    print(f"\n{len(questions) - failures}/{len(questions)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
