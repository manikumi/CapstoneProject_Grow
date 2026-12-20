import yaml

from app.config import ROOT

WORKFLOW = ROOT / ".github" / "workflows" / "daily-refresh.yml"


def load():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_job_has_timeout_and_is_manual_until_scheduled():
    flow = load()
    assert flow["jobs"]["refresh"]["timeout-minutes"] == 180
    triggers = flow.get(True, flow.get("on"))  # YAML reads "on" as True
    assert "schedule" not in triggers and "workflow_dispatch" in triggers


def test_publish_step_is_gated_and_keeps_seven():
    steps = {s.get("name", ""): s for s in load()["jobs"]["refresh"]["steps"]}
    publish = steps["6. Publish"]
    assert publish["if"] == "env.PUBLISH == 'true'"
    assert ".[7:]" in publish["run"]


def test_build_runs_after_scrape_and_checks():
    names = [s.get("name", "") for s in load()["jobs"]["refresh"]["steps"]]
    assert names.index("3. Scrape") < names.index("3b. Coverage checks against the previous build") < names.index("4 and 5. Build and check the index") < names.index("6. Publish")


def test_app_is_called_only_after_the_refresh_and_weekly_survives_a_failure():
    jobs = load()["jobs"]
    notify = jobs["notify"]
    steps = {s["name"]: s for s in notify["steps"]}
    assert notify["needs"] == "refresh" and notify["if"] == "${{ !cancelled() }}"
    assert steps["7. Reload the index"]["if"] == "needs.refresh.outputs.published == 'true'"
    assert "!cancelled()" in steps["8. Start the weekly run"]["if"]
    assert notify["permissions"] == {} and set(notify["env"]) == {"APP_URL", "APP_TRIGGER_TOKEN"}
