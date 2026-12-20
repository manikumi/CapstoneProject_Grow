"""The two demonstrations of the link between the loops (task 6.6, architecture section 10).

    python -m evals.demo_loop                        scripted model and a tiny index: free, no network
    python -m evals.demo_loop --real --csv FILE      the real model and knowledge.db (costs model calls)

1. Run the weekly loop, approve the explainer, ask a matching question: the routing note names the explainer.
2. Ask that question five times in all, run the weekly loop again: the pulse lists it as repeated.

Both go through the same web routes the staff pages use, on a temporary app.db, so your data is not touched.
Nothing is written to Google: the explainer is approved "for replies" on the Explainers view.
"""
import argparse
import csv
import json
import re
import sys
import tempfile
from dataclasses import replace
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app.db.app_db import open_app_db
from app.deps import Deps
from app.main import create_app
from app.weekly.run import WeeklyRun

PASSWORD = "demo-password"
TIMES = 5


class DemoFailed(Exception):
    pass


def demonstrate(deps: Deps, csv_path: Path, script=lambda step: None, say=print) -> dict:
    """`script(step)` queues model replies before each step when the model is a fake."""
    deps.settings = replace(deps.settings, staff_password=PASSWORD)
    web = TestClient(create_app(deps), follow_redirects=False)
    web.post("/login", data={"password": PASSWORD})
    csrf = re.search(r'name="csrf" value="([^"]+)"', web.get("/queue").text).group(1)

    def query(sql: str, *args) -> list[tuple]:
        db = deps.connect()
        try:
            return db.execute(sql, args).fetchall()
        finally:
            db.close()

    def post(path: str, **data) -> None:
        response = web.post(path, data={"csrf": csrf, **data})
        if response.status_code != 303:
            raise DemoFailed(f"POST {path} returned {response.status_code}")

    def weekly() -> str:
        script("weekly")
        db = open_app_db(deps.settings.app_db)
        try:
            result = WeeklyRun(db, deps.index, deps.client, deps.settings).start(csv_path)
        finally:
            db.close()
        if result.status != "completed":
            raise DemoFailed(f"the weekly run failed at {result.failed_step}")
        return result.run_id

    say("Demonstration 1: an approved explainer is reused in a reply")
    run_id = weekly()
    found = query("SELECT explainer_id FROM explainers WHERE run_id = ?", run_id)
    if not found:
        raise DemoFailed("this run produced no explainer (official evidence was insufficient)")
    explainer_id = found[0][0]
    post(f"/explainers/{explainer_id}/approve")
    say(f"  weekly run finished; explainer {explainer_id} approved for replies")
    state = json.loads(query("SELECT state_json FROM weekly_runs WHERE run_id = ?", run_id)[0][0])
    question = state["confusion"]["question"]

    def ask() -> tuple[str, str, str]:
        script("question")
        post("/questions", text=question)
        return query("SELECT d.draft_id, d.routing_note, d.kind FROM drafts d JOIN questions q USING (question_id)"
                     " ORDER BY q.rowid DESC, d.version DESC LIMIT 1")[0]

    draft_id, note, kind = ask()
    say(f"  asked: {question}")
    say(f"  routing note: {note}")
    if explainer_id not in note or kind != "answer":
        raise DemoFailed("the reply was not built from the explainer")
    post(f"/drafts/{draft_id}/approve")

    say("Demonstration 2: a repeated question reaches the pulse")
    for _ in range(TIMES - 1):
        ask()
    say(f"  the same question has now been asked {TIMES} times")
    second = weekly()
    pulse = query("SELECT text FROM pulses WHERE run_id = ?", second)[0][0]
    if "Repeated questions" not in pulse or f"asked {TIMES} times" not in pulse:
        raise DemoFailed("the repeated question is not in the pulse")
    say("\n".join("  | " + line for line in pulse.splitlines()))
    return {"explainer_id": explainer_id, "routing_note": note, "pulse": pulse}


def _fake(tmp: Path):
    """A tiny index, sample reviews and scripted replies, shared with the tests."""
    from app.agents.models import RouteDecision, Verdict
    from app.agents.retrieval import KnowledgeIndex
    from app.config import Settings
    from app.indexing import build
    from app.indexing.embed import FakeEmbedder
    from tests.fakes.model import FakeModel
    from tests.indexing.helpers import make_inputs, scheme
    from tests.weekly.conftest import DOCS, REVIEW_ROWS, TODAY, full_script

    processed, sources = make_inputs(tmp, schemes=[scheme()], helps=[], docs=DOCS)
    embedder = FakeEmbedder()
    build.build(processed, sources, tmp / "knowledge.db", embedder)
    index = KnowledgeIndex(tmp / "knowledge.db", embedder, threshold=0.3)
    index.explainer_threshold = 0.3                       # bag-of-words vectors score lower than the real model
    shift = date.today() - TODAY                          # keep the sample reviews inside this week's window
    csv_path = tmp / "reviews.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["reviewId", "content", "score", "at"])
        for rid, day, score, text in REVIEW_ROWS:
            writer.writerow([rid, text, score, f"{date.fromisoformat(day) + shift} 10:00:00"])
    model = FakeModel({})

    def script(step: str) -> None:
        replies = full_script() if step == "weekly" else {
            "orchestrator": [RouteDecision(intent="concept", route="rag")], "reviewer": [Verdict(passed=True)]}
        for role, items in replies.items():
            model.script.setdefault(role, []).extend(items)

    settings = Settings(data_dir=tmp, app_db=tmp / "app.db", google_doc_id="DEMO-DOC",
                        email_recipients=["team@example.com"])
    return Deps(settings, index, model), csv_path, script


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show the two links between the loops.")
    parser.add_argument("--real", action="store_true", help="use the real model and knowledge.db")
    parser.add_argument("--csv", type=Path, help="reviews CSV for --real, dated within the last weeks")
    args = parser.parse_args(argv)
    if args.real and not args.csv:
        parser.error("--real needs --csv")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        tmp = Path(folder)
        if args.real:
            from app.agents.llm import build_client
            from app.agents.retrieval import KnowledgeIndex
            from app.config import load_settings
            from app.indexing.embed import FastEmbedder

            settings = replace(load_settings(), app_db=tmp / "app.db")
            deps = Deps(settings, KnowledgeIndex(settings.knowledge_db, FastEmbedder()),
                        build_client(settings))
            csv_path, script = args.csv, lambda step: None
        else:
            deps, csv_path, script = _fake(tmp)
        try:
            demonstrate(deps, csv_path, script)
        except DemoFailed as exc:
            print(f"DEMONSTRATION FAILED: {exc}")
            return 1
        finally:
            deps.index.close()
    print("Both demonstrations worked.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
