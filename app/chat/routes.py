"""Chat routes (tasks 5.13 to 5.16): GET / (home with the two entrances), GET /chat (investor chat), POST /chat/new, POST /chat/messages, GET /chat/messages.
No access code: a conversation starts when the visitor first opens the page.

They call the same coordinator as the staff queue. They can reach no staff action: they use a different cookie,
read only through `visible_messages`, and import nothing from the staff views.
"""
import json
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.chat import limits, sessions
from app.chat.limits import RateLimiter
from app.deps import Deps
from app.guardrails import templates

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
BUSY = "We are answering a lot of questions today. Please try again tomorrow."
NOTICE = ("Facts only, no investment advice. Please don't share personal details such as PAN, Aadhaar, phone, "
          "account numbers, OTPs or email.")


SUGGESTIONS = ["What is the expense ratio of HDFC Mid Cap Fund?",
               "What is the exit load for a large cap fund?",
               "How do I download my capital gains statement?",
               "What is the minimum SIP amount for an ELSS fund?"]


async def _json(request: Request):
    try:
        return await request.json()
    except ValueError:
        return None


def make_router(deps: Deps, limiter: RateLimiter | None = None) -> APIRouter:
    router = APIRouter()
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    rate = limiter or RateLimiter()

    def start_conversation(db, response, request: Request) -> str:
        sess = sessions.Sessions(db)
        sess.purge_expired()
        token, cid = sess.create()
        response.set_cookie(sessions.COOKIE, token, max_age=sessions.EXPIRY_DAYS * 86400, httponly=True,
                            samesite="lax", secure=request.url.scheme == "https")
        return cid

    def open_conversation(db, request: Request) -> str | None:
        return sessions.Sessions(db).lookup(request.cookies.get(sessions.COOKIE))

    @router.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return HTMLResponse(env.get_template("home.html").render(csrf=request.state.session["csrf"], active="home"))

    @router.get("/chat", response_class=HTMLResponse)
    def page(request: Request):
        return HTMLResponse(env.get_template("chat.html").render(
            notice=NOTICE, csrf=request.state.session["csrf"], active="chat", suggestions=SUGGESTIONS))

    @router.post("/chat/new")
    async def new_chat(request: Request):
        if not request.headers.get("content-type", "").startswith("application/json"):
            return JSONResponse({"error": "JSON only"}, status_code=415)
        response = JSONResponse({"messages": []})
        db = deps.connect()
        try:
            start_conversation(db, response, request)
        finally:
            db.close()
        return response

    @router.get("/chat/messages")
    def messages(request: Request):
        db = deps.connect()
        try:
            cid = open_conversation(db, request)
            if cid is None:                                  # first visit: nothing to show yet
                return {"messages": []}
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
                created = None
                if cid is None:                              # the first message starts the conversation
                    created = JSONResponse({})
                    cid = start_conversation(db, created, request)
                if not rate.allow(cid):
                    return JSONResponse({"error": "Too many messages. Please wait a moment."}, status_code=429)
                if limits.daily_cap_reached(db, raw):
                    return JSONResponse({"error": BUSY}, status_code=503)
                last = sess.last_scheme_name(cid, deps.index.db)
                outcome = deps.coordinator(db).handle(raw, conversation_id=cid, last_scheme=last)   # raw stays in memory
                sess.follow_scheme(cid, outcome.scheme_isin, outcome.mentions, last)
                if outcome.status == "drafted" and outcome.kind == "answer":   # passed review: send it now
                    sessions.mark_answered(db, outcome.question_id)
                data = {"messages": sessions.visible_messages(db, cid)}
                if created is None:
                    return data
                created.body = json.dumps(data).encode()
                created.headers["content-length"] = str(len(created.body))
                return created
            finally:
                db.close()

        return await run_in_threadpool(work)

    return router
