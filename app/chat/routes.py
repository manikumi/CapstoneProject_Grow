"""Chat routes (tasks 5.13 to 5.16): GET /chat, POST /chat/access, POST /chat/messages, GET /chat/messages.

They call the same coordinator as the staff queue. They can reach no staff action: they use a different cookie,
read only through `visible_messages`, and import nothing from the staff views.
"""
import hmac
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.chat import limits, sessions
from app.chat.limits import ACCESS_ATTEMPTS, RateLimiter
from app.deps import Deps
from app.guardrails import templates

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
BUSY = "We are answering a lot of questions today. Please try again tomorrow."
NOTICE = ("Facts only, no investment advice. Please don't share personal details such as PAN, Aadhaar, phone, "
          "account numbers, OTPs or email.")


async def _json(request: Request):
    try:
        return await request.json()
    except ValueError:
        return None


def make_router(deps: Deps, limiter: RateLimiter | None = None) -> APIRouter:
    router = APIRouter()
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    rate = limiter or RateLimiter()
    access_rate = RateLimiter(ACCESS_ATTEMPTS)
    code = deps.settings.investor_access_code

    def open_conversation(db, request: Request) -> str | None:
        return sessions.Sessions(db).lookup(request.cookies.get(sessions.COOKIE))

    @router.get("/chat", response_class=HTMLResponse)
    def page(request: Request):
        db = deps.connect()
        try:
            ok = open_conversation(db, request) is not None
        finally:
            db.close()
        return HTMLResponse(env.get_template("chat.html").render(
            notice=NOTICE, enabled=bool(code), logged_in=ok))

    @router.post("/chat/access")
    async def access(request: Request):
        client = request.client.host if request.client else "?"
        if not code:
            return JSONResponse({"error": "The chat is not available yet."}, status_code=503)
        if not request.headers.get("content-type", "").startswith("application/json"):
            return JSONResponse({"error": "JSON only"}, status_code=415)
        if access_rate.count(client) >= ACCESS_ATTEMPTS:
            return JSONResponse({"error": "Too many attempts. Wait a minute."}, status_code=429)
        body = await _json(request)
        given = str(body.get("code", "")) if isinstance(body, dict) else ""
        if not hmac.compare_digest(given.encode(), code.encode()):
            access_rate.allow(client)
            return JSONResponse({"error": "That code is not right."}, status_code=403)
        db = deps.connect()
        try:
            sess = sessions.Sessions(db)
            sess.purge_expired()
            token, _ = sess.create()
        finally:
            db.close()
        response = JSONResponse({"ok": True})
        response.set_cookie(sessions.COOKIE, token, max_age=sessions.EXPIRY_DAYS * 86400, httponly=True,
                            samesite="lax", secure=request.url.scheme == "https")
        return response

    @router.get("/chat/messages")
    def messages(request: Request):
        db = deps.connect()
        try:
            cid = open_conversation(db, request)
            if cid is None:
                return JSONResponse({"error": "no conversation"}, status_code=401)
            return {"messages": sessions.visible_messages(db, cid)}
        finally:
            db.close()

    @router.post("/chat/messages")
    async def send(request: Request):
        # JSON only: a cross-site form post cannot send this content type without a preflight
        if not request.headers.get("content-type", "").startswith("application/json"):
            return JSONResponse({"error": "JSON only"}, status_code=415)
        body = await _json(request)
        raw = body.get("text") if isinstance(body, dict) else None
        raw = raw if isinstance(raw, str) else ""
        if not raw.strip():
            return JSONResponse({"error": "Please type a question."}, status_code=400)
        if limits.too_long(raw):
            return JSONResponse({"error": f"Please keep it under {limits.MAX_CHARS} characters."}, status_code=413)
        def work():
            db = deps.connect()
            try:
                sess = sessions.Sessions(db)
                cid = sess.lookup(request.cookies.get(sessions.COOKIE))
                if cid is None:
                    return JSONResponse({"error": "no conversation"}, status_code=401)
                if not rate.allow(cid):
                    return JSONResponse({"error": "Too many messages. Please wait a moment."}, status_code=429)
                if limits.daily_cap_reached(db, raw):
                    return JSONResponse({"error": BUSY}, status_code=503)
                last = sess.last_scheme_name(cid, deps.index.db)
                outcome = deps.coordinator(db).handle(raw, conversation_id=cid, last_scheme=last)   # raw stays in memory
                sess.follow_scheme(cid, outcome.scheme_isin, outcome.mentions, last)
                if outcome.status == "drafted" and outcome.kind == "answer":   # passed review: send it now
                    sessions.mark_answered(db, outcome.question_id)
                return {"messages": sessions.visible_messages(db, cid)}
            finally:
                db.close()

        return await run_in_threadpool(work)

    return router
