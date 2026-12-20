"""Load schemes and the AMFI registry into knowledge.db tables."""
import csv
import datetime as dt
import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from app.db.aliases import scheme_aliases


def parse_expense_ratio(value) -> float | None:
    """'0.85' or '0.85%' -> 0.85; missing or unreadable -> None."""
    if value is None:
        return None
    text = str(value).strip().rstrip("%").strip()
    try:
        number = float(text)
    except ValueError:
        return None
    return number if 0 <= number < 100 else None


def parse_lock_in_months(value) -> int | None:
    """{'years': 3, 'months': 0, 'days': 0} -> 36. All fields empty -> None (not stated)."""
    if not isinstance(value, dict):
        return None
    parts = [value.get(k) for k in ("years", "months", "days")]
    if all(p is None for p in parts):
        return None
    years, months, days = (p or 0 for p in parts)
    return int(years) * 12 + int(months) + (int(days) + 15) // 30


def parse_amfi_date(value: str | None) -> str | None:
    try:
        return dt.datetime.strptime((value or "").strip(), "%d-%b-%Y").date().isoformat()
    except ValueError:
        return None


def scheme_source_id(isin: str) -> str:
    return f"scheme:{isin}"


def record_hash(record: dict) -> str:
    stable = {k: v for k, v in record.items() if k not in ("fetched_on", "last_error", "last_attempt")}
    return hashlib.sha256(json.dumps(stable, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _isin(value: str | None) -> str | None:
    value = (value or "").strip()
    return value if re.fullmatch(r"[A-Z0-9]{12}", value) else None


@dataclass
class LoadReport:
    schemes: int = 0
    registry: int = 0
    aliases: int = 0
    unmatched_isins: list[str] = field(default_factory=list)   # Groww scheme not in AMFI list
    registry_only: int = 0   # active AMFI Direct Growth schemes with no Groww page

    def as_dict(self) -> dict:
        return {"schemes": self.schemes, "registry": self.registry, "aliases": self.aliases,
                "unmatched_isins": len(self.unmatched_isins), "registry_only": self.registry_only}


def load_registry(db: sqlite3.Connection, amfi_csv: Path) -> int:
    rows = []
    with open(amfi_csv, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            rows.append((r["scheme_code"], _isin(r["isin_growth"]), _isin(r["isin_reinvest"]),
                         r["scheme_name"], r["plan"], r["option"], r["amc"], r["category"],
                         parse_amfi_date(r["last_nav_date"])))
    db.executemany("INSERT OR REPLACE INTO scheme_registry VALUES (?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def scheme_row(record: dict, amfi_code: str | None) -> tuple:
    return (
        record["isin"], " ".join(record["scheme_name"].split()), record.get("fund_name"), record.get("fund_house"),
        record.get("plan_type"), record.get("category"), record.get("sub_category"),
        parse_expense_ratio(record.get("expense_ratio")), record.get("exit_load"),
        record.get("min_sip_investment"), record.get("min_investment_amount"),
        record.get("mini_additional_investment"), parse_lock_in_months(record.get("lock_in")),
        record.get("riskometer"), record.get("benchmark_name"), record.get("fund_manager"),
        record.get("launch_date"), record.get("aum"), record.get("stamp_duty"),
        record.get("registrar_agent"), record.get("sid_url"),
        int(bool(record.get("closed_scheme"))), int(bool(record.get("available_for_investment"))),
        amfi_code, scheme_source_id(record["isin"]),
    )


def load_schemes(db: sqlite3.Connection, records: list[dict]) -> LoadReport:
    """Insert scheme facts, their sources and aliases. The registry must be loaded first."""
    report = LoadReport()
    by_isin: dict[str, list[tuple]] = {}
    for isin, isin2, code, name in db.execute(
            "SELECT isin, isin_reinvest, amfi_code, name FROM scheme_registry"):
        for key in (isin, isin2):
            if key:
                by_isin.setdefault(key, []).append((code, name))

    seen = set()
    for record in records:
        isin = _isin(record.get("isin"))
        if not isin or not record.get("scheme_name") or isin in seen:
            continue
        seen.add(isin)
        record = {**record, "isin": isin}
        matches = by_isin.get(isin, [])
        if not matches:
            report.unmatched_isins.append(isin)
        code = matches[0][0] if matches else None
        db.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?)", (
            scheme_source_id(isin), record["url"], "Groww", "scheme_page",
            record["scheme_name"], record["fetched_on"], record_hash(record)))
        db.execute("INSERT INTO schemes VALUES (" + ",".join("?" * 25) + ")",
                   scheme_row(record, code))
        names = tuple(name for _, name in matches)
        for alias in scheme_aliases(record["scheme_name"], record.get("fund_name"),
                                    record.get("fund_house"), names):
            db.execute("INSERT OR IGNORE INTO scheme_aliases VALUES (?,?)", (alias, isin))
    report.schemes = len(seen)
    report.aliases = db.execute("SELECT COUNT(*) FROM scheme_aliases").fetchone()[0]
    report.registry = db.execute("SELECT COUNT(*) FROM scheme_registry").fetchone()[0]

    latest = db.execute("SELECT MAX(last_nav_date) FROM scheme_registry").fetchone()[0]
    if latest:
        report.registry_only = db.execute(
            """SELECT COUNT(*) FROM scheme_registry r
               WHERE r.plan LIKE '%Direct%' AND r.option LIKE '%Growth%'
                 AND r.last_nav_date >= date(?, '-30 day')
                 AND NOT EXISTS (SELECT 1 FROM schemes s WHERE s.isin IN (r.isin, r.isin_reinvest))""",
            (latest,)).fetchone()[0]
    return report
