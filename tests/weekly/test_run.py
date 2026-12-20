import json

import pytest

from app.agents.llm import InvalidOutput
from app.agents.models import Verdict
from app.agents.tools import Tools
from app.guardrails import checks
from app.weekly import explainer as E
from app.weekly import pulse as P
from app.weekly import reviews as R
from app.weekly import themes as T
from app.db.payloads import payload_hash
from app.weekly.run import STEPS, WeeklyRun
from tests.fakes.model import FakeModel
from tests.weekly.conftest import (CONFUSION, EXPLAINER_TURN, GOOD_EXPLAINER, PLANTED, THEMES, TODAY, full_script,
                                   label_by_keyword, pick_three)


def runner(db, index, settings, script, **kw):
    model = FakeModel(script)
    return WeeklyRun(db, index, model, settings, today=TODAY, **kw), model


# ---- themes -----------------------------------------------------------------
def loaded(db, n=12):
    db.execute("INSERT INTO weekly_runs (run_id, started_at, status) VALUES ('run1','t','running')")
    rows = [dict(reviewId=f"r{i}", content=f"Review number {i} about KYC and payment", score="3", at="2026-12-10")
            for i in range(n)]
    reviews = R.clean_rows(rows)
    R.load_reviews(db, "run1", reviews)
    return reviews


def test_at_most_five_themes():
    too_many = {"themes": [{"name": f"t{i}", "description": "d"} for i in range(6)]}
    with pytest.raises(InvalidOutput):
        T.discover_themes(FakeModel({"themes": [too_many, too_many]}), [])


def test_unknown_review_id_from_the_labeller_is_rejected(db):
    reviews = loaded(db)
    bad = T.LabelBatch(labels=[T.LabelItem(review_id="invented", theme=0)])
    with pytest.raises(InvalidOutput):
        T.label_reviews(FakeModel({"labeller": [bad]}), THEMES.themes, reviews)


def test_a_skipped_review_is_asked_again_then_left_unlabelled(db):
    reviews = loaded(db, 3)
    first = T.LabelBatch(labels=[T.LabelItem(review_id=r.review_id, theme=0) for r in reviews[:2]])
    again = T.LabelBatch(labels=[])
    labels = T.label_reviews(FakeModel({"labeller": [first, again]}), THEMES.themes, reviews)
    assert [labels[r.review_id] for r in reviews] == [0, 0, -1]


def test_counts_and_ranks_equal_the_labelled_rows(db):
    reviews = loaded(db, 9)
    labels = {r.review_id: (0 if i < 5 else 1 if i < 8 else -1) for i, r in enumerate(reviews)}
    top = T.save_themes(db, "run1", THEMES.themes, labels)
    assert [(t["name"], t["count"], t["rank"]) for t in top] == [("KYC delays", 5, 1), ("Payment failures", 3, 2)]
    for t in top:
        assert t["count"] == len(T.theme_review_ids(db, "run1", t["theme_id"]))
    assert db.execute("SELECT COUNT(*) FROM review_labels WHERE theme_id IS NULL").fetchone() == (1,)


def test_confusion_with_unknown_review_ids_is_rejected(db):
    reviews = loaded(db, 6)
    labels = {r.review_id: 0 for r in reviews}
    top = T.save_themes(db, "run1", THEMES.themes, labels)
    bad = CONFUSION.model_copy(update={"review_ids": ["invented"]})
    with pytest.raises(InvalidOutput):
        T.find_confusion(FakeModel({"confusion": [bad, bad]}), db, "run1", top, {r.review_id: r for r in reviews})


# ---- pulse ------------------------------------------------------------------
def pulse_setup(db):
    reviews = loaded(db, 9)
    labels = {r.review_id: i % 3 for i, r in enumerate(reviews)}
    top = T.save_themes(db, "run1", THEMES.themes, labels)
    return top, {r.review_id: r for r in reviews}


def test_quotes_are_copied_from_the_database_by_id(db):
    top, by_id = pulse_setup(db)
    text, quotes = P.build_pulse(FakeModel({"pulse": [pick_three]}), db, "run1", ("2026-11-30", "2026-12-14"), 9,
                                 top, by_id, P.EXPLAINER_MISSING)
    assert len(quotes) == 3
    for q in quotes:
        stored = db.execute("SELECT redacted_text FROM reviews WHERE review_id=?", (q.review_id,)).fetchone()[0]
        assert f'- "{stored}"' in text
    assert checks.words(text) <= 250 and "Explainer: none this week" in text


def test_pulse_with_an_unknown_review_id_is_regenerated_once_then_fails(db):
    top, by_id = pulse_setup(db)
    bad = P.PulseDraft(theme_notes=["a", "b", "c"], quote_review_ids=["x", "y", "z"], actions=["a", "b", "c"])
    model = FakeModel({"pulse": [bad, bad]})
    with pytest.raises(InvalidOutput):
        P.build_pulse(model, db, "run1", ("a", "b"), 9, top, by_id, "line")
    assert model.roles == ["pulse", "pulse"] and "distinct ids" in model.calls[1]["messages"]


