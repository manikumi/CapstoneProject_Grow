"""Index reload (task 7.7) and app.db backup (task 7.9)."""
import shutil
import sqlite3
from dataclasses import replace

import httpx
import pytest

from app.db import backup as backup_mod
from app.db import index_loader
from app.db.app_db import open_app_db
from app.db.index_loader import DownloadError
from tests.web.conftest import WORKFLOW, Env, index  # noqa: F401  (index is a fixture)


@pytest.fixture
def env(index, tmp_path):
    e = Env(index, tmp_path)
    e.settings = replace(e.settings, knowledge_db=tmp_path / "knowledge.db", index_source="github:owner/private",
                         index_token="t")
    e.deps.settings = e.settings
    return e


def publish(env, tmp_path, built_at, sql=()):
    """A copy of the live index with another build time, as if the workflow had published it."""
    path = tmp_path / "published.db"
    shutil.copy(env.settings.knowledge_db, path)
    db = sqlite3.connect(path)
    db.execute("UPDATE meta SET value=? WHERE key='built_at'", (built_at,))
    for statement in sql:
        db.execute(statement)
    db.commit()
    db.close()
    return lambda source, token, dest: shutil.copy(path, dest)


def runs(env):
    db = env.db()
    try:
        return db.execute("SELECT status, fetched, failed, note FROM refresh_runs ORDER BY rowid").fetchall()
    finally:
        db.close()


def test_a_newer_index_is_switched_to_and_recorded(env, tmp_path):
    old = env.deps.index
    result = index_loader.refresh(env.deps, publish(env, tmp_path, "2999-01-01T00:00:00+00:00"))
    assert result.status == "reloaded"
    assert env.deps.index is not old and env.deps.index.meta["built_at"].startswith("2999")
    assert old.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]      # running requests keep working
    assert env.settings.knowledge_db.with_name("knowledge.db.previous").is_file()
    assert not env.settings.knowledge_db.with_name("knowledge.db.new").exists()
    status, fetched, failed, _ = runs(env)[0]
    assert status == "reloaded" and fetched > 0 and failed == 0


@pytest.mark.parametrize("built_at, sql, status", [
    ("2000-01-01T00:00:00+00:00", (), "rejected"),                                          # older
    ("2999-01-01T00:00:00+00:00", ("DELETE FROM chunks",), "rejected"),                     # broken build
    ("2999-01-01T00:00:00+00:00", ("UPDATE meta SET value='x' WHERE key='model_name'",), "rejected"),
])
def test_a_bad_index_leaves_the_current_one(env, tmp_path, built_at, sql, status):
    old, before = env.deps.index, env.settings.knowledge_db.read_bytes()
    assert index_loader.refresh(env.deps, publish(env, tmp_path, built_at, sql)).status == status
    assert env.deps.index is old and env.settings.knowledge_db.read_bytes() == before
    assert runs(env)[0][0] == status


def test_the_same_build_is_left_alone(env, tmp_path):
    built = env.deps.index.meta["built_at"]
    assert index_loader.refresh(env.deps, publish(env, tmp_path, built)).status == "unchanged"


def test_a_file_that_is_not_a_database_is_rejected(env):
    result = index_loader.refresh(env.deps, lambda s, t, dest: dest.write_bytes(b"<html>nope</html>"))
    assert result.status == "rejected"


def test_a_failed_download_is_recorded(env):
    def fail(source, token, dest):
        raise DownloadError("download returned 404")
    assert index_loader.refresh(env.deps, fail).status == "failed"
    assert runs(env) == [("failed", None, None, "download returned 404")]


def test_the_newest_release_is_downloaded_and_the_token_stays_with_github(tmp_path):
    seen = []

    def handle(request):
        seen.append((request.url.host, request.headers.get("authorization")))
        if request.url.path.endswith("/releases"):
            return httpx.Response(200, json=[
                {"tag_name": f"index-2026-12-{day}", "assets": [{"name": "knowledge.db",
                 "url": f"https://api.github.com/asset/{day}"}]} for day in ("18", "19")])
        if request.url.host == "api.github.com":
            assert request.url.path == "/asset/19"
            return httpx.Response(302, headers={"location": "https://files.example.com/signed"})
        return httpx.Response(200, content=b"data")

    dest = tmp_path / "out"
    index_loader.download("github:owner/private", "secret", dest, httpx.MockTransport(handle))
    assert dest.read_bytes() == b"data"
    assert seen[-1] == ("files.example.com", None) and seen[0][1] == "Bearer secret"


@pytest.mark.parametrize("source", ["http://example.com/knowledge.db", "file:///etc/passwd", ""])
def test_only_github_or_https_sources(tmp_path, source):
    with pytest.raises(DownloadError):
        index_loader.download(source, "", tmp_path / "out")


def test_reload_route_accepts_only_the_workflow_token_or_staff(env, tmp_path, monkeypatch):
    fetch = publish(env, tmp_path, "2999-01-01T00:00:00+00:00")
    monkeypatch.setattr(index_loader.refresh, "__defaults__", (fetch,))
    anonymous = env.client()
    assert anonymous.post("/admin/index/reload").status_code == 401
    assert anonymous.post("/admin/index/reload", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert env.investor().post("/admin/index/reload").status_code == 401
    staff, csrf = env.staff()
    assert staff.post("/admin/index/reload").status_code == 403                 # no CSRF token
    done = anonymous.post("/admin/index/reload", headers={"Authorization": f"Bearer {WORKFLOW}"})
    assert done.status_code == 200 and done.json()["status"] == "reloaded"
    assert "Latest index reload: reloaded" in staff.get("/sources").text


def test_reload_is_off_without_a_source(env):
    env.deps.settings = replace(env.settings, index_source="")
    response = env.client().post("/admin/index/reload", headers={"Authorization": f"Bearer {WORKFLOW}"})
    assert response.status_code == 503


def test_backup_copies_the_data_and_keeps_the_newest(tmp_path):
    path = tmp_path / "app.db"
    db = open_app_db(path)
    db.execute("INSERT INTO weekly_runs (run_id, started_at, status) VALUES ('r1', 'now', 'completed')")
    db.commit()
    made = [backup_mod.backup(path, tmp_path / "backups", keep=2) for _ in range(3)]
    db.close()
    assert sorted((tmp_path / "backups").iterdir()) == sorted(made[1:])
    copy = sqlite3.connect(made[-1])
    assert copy.execute("SELECT run_id FROM weekly_runs").fetchone() == ("r1",)
    copy.close()


def test_backup_needs_an_existing_database(tmp_path):
    with pytest.raises(FileNotFoundError):
        backup_mod.backup(tmp_path / "missing.db", tmp_path / "backups")
