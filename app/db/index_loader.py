"""Download a newly published knowledge.db, check it and switch to it (task 7.7).

The source is set by the owner in INDEX_SOURCE, never by the caller: either `github:owner/repo` (the newest
`index-*` release of that repository) or an https URL of the file. Keep it private: the index holds scraped content.
A download that fails or does not pass the checks leaves the current index in place. Each attempt is recorded in
`refresh_runs`.
"""
import json
import logging
import os
import shutil
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.agents.retrieval import KnowledgeIndex
from app.indexing import checks
from app.weekly import explainer as explainer_mod

log = logging.getLogger("refresh")
MAX_BYTES = 500 * 1024 * 1024
TIMEOUT = 60                       # seconds for each network read
_lock = threading.Lock()           # one process, so one reload at a time


class DownloadError(RuntimeError):
    """The message is safe to store and return: it never holds a URL or token."""


@dataclass
class RefreshResult:
    status: str                    # reloaded | unchanged | rejected | failed | busy
    note: str = ""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _newest_asset(client: httpx.Client, repo: str, headers: dict) -> str:
    response = client.get(f"https://api.github.com/repos/{repo}/releases", params={"per_page": 30},
                          headers={**headers, "Accept": "application/vnd.github+json"})
    if response.status_code != 200:
        raise DownloadError(f"listing releases returned {response.status_code}")
    releases = [r for r in response.json() if r["tag_name"].startswith("index-") and not r.get("draft")]
    for release in sorted(releases, key=lambda r: r["tag_name"], reverse=True):
        for asset in release.get("assets", []):
            if asset["name"] == "knowledge.db":
                return asset["url"]
    raise DownloadError("no index release with a knowledge.db")


def download(source: str, token: str, dest: Path, transport: httpx.BaseTransport | None = None) -> None:
    """Write the published index to `dest`. httpx drops the token when GitHub redirects to its file host."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True, transport=transport) as client:
            if source.startswith("github:"):
                url = _newest_asset(client, source.removeprefix("github:"), headers)
                headers["Accept"] = "application/octet-stream"
            elif source.startswith("https://"):
                url = source
            else:
                raise DownloadError("INDEX_SOURCE must be github:owner/repo or an https URL")
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code != 200:
                    raise DownloadError(f"download returned {response.status_code}")
                size = 0
                with open(dest, "wb") as fh:
                    for block in response.iter_bytes(1 << 20):
                        size += len(block)
                        if size > MAX_BYTES:
                            raise DownloadError("the file is too large")
                        fh.write(block)
    except httpx.HTTPError as exc:
        raise DownloadError(f"download failed: {type(exc).__name__}") from None


def _meta(path: Path) -> dict:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return dict(db.execute("SELECT key, value FROM meta"))
    finally:
        db.close()


def _counts(meta: dict) -> tuple[int | None, int | None]:
    """(sources fetched, sources that could not be) from the build report."""
    try:
        report = json.loads(meta.get("report", "{}"))
        carried, skipped = report.get("carried_sources", 0), len(report.get("skipped_documents", []))
        return report["sources"] - carried, carried + skipped
    except (ValueError, KeyError, TypeError):
        return None, None


def _switch(deps, new_file: Path) -> tuple[RefreshResult, tuple]:
    current = deps.settings.knowledge_db
    old = deps.index
    try:
        meta = _meta(new_file)
        built = meta.get("built_at", "")
        if built == old.meta.get("built_at"):
            return RefreshResult("unchanged", "the published index is the one in use"), _counts(meta)
        if built < old.meta.get("built_at", ""):
            return RefreshResult("rejected", "the published index is older than the one in use"), _counts(meta)
        issues = checks.problems(new_file, previous=current)
        if issues:
            return RefreshResult("rejected", "; ".join(issues)), _counts(meta)
        new = KnowledgeIndex(new_file, old.embedder, threshold=old.threshold)    # refuses another embedding model
    except (sqlite3.Error, RuntimeError, ValueError) as exc:
        return RefreshResult("rejected", f"not a usable index: {type(exc).__name__}"), (None, None)
    new.explainer_threshold = old.explainer_threshold
    shutil.copy2(current, current.with_name(current.name + ".previous"))         # for rollback
    os.replace(new_file, current)
    deps.index = new          # requests already running keep the old object, which is all in memory
    return RefreshResult("reloaded", f"index built {built}"), _counts(meta)


def refresh(deps, fetch=download) -> RefreshResult:
    if not _lock.acquire(blocking=False):
        return RefreshResult("busy", "a reload is already running")
    try:
        run_id, db = uuid.uuid4().hex, deps.connect()
        try:
            db.execute("INSERT INTO refresh_runs (run_id, started_at, status) VALUES (?,?,'running')",
                       (run_id, _now()))
            db.commit()
            current = deps.settings.knowledge_db
            new_file = current.with_name(current.name + ".new")
            counts: tuple = (None, None)
            try:
                fetch(deps.settings.index_source, deps.settings.index_token, new_file)
                result, counts = _switch(deps, new_file)
            except DownloadError as exc:
                result = RefreshResult("failed", str(exc))
            except Exception as exc:                        # record it; the current index stays
                log.error("refresh %s failed: %s", run_id, type(exc).__name__)
                result = RefreshResult("failed", type(exc).__name__)
            finally:
                new_file.unlink(missing_ok=True)
            db.execute("UPDATE refresh_runs SET finished_at=?, fetched=?, failed=?, status=?, note=? WHERE run_id=?",
                       (_now(), *counts, result.status, result.note, run_id))
            db.commit()
            if result.status == "reloaded":
                explainer_mod.retire_stale(db, deps.index)  # a changed source retires its explainers
            log.info("refresh %s: %s", run_id, result.status)
            return result
        finally:
            db.close()
    finally:
        _lock.release()
