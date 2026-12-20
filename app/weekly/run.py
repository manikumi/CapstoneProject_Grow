"""Weekly run (task 4.8): a fixed pipeline with a resumable run record, ending in pending actions.

    python -m app.weekly.run --csv reviews.csv        start a run from a supplied CSV
    python -m app.weekly.run --fetch                  fetch from Google Play (opt-in, see docs/sources.md)
    python -m app.weekly.run --resume <run_id>        continue a failed run from the step that failed

Steps are finished one by one and recorded in `weekly_runs.state_json`, so a rerun resumes at the failed step.
The explainer is built before the pulse is rendered so that the pulse can say whether one was produced.
Nothing here sends or writes outside app.db; the actions it creates wait for human approval (phase 5).
"""
import argparse
import json
import logging
import sqlite3
import sys
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from app.agents.llm import ModelClient
from app.agents.retrieval import KnowledgeIndex
from app.agents.tools import Tools
from app.config import Settings
from app.db.payloads import payload_hash
from app.weekly import explainer as explainer_mod
from app.weekly import pulse as pulse_mod
from app.weekly import reviews as reviews_mod
from app.weekly import themes as themes_mod

log = logging.getLogger("weekly")
STEPS = ["fetch", "clean", "themes", "label", "rank", "confusion", "explainer", "pulse", "queue"]


class RunError(Exception):
    pass