def test_pulse_over_the_word_cap_is_regenerated_once_then_fails(db, monkeypatch):
    top, by_id = pulse_setup(db)
    monkeypatch.setattr(checks, "PULSE_WORDS", 40)       # a cap the pulse cannot meet
    model = FakeModel({"pulse": [pick_three, pick_three]})
    with pytest.raises(InvalidOutput):
        P.build_pulse(model, db, "run1", ("2026-11-30", "2026-12-14"), 9, top, by_id, "line")
    assert model.roles == ["pulse", "pulse"] and "words, limit 40" in model.calls[1]["messages"]


# ---- explainer --------------------------------------------------------------
def explainer_for(script):
    return script


def test_explainer_has_two_official_links_and_cites_each_bullet(index):
    tools = Tools(index)
    model = FakeModel({"explainer": [EXPLAINER_TURN, GOOD_EXPLAINER], "reviewer": [Verdict(passed=True)]})
    result = E.build_explainer(model, tools, CONFUSION)
    assert result and len(result.links) == 2 and len(result.bullets) <= 6
    text = E.render_explainer(result, tools)
    assert "[1]" in text and "[2]" in text and "Last updated from sources: 2026-12-10" in text


def test_explainer_citing_one_source_is_revised_then_dropped(index):
    one = GOOD_EXPLAINER.model_copy(update={"bullets": [GOOD_EXPLAINER.bullets[0]]})
    model = FakeModel({"explainer": [EXPLAINER_TURN, one, one]})
    assert E.build_explainer(model, Tools(index), CONFUSION) is None


def test_explainer_with_an_invented_quote_fails(index):
    bad_bullet = GOOD_EXPLAINER.bullets[1].model_copy(update={"quote": "exit load is always zero for everyone"})
    bad = GOOD_EXPLAINER.model_copy(update={"bullets": [GOOD_EXPLAINER.bullets[0], bad_bullet]})
    model = FakeModel({"explainer": [EXPLAINER_TURN, bad, bad]})
    assert E.build_explainer(model, Tools(index), CONFUSION) is None


def test_explainer_number_not_in_quote_fails(index):
    b = GOOD_EXPLAINER.bullets[1].model_copy(update={"text": "Proceeds arrive within 5 working days."})
    bad = GOOD_EXPLAINER.model_copy(update={"bullets": [GOOD_EXPLAINER.bullets[0], b]})
    assert E.build_explainer(FakeModel({"explainer": [EXPLAINER_TURN, bad, bad]}), Tools(index), CONFUSION) is None


def test_insufficient_evidence_gives_no_explainer(index):
    model = FakeModel({"explainer": [[("search_documents", {"query": "zzz qqq", "isin": ""})],
                                     E.ExplainerDraft(status="insufficient")]})
    assert E.build_explainer(model, Tools(index), CONFUSION) is None


def test_model_review_failure_drops_the_explainer_after_one_revision(index):
    fail = Verdict(passed=False, flags=["advice"], reason="sounds like advice")
    model = FakeModel({"explainer": [EXPLAINER_TURN, GOOD_EXPLAINER, GOOD_EXPLAINER], "reviewer": [fail, fail]})
    assert E.build_explainer(model, Tools(index), CONFUSION) is None
    assert "sounds like advice" in model.calls[-2]["messages"]


def test_more_than_six_bullets_is_not_a_valid_output():
    with pytest.raises(Exception):
        E.ExplainerDraft(status="answered", bullets=[GOOD_EXPLAINER.bullets[0]] * 7)


# ---- the whole run ----------------------------------------------------------
def test_fixed_csv_runs_unattended_and_ends_in_pending_actions(db, index, settings, csv_path):
    r, model = runner(db, index, settings, full_script())
    result = r.start(csv_path)
    assert result.status == "completed", db.execute("SELECT note, failed_step FROM weekly_runs").fetchall()
    types = dict(db.execute("SELECT type, status FROM actions").fetchall())
    assert types == {"doc_append_pulse": "pending", "doc_append_explainer": "pending", "gmail_draft": "pending"}
    pulse = db.execute("SELECT text, word_count FROM pulses").fetchone()
    assert pulse[1] <= 250 and checks.words(pulse[0]) == pulse[1]
    assert db.execute("SELECT COUNT(*) FROM review_labels").fetchone() == (12,)    # the old review is outside the window
    top = db.execute("SELECT name, review_count, rank FROM themes WHERE rank IS NOT NULL ORDER BY rank").fetchall()
    assert top == [("KYC delays", 4, 1), ("Payment failures", 3, 2), ("Statements", 2, 3)]
    status, = db.execute("SELECT status FROM explainers").fetchone()
    assert status == "pending" and db.execute("SELECT COUNT(*) FROM claims WHERE owner_type='explainer'").fetchone() == (2,)
    run = db.execute("SELECT status, finished_at FROM weekly_runs").fetchone()
    assert run[0] == "completed" and run[1]


