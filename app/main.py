"""Staff interface and application entry (tasks 5.5 to 5.11, 5.13).

    uvicorn app.main:create_default_app --factory

Staff views: queue, weekly pulse, sources, approvals, explainers. Every staff route needs the login cookie, and
every POST also needs the CSRF token, except that the workflow's bearer token may reload the index and start the
weekly run.
"""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.concurrency import run_in_threadpool

from app import queue_ops
from app.actions import executor as executor_mod
from app.actions import gate
from app.agents.tools import Tools
from app.auth import COOKIE, Auth, BadCsrf, NotLoggedIn
from app.chat.routes import make_router
from app.db import index_loader
from app.db.app_db import open_app_db
from app.deps import Deps
from app.weekly import explainer as explainer_mod

TEMPLATES = Path(__file__).resolve().parent / "templates"
STALE_HOURS = 36
MAX_QUESTION_CHARS = 500
CLAIM_LIMIT = 200
RUN_MESSAGES = {"started": "Weekly run started. Reload this page to see its progress.",
                "busy": "A weekly run is already in progress, so no new one was started."}


def _hours_old(stamp: str | None) -> float | None:
    if not stamp:
        return None
    try:
        then = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - then).total_seconds() / 3600


def create_app(deps: Deps) -> FastAPI:
    startup = open_app_db(deps.settings.app_db)                   # create the tables once
    explainer_mod.retire_stale(startup, deps.index)               # the index may have changed since last start
    startup.close()
    auth = Auth(deps.settings.staff_password, deps.settings.session_secret, deps.settings.workflow_token)
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    app = FastAPI(title="Groww support and product feedback loop", docs_url=None, redoc_url=None, openapi_url=None)

    def page(name: str, session: dict | None, status: int = 200, **ctx) -> HTMLResponse:
        html = env.get_template(name).render(csrf=session["csrf"] if session else "", **ctx)
        return HTMLResponse(html, status_code=status)

    def back(path: str) -> RedirectResponse:
        return RedirectResponse(path, status_code=303)

    @app.exception_handler(NotLoggedIn)
    async def _not_logged_in(request: Request, exc: NotLoggedIn):
        if request.method in ("GET", "HEAD"):
            return RedirectResponse("/login", status_code=303)
        return JSONResponse({"error": "login required"}, status_code=401)

    @app.exception_handler(BadCsrf)
    async def _bad_csrf(request: Request, exc: BadCsrf):
        return JSONResponse({"error": "bad CSRF token"}, status_code=403)

    @app.exception_handler(gate.GateError)
    async def _gate_error(request: Request, exc: gate.GateError):
        return JSONResponse({"error": str(exc)}, status_code=409)

    @app.exception_handler(queue_ops.QueueError)
    async def _queue_error(request: Request, exc: queue_ops.QueueError):
        return JSONResponse({"error": str(exc)}, status_code=409)

    # ---- login ------------------------------------------------------------
    @app.get("/login", response_class=HTMLResponse)
    def login_page():
        return page("login.html", None, error="", enabled=bool(deps.settings.staff_password))

    @app.post("/login")
    def login(request: Request, password: str = Form("")):
        client = request.client.host if request.client else "?"
        limited = auth.throttled(client)
        if not auth.check_password(client, password):
            return page("login.html", None, 429 if limited else 401,
                        error="Wrong password, or too many attempts.", enabled=bool(deps.settings.staff_password))
        value, _ = auth.issue()
        response = back("/queue")
        response.set_cookie(COOKIE, value, httponly=True, samesite="lax", secure=request.url.scheme == "https",
                            max_age=8 * 3600)
        return response

    @app.post("/logout")
    def logout(request: Request, csrf: str = Form("")):
        auth.staff_post(request, csrf)
        response = back("/login")
        response.delete_cookie(COOKIE)
        return response

    @app.get("/")
    def home(request: Request):
        auth.staff(request)
        return back("/queue")

    # ---- queue ------------------------------------------------------------
    def queue_rows(db: sqlite3.Connection, where: str, newest_first: bool = False) -> list[dict]:
        sql = ("SELECT q.question_id, q.redacted_text, q.received_at, q.status, q.intent, q.conversation_id,"
               " d.draft_id, d.version, d.kind, d.text, d.source_id, d.flags, d.routing_note"
               " FROM questions q JOIN drafts d ON d.question_id = q.question_id AND d.version ="
               " (SELECT MAX(version) FROM drafts WHERE question_id = q.question_id)"
               f" WHERE {where} ORDER BY q.received_at {'DESC' if newest_first else ''}, q.rowid"
               + (" DESC LIMIT 30" if newest_first else ""))
        keys = ("question_id", "text_in", "received_at", "status", "intent", "conversation_id", "draft_id",
                "version", "kind", "reply", "source_id", "flags", "note")
        rows = [dict(zip(keys, r)) for r in db.execute(sql)]
        for r in rows:
            r["flags"] = json.loads(r["flags"] or "[]")
            r["from_chat"] = bool(r["conversation_id"])
        return rows

    def render_queue(request: Request, status: int = 200, errors: dict | None = None, message: str = ""):
        session = auth.staff(request)
        db = deps.connect()
        try:
            waiting = queue_rows(db, "q.status IN ('drafted','flagged') AND d.kind IN ('answer','flagged')")
            handled = queue_rows(db, "NOT (q.status IN ('drafted','flagged') AND d.kind IN ('answer','flagged'))"
                                     " AND q.status != 'new'", newest_first=True)
        finally:
            db.close()
        return page("queue.html", session, status, waiting=waiting, handled=handled, errors=errors or {},
                    message=message)

    @app.get("/queue", response_class=HTMLResponse)
    def queue(request: Request):
        return render_queue(request)

    @app.post("/questions")
    def add_question(request: Request, text: str = Form(""), csrf: str = Form("")):
        auth.staff_post(request, csrf)
        if not text.strip() or len(text) > MAX_QUESTION_CHARS:
            return render_queue(request, 400, message=f"Enter a question of up to {MAX_QUESTION_CHARS} characters.")
        db = deps.connect()
        try:
            deps.coordinator(db).handle(text)             # staff questions have no chat
        finally:
            db.close()
        return back("/queue")

    def with_db(fn):
        db = deps.connect()
        try:
            return fn(db)
        finally:
            db.close()

    @app.post("/drafts/{draft_id}/approve")
    def approve_draft(request: Request, draft_id: str, csrf: str = Form("")):
        auth.staff_post(request, csrf)
        with_db(lambda db: queue_ops.approve(db, draft_id))
        return back("/queue")

    @app.post("/drafts/{draft_id}/reject")
    def reject_draft(request: Request, draft_id: str, csrf: str = Form("")):
        auth.staff_post(request, csrf)
        with_db(lambda db: queue_ops.reject(db, draft_id))
        return back("/queue")

    @app.post("/drafts/{draft_id}/edit")
    def edit_draft(request: Request, draft_id: str, body: str = Form(""), source_id: str = Form(""),
                   csrf: str = Form("")):
        auth.staff_post(request, csrf)
        problems = with_db(lambda db: queue_ops.edit(db, Tools(deps.index), draft_id, body, source_id))
        if problems:                                       # shown before the edit can be approved; nothing was saved
            return render_queue(request, 422, errors={draft_id: problems})
        return back("/queue")

    # ---- weekly pulse -----------------------------------------------------
    @app.get("/pulse", response_class=HTMLResponse)
    def pulse_view(request: Request, run: str = ""):
        session = auth.staff(request)
        db = deps.connect()
        try:
            runs = db.execute("SELECT run_id, started_at, status, failed_step, window_start, window_end, note"
                              " FROM weekly_runs ORDER BY started_at DESC LIMIT 8").fetchall()
            latest = db.execute("SELECT p.pulse_id, p.run_id, p.text, p.word_count, p.created_at FROM pulses p"
                                " ORDER BY p.created_at DESC LIMIT 1").fetchone()
            themes = []
            if latest:
                themes = db.execute("SELECT theme_id, name, review_count, rank FROM themes WHERE run_id = ?"
                                    " AND rank IS NOT NULL ORDER BY rank", (latest[1],)).fetchall()
        finally:
            db.close()
        return page("pulse.html", session, runs=runs, latest=latest, themes=themes, can_run=bool(deps.start_weekly),
                    message=RUN_MESSAGES.get(run, ""))

    @app.get("/pulse/themes/{theme_id}", response_class=HTMLResponse)
    def theme_view(request: Request, theme_id: str):
        session = auth.staff(request)
        db = deps.connect()
        try:
            theme = db.execute("SELECT name, description, review_count, run_id FROM themes WHERE theme_id = ?",
                               (theme_id,)).fetchone()
            if theme is None:
                raise HTTPException(404)
            reviews = db.execute("SELECT r.review_id, r.posted_on, r.rating, r.redacted_text FROM review_labels l"
                                 " JOIN reviews r USING (review_id) WHERE l.run_id = ? AND l.theme_id = ?"
                                 " ORDER BY r.posted_on DESC, r.review_id", (theme[3], theme_id)).fetchall()
        finally:
            db.close()
        return page("theme.html", session, theme=theme, reviews=reviews)

    @app.post("/runs/weekly")
    async def run_weekly(request: Request, csrf: str = Form("")):
        by_workflow = auth.is_workflow(request)
        if not by_workflow:
            auth.staff_post(request, csrf)
        if deps.start_weekly is None:
            return JSONResponse({"error": "the weekly run is not configured"}, status_code=503)

        def start():
            db = deps.connect()
            try:
                busy = db.execute("SELECT COUNT(*) FROM weekly_runs WHERE status='running'"
                                  " AND started_at > datetime('now','-2 hours')").fetchone()[0]
            finally:
                db.close()
            if busy:
                return False
            deps.start_weekly()
            return True

        started = await run_in_threadpool(start)
        if by_workflow:
            return JSONResponse({"status": "started" if started else "already running"},
                                status_code=202 if started else 409)
        return back(f"/pulse?run={'started' if started else 'busy'}")

    # ---- index reload -----------------------------------------------------
    @app.post("/admin/index/reload")
    async def reload_index(request: Request, csrf: str = Form("")):
        if not auth.is_workflow(request):
            auth.staff_post(request, csrf)
        if not deps.settings.index_source:
            return JSONResponse({"error": "INDEX_SOURCE is not set"}, status_code=503)
        result = await run_in_threadpool(index_loader.refresh, deps)
        status = {"reloaded": 200, "unchanged": 200, "busy": 409, "rejected": 422, "failed": 502}[result.status]
        return JSONResponse({"status": result.status, "note": result.note}, status_code=status)

    # ---- sources ----------------------------------------------------------
    @app.get("/sources", response_class=HTMLResponse)
    def sources_view(request: Request, owner: str = "", source_id: str = ""):
        session = auth.staff(request)
        db = deps.connect()
        try:
            sql = ("SELECT c.claim_id, c.owner_type, c.owner_id, c.text, c.source_id, c.review_id, c.evidence"
                   " FROM claims c WHERE 1=1")
            args: list = []
            if owner in ("draft", "pulse", "explainer"):
                sql += " AND c.owner_type = ?"
                args.append(owner)
            if source_id:
                sql += " AND c.source_id = ?"
                args.append(source_id)
            total = db.execute(f"SELECT COUNT(*) FROM ({sql})", args).fetchone()[0]
            claims = []
            for r in db.execute(sql + f" ORDER BY c.rowid DESC LIMIT {CLAIM_LIMIT}", args):
                url, checked = "", ""
                if r[4]:
                    found = deps.index.db.execute("SELECT url, fetched_on FROM sources WHERE source_id = ?",
                                                  (r[4],)).fetchone()
                    url, checked = found if found else ("", "")
                claims.append({"owner": r[1], "text": r[3], "source_id": r[4], "review_id": r[5], "evidence": r[6],
                               "url": url, "checked": checked})
            refresh = db.execute("SELECT started_at, status, note FROM refresh_runs ORDER BY started_at DESC,"
                                 " rowid DESC LIMIT 1").fetchone()
        finally:
            db.close()
        meta = dict(deps.index.db.execute("SELECT key, value FROM meta"))
        age = _hours_old(meta.get("built_at"))
        try:
            report = json.loads(meta.get("report", "{}"))
        except ValueError:
            report = {}
        return page("sources.html", session, claims=claims, meta=meta, report=report, age=age,
                    stale=age is None or age > STALE_HOURS, stale_hours=STALE_HOURS, owner=owner,
                    source_id=source_id, total=total, refresh=refresh)

    # ---- approvals --------------------------------------------------------
    @app.get("/approvals", response_class=HTMLResponse)
    def approvals_view(request: Request, message: str = ""):
        return render_approvals(request, 200, message)

    def render_approvals(request: Request, status: int = 200, message: str = ""):
        session = auth.staff(request)
        db = deps.connect()
        try:
            rows = db.execute("SELECT action_id, run_id, type, target, payload, payload_hash, status, approved_by, approved_at,"
                              " result, created_at FROM actions ORDER BY CASE status WHEN 'pending' THEN 0 "
                              "WHEN 'failed' THEN 1 WHEN 'approved' THEN 2 WHEN 'executing' THEN 3 ELSE 4 END,"
                              " created_at DESC").fetchall()
        finally:
            db.close()
        keys = ("action_id", "run_id", "type", "target", "payload", "payload_hash", "status", "approved_by", "approved_at",
                "result", "created_at")
        return page("approvals.html", session, status, actions=[dict(zip(keys, r)) for r in rows],
                    message=message, can_run=deps.mcp is not None)

    def run_action(action_id: str, step) -> executor_mod.ExecResult | None:
        db = deps.connect()
        try:
            step(db)
            return executor_mod.Executor(db, deps.mcp).execute(action_id) if deps.mcp is not None else None
        finally:
            db.close()

    @app.post("/actions/{action_id}/approve")
    def approve_action(request: Request, action_id: str, payload_hash: str = Form(""), csrf: str = Form("")):
        session = auth.staff_post(request, csrf)
        if deps.mcp is None:
            return render_approvals(request, 503, "No MCP server is configured, so nothing was approved.")
        def approve(db: sqlite3.Connection) -> None:
            action = gate.get(db, action_id)
            explainer = None
            if action["type"] == "doc_append_explainer":         # read it first: refuse rather than half approve
                explainer = explainer_mod.parse_approved(db, deps.index, action["run_id"], action["payload"])
            gate.approve(db, action_id, session["user"], payload_hash)
            if explainer:
                explainer_mod.activate(db, deps.index, explainer)

        try:                                                     # this action only, and only what was shown
            run_action(action_id, approve)
        except (gate.GateError, explainer_mod.ActivationError) as exc:
            return render_approvals(request, 409, f"Not approved: {exc}.")
        return back("/approvals")

    @app.post("/actions/{action_id}/reject")
    def reject_action(request: Request, action_id: str, csrf: str = Form("")):
        session = auth.staff_post(request, csrf)
        def reject(db: sqlite3.Connection) -> None:
            action = gate.reject(db, action_id, session["user"])
            if action["type"] == "doc_append_explainer":         # a rejected explainer is never reused
                db.execute("UPDATE explainers SET status='retired' WHERE run_id=?", (action["run_id"],))
                db.commit()

        with_db(reject)
        return back("/approvals")

    @app.post("/actions/{action_id}/retry")
    def retry_action(request: Request, action_id: str, csrf: str = Form("")):
        session = auth.staff_post(request, csrf)
        if deps.mcp is None:
            return render_approvals(request, 503, "No MCP server is configured.")
        run_action(action_id, lambda db: gate.retry(db, action_id, session["user"]))
        return back("/approvals")

    @app.post("/actions/{action_id}/edit")
    def edit_action(request: Request, action_id: str, payload: str = Form(""), csrf: str = Form("")):
        session = auth.staff_post(request, csrf)
        text = payload.replace("\r\n", "\n")                    # browsers send textarea line breaks as CRLF
        def change(db: sqlite3.Connection) -> list[str]:
            found = gate.edit(db, action_id, text, session["user"])
            action = gate.get(db, action_id)
            if not found and action["type"] == "doc_append_explainer":   # changed text needs approval again
                db.execute("UPDATE explainers SET status='pending' WHERE run_id=? AND status='active'",
                           (action["run_id"],))
                db.commit()
            return found

        problems = with_db(change)
        if problems:
            return render_approvals(request, 422, "Not saved: " + "; ".join(problems))
        return back("/approvals")

    # ---- explainers -------------------------------------------------------
    def render_explainers(request: Request, code: int = 200, message: str = ""):
        session = auth.staff(request)
        db = deps.connect()
        try:
            explainer_mod.retire_stale(db, deps.index)
            rows = db.execute("SELECT explainer_id, topic, topic_keys, bullets, links, status, created_at"
                              " FROM explainers ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'pending' THEN 1"
                              " ELSE 2 END, created_at DESC").fetchall()
            items = []
            for eid, topic, keys, bullets, links, status, created in rows:
                used = db.execute("SELECT q.question_id, q.redacted_text FROM drafts d JOIN questions q USING"
                                  " (question_id) WHERE d.routing_note LIKE ? ORDER BY q.received_at DESC LIMIT 10",
                                  (f"%{eid}%",)).fetchall()
                items.append({"id": eid, "topic": topic, "topic_keys": json.loads(keys), "bullets": json.loads(bullets),
                              "links": json.loads(links), "status": status, "created": created, "used": used})
        finally:
            db.close()
        return page("explainers.html", session, code, items=items, message=message)

    @app.get("/explainers", response_class=HTMLResponse)
    def explainers_view(request: Request):
        return render_explainers(request)

    @app.post("/explainers/{explainer_id}/approve")
    def approve_explainer(request: Request, explainer_id: str, csrf: str = Form("")):
        """Approve for replies only. Nothing is written to Google; the Doc action stays on the approval screen."""
        auth.staff_post(request, csrf)

        def approve(db: sqlite3.Connection) -> None:
            row = db.execute("SELECT a.run_id, a.payload FROM explainers e JOIN actions a ON a.run_id = e.run_id"
                             " AND a.type = 'doc_append_explainer' WHERE e.explainer_id = ?"
                             " AND e.status = 'pending'", (explainer_id,)).fetchone()
            if row is None:
                raise explainer_mod.ActivationError("there is no pending explainer with that id")
            explainer_mod.activate(db, deps.index, explainer_mod.parse_approved(db, deps.index, row[0], row[1]))

        try:
            with_db(approve)
        except explainer_mod.ActivationError as exc:
            return render_explainers(request, 409, f"Not approved: {exc}.")
        return back("/explainers")

    @app.post("/explainers/{explainer_id}/retire")
    def retire_explainer(request: Request, explainer_id: str, csrf: str = Form("")):
        auth.staff_post(request, csrf)

        def retire(db):
            done = db.execute("UPDATE explainers SET status='retired' WHERE explainer_id=? AND status IN"
                              " ('active','pending')", (explainer_id,)).rowcount
            db.commit()
            return done
        if not with_db(retire):
            raise HTTPException(404, "no such explainer, or it is already retired")
        return back("/explainers")

    app.include_router(make_router(deps))
    return app


def create_default_app() -> FastAPI:
    """Real dependencies, from the environment. Run with: uvicorn app.main:create_default_app --factory"""
    from app.actions.mcp_client import McpClient
    from app.agents.llm import build_client
    from app.agents.retrieval import KnowledgeIndex
    from app.config import load_settings
    from app.indexing.embed import FastEmbedder

    settings = load_settings()
    index = KnowledgeIndex(settings.knowledge_db, FastEmbedder())
    client = build_client(settings)
    mcp = McpClient(settings.mcp_server_url, settings.mcp_auth_token) if settings.mcp_server_url else None

    deps = Deps(settings, index, client, mcp)

    def start_weekly() -> None:
        import threading

        from app.weekly.run import WeeklyRun
        csvs = sorted((settings.data_dir / "reviews").glob("*.csv"), key=lambda p: p.stat().st_mtime)

        def work() -> None:
            db = open_app_db(settings.app_db)          # a connection belongs to the thread that uses it
            try:
                WeeklyRun(db, deps.index, client, settings).start(csvs[-1] if csvs else None)
            finally:
                db.close()
        threading.Thread(target=work, daemon=True).start()

    deps.start_weekly = start_weekly
    return create_app(deps)