@dataclass
class RunResult:
    run_id: str
    status: str                  # completed | failed
    failed_step: str | None = None
    pulse_id: str | None = None
    explainer_id: str | None = None
    action_ids: list[str] | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class WeeklyRun:
    def __init__(self, db: sqlite3.Connection, index: KnowledgeIndex, client: ModelClient, settings: Settings, *,
                 fetcher: Callable[[], list[dict]] | None = None, today: date | None = None,
                 reviews_dir: Path | None = None, window_days: int = reviews_mod.WINDOW_DAYS):
        self.db, self.index, self.client, self.settings = db, index, client, settings
        self.fetcher, self.today, self.window_days = fetcher, today or date.today(), window_days
        self.reviews_dir = reviews_dir or settings.data_dir / "reviews"
        self.tools = Tools(index)

    # ---- run record -----------------------------------------------------
    def start(self, csv_path: Path | None = None) -> RunResult:
        run_id = uuid.uuid4().hex
        start = (self.today - timedelta(days=self.window_days)).isoformat()
        state = {"done": [], "csv": str(csv_path) if csv_path else None}
        self.db.execute("INSERT INTO weekly_runs (run_id, started_at, status, window_start, window_end, state_json)"
                        " VALUES (?,?,?,?,?,?)", (run_id, _now(), "running", start, self.today.isoformat(),
                                                  json.dumps(state)))
        self.db.commit()
        return self._execute(run_id)

    def resume(self, run_id: str) -> RunResult:
        row = self.db.execute("SELECT status FROM weekly_runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise RunError("unknown run")
        if row[0] == "completed":
            return self._result(run_id, "completed", None)
        self.db.execute("UPDATE weekly_runs SET status='running', failed_step=NULL WHERE run_id = ?", (run_id,))
        self.db.commit()
        return self._execute(run_id)

    def _state(self, run_id: str) -> dict:
        return json.loads(self.db.execute("SELECT state_json FROM weekly_runs WHERE run_id = ?",
                                          (run_id,)).fetchone()[0])

    def _save(self, run_id: str, state: dict) -> None:
        self.db.execute("UPDATE weekly_runs SET state_json = ? WHERE run_id = ?", (json.dumps(state), run_id))
        self.db.commit()

    def _execute(self, run_id: str) -> RunResult:
        state = self._state(run_id)
        for step in STEPS:
            if step in state["done"]:
                continue
            try:
                getattr(self, f"_step_{step}")(run_id, state)
            except Exception as exc:               # record where it stopped
                # our own RunError messages are safe to show; other messages may quote data, so keep the type only
                reason = str(exc) if isinstance(exc, RunError) else type(exc).__name__
                self.db.rollback()
                log.warning("weekly run %s failed at %s: %s", run_id, step, type(exc).__name__)
                self.db.execute("UPDATE weekly_runs SET status='failed', failed_step=?, note=? WHERE run_id = ?",
                                (step, reason, run_id))
                self._save(run_id, state)
                return self._result(run_id, "failed", step)
            state["done"].append(step)
            self._save(run_id, state)
        self.db.execute("UPDATE weekly_runs SET status='completed', finished_at=?, failed_step=NULL, note=''"
                        " WHERE run_id = ?", (_now(), run_id))
        self.db.commit()
        return self._result(run_id, "completed", None)

    def _result(self, run_id: str, status: str, step: str | None) -> RunResult:
        state = self._state(run_id)
        actions = [r[0] for r in self.db.execute("SELECT action_id FROM actions WHERE run_id = ? ORDER BY type",
                                                 (run_id,))]
        return RunResult(run_id, status, step, state.get("pulse_id"), (state.get("explainer") or {}).get("id"),
                         actions)

    # ---- steps ----------------------------------------------------------
    def _reviews(self, run_id: str) -> list[reviews_mod.Review]:
        return reviews_mod.run_reviews(self.db, run_id)

    def _step_fetch(self, run_id: str, state: dict) -> None:
        if state.get("csv"):
            return                                  # a supplied CSV
        if self.fetcher is None:
            raise RunError("no reviews file: add a CSV to data/reviews/ and run again")
        path = self.reviews_dir / f"reviews_{run_id}.csv"
        reviews_mod.fetch_to_csv(self.fetcher, path, self.today, self.window_days)
        state["csv"] = str(path)

    def _step_clean(self, run_id: str, state: dict) -> None:
        rows = reviews_mod.read_csv(Path(state["csv"]))
        cleaned = reviews_mod.in_window(reviews_mod.clean_rows(rows), self.today, self.window_days)
        if not cleaned:
            raise RunError("no usable reviews in the window")
        reviews_mod.load_reviews(self.db, run_id, cleaned)
        state["review_count"] = len(cleaned)

    def _step_themes(self, run_id: str, state: dict) -> None:
        found = themes_mod.discover_themes(self.client, self._reviews(run_id))
        state["themes"] = [t.model_dump() for t in found]

    def _step_label(self, run_id: str, state: dict) -> None:
        defs = [themes_mod.ThemeDef(**t) for t in state["themes"]]
        state["labels"] = themes_mod.label_reviews(self.client, defs, self._reviews(run_id))

    def _step_rank(self, run_id: str, state: dict) -> None:
        self.db.execute("DELETE FROM review_labels WHERE run_id = ?", (run_id,))     # safe to repeat
        self.db.execute("DELETE FROM themes WHERE run_id = ?", (run_id,))
        defs = [themes_mod.ThemeDef(**t) for t in state["themes"]]
        top = themes_mod.save_themes(self.db, run_id, defs, state["labels"])
        if not top:
            raise RunError("no review was labelled with a theme")
        state["top"] = top

    def _step_confusion(self, run_id: str, state: dict) -> None:
        by_id = {r.review_id: r for r in self._reviews(run_id)}
        found = themes_mod.find_confusion(self.client, self.db, run_id, state["top"], by_id)
        state["confusion"] = found.model_dump() if found else None

    def _step_explainer(self, run_id: str, state: dict) -> None:
        explainer_mod.retire_stale(self.db, self.index)
        state["explainer"] = None
        if not state["confusion"]:
            return
        confusion = themes_mod.Confusion(**state["confusion"])
        result = explainer_mod.build_explainer(self.client, self.tools, confusion)
        if result is None:
            return                                   # insufficient official evidence: the pulse says so
        eid = explainer_mod.save_explainer(self.db, run_id, result, self.tools)
        state["explainer"] = {"id": eid, "title": result.title,
                              "text": explainer_mod.render_explainer(result, self.tools)}

    def _step_pulse(self, run_id: str, state: dict) -> None:
        exp = state["explainer"]
        line = (f"Explainer: \"{exp['title']}\" drafted from official sources, awaiting approval."
                if exp else pulse_mod.EXPLAINER_MISSING)
        window = tuple(self.db.execute("SELECT window_start, window_end FROM weekly_runs WHERE run_id = ?",
                                       (run_id,)).fetchone())
        reviews = self._reviews(run_id)
        repeated = pulse_mod.repeated_questions(self.db, self.today)
        text, quotes = pulse_mod.build_pulse(self.client, self.db, run_id, window, len(reviews), state["top"],
                                             {r.review_id: r for r in reviews}, line, repeated)
        self.db.execute("DELETE FROM claims WHERE owner_type = 'pulse' AND owner_id IN"
                        " (SELECT pulse_id FROM pulses WHERE run_id = ?)", (run_id,))
        self.db.execute("DELETE FROM pulses WHERE run_id = ?", (run_id,))
        state["pulse_id"] = pulse_mod.save_pulse(self.db, run_id, text, quotes, state["top"], repeated)
        state["pulse_text"] = text

    def _step_queue(self, run_id: str, state: dict) -> None:
        window_end = self.today.isoformat()
        doc = self.settings.google_doc_id
        body = state["pulse_text"] + (("\n\n" + state["explainer"]["text"]) if state["explainer"] else "")
        mail = json.dumps({"to": self.settings.email_recipients,
                           "subject": f"Weekly product pulse {window_end}", "body": body}, sort_keys=True)
        items = [("doc_append_pulse", doc, state["pulse_text"])]
        if state["explainer"]:
            items.append(("doc_append_explainer", doc, state["explainer"]["text"]))
        items.append(("gmail_draft", ",".join(self.settings.email_recipients), mail))
        for kind, target, payload in items:         # all start pending; each needs its own approval
            self.db.execute("INSERT OR IGNORE INTO actions (action_id, run_id, type, target, payload, payload_hash,"
                            " status, created_at) VALUES (?,?,?,?,?,?,'pending',?)",
                            (uuid.uuid4().hex, run_id, kind, target, payload, payload_hash(payload), _now()))
        self.db.commit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the weekly loop.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--csv", type=Path, help="a reviews CSV to use")
    group.add_argument("--fetch", action="store_true", help="fetch from Google Play (opt-in)")
    group.add_argument("--resume", metavar="RUN_ID")
    parser.add_argument("--window-days", type=int, default=reviews_mod.WINDOW_DAYS)
    args = parser.parse_args(argv)

    from app.agents.llm import build_client
    from app.config import load_settings
    from app.db.app_db import open_app_db
    from app.indexing.embed import FastEmbedder

    settings = load_settings()
    runner = WeeklyRun(open_app_db(settings.app_db), KnowledgeIndex(settings.knowledge_db, FastEmbedder()),
                       build_client(settings), settings,
                       fetcher=reviews_mod.play_fetcher() if args.fetch else None, window_days=args.window_days)
    result = runner.resume(args.resume) if args.resume else runner.start(args.csv)
    print(f"run {result.run_id}: {result.status}" + (f" (failed at {result.failed_step})" if result.failed_step else ""))
    return 0 if result.status == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