def test_actions_hash_their_payload_and_target_the_configured_doc(db, index, settings, csv_path):
    runner(db, index, settings, full_script())[0].start(csv_path)
    for kind, target, payload, h in db.execute("SELECT type, target, payload, payload_hash FROM actions"):
        assert h == payload_hash(payload)
        assert target == ("team@example.com" if kind == "gmail_draft" else "DOC123")
    mail = json.loads(db.execute("SELECT payload FROM actions WHERE type='gmail_draft'").fetchone()[0])
    assert mail["to"] == ["team@example.com"] and "Weekly product pulse" in mail["subject"]


def test_pulse_quotes_trace_to_review_ids(db, index, settings, csv_path):
    runner(db, index, settings, full_script())[0].start(csv_path)
    claims = db.execute("SELECT review_id, evidence FROM claims WHERE owner_type='pulse' AND review_id IS NOT NULL").fetchall()
    assert len(claims) == 3
    pulse = db.execute("SELECT text FROM pulses").fetchone()[0]
    for rid, quote in claims:
        assert db.execute("SELECT redacted_text FROM reviews WHERE review_id=?", (rid,)).fetchone()[0] == quote
        assert f'"{quote}"' in pulse


def test_planted_pii_never_reaches_the_model_or_the_database(db, index, settings, csv_path):
    r, model = runner(db, index, settings, full_script())
    r.start(csv_path)
    assert all(PLANTED not in c["messages"] for c in model.calls)
    dump = json.dumps([db.execute(f"SELECT * FROM {t}").fetchall() for t in
                       ("reviews", "pulses", "actions", "claims", "themes", "explainers", "weekly_runs")])
    assert PLANTED not in dump and "Real Person Name" not in dump
    assert "Real Person Name" not in "".join(c["messages"] for c in model.calls)


def test_insufficient_official_evidence_means_no_explainer_and_the_pulse_says_so(db, index, settings, csv_path):
    script = full_script(explainer=[[("search_documents", {"query": "zzz", "isin": ""})], E.ExplainerDraft(status="insufficient")])
    result = runner(db, index, settings, script)[0].start(csv_path)
    assert result.status == "completed" and result.explainer_id is None
    assert db.execute("SELECT COUNT(*) FROM explainers").fetchone() == (0,)
    assert "none this week" in db.execute("SELECT text FROM pulses").fetchone()[0]
    assert {r[0] for r in db.execute("SELECT type FROM actions")} == {"doc_append_pulse", "gmail_draft"}


def test_failed_run_resumes_at_the_failed_step(db, index, settings, csv_path):
    script = full_script(pulse=[])                    # the pulse step has no scripted reply: it fails
    r, model = runner(db, index, settings, script)
    first = r.start(csv_path)
    assert (first.status, first.failed_step) == ("failed", "pulse")
    assert db.execute("SELECT status, failed_step FROM weekly_runs").fetchone() == ("failed", "pulse")
    assert db.execute("SELECT COUNT(*) FROM actions").fetchone() == (0,)
    calls_before = list(model.roles)
    model.script["pulse"] = [pick_three]
    second = r.resume(first.run_id)
    assert second.status == "completed" and len(second.action_ids) == 3
    new_calls = model.roles[len(calls_before):]
    assert new_calls == ["pulse"]                      # earlier steps were not repeated
    assert db.execute("SELECT COUNT(*) FROM pulses").fetchone() == (1,)


def test_resume_of_a_finished_run_changes_nothing(db, index, settings, csv_path):
    r, model = runner(db, index, settings, full_script())
    done = r.start(csv_path)
    n = len(model.calls)
    assert r.resume(done.run_id).status == "completed" and len(model.calls) == n
    assert db.execute("SELECT COUNT(*) FROM actions").fetchone() == (3,)


def test_no_review_source_fails_at_fetch(db, index, settings):
    result = runner(db, index, settings, {})[0].start()
    assert (result.status, result.failed_step) == ("failed", "fetch")


def test_fetcher_path_writes_a_redacted_csv_then_runs(db, index, settings, tmp_path):
    rows = [{"review_id": rid, "posted_on": day, "rating": s, "text": text, "app_version": "9"}
            for rid, day, s, text in __import__("tests.weekly.conftest", fromlist=["x"]).REVIEW_ROWS]
    r, model = runner(db, index, settings, full_script(), fetcher=lambda: rows, reviews_dir=tmp_path / "rv")
    assert r.start().status == "completed"
    saved = next((tmp_path / "rv").glob("reviews_*.csv")).read_text(encoding="utf-8")
    assert PLANTED not in saved and "Old review" not in saved


def test_steps_are_the_documented_pipeline():
    assert STEPS == ["fetch", "clean", "themes", "label", "rank", "confusion", "explainer", "pulse", "queue"]


def test_weekly_modules_do_not_import_agents_actions_or_send_mail():
    import pathlib, re
    for path in pathlib.Path("app/weekly").glob("*.py"):
        assert not re.search(r"(?m)^\s*(from|import)\s+app\.actions", path.read_text(encoding="utf-8")), path
