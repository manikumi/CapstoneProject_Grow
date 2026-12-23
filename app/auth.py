"""Anonymous signed session cookie and CSRF protection (task 5.5). No extra dependency.

There is no password: every visitor is issued a session on arrival. The cookie holds {user, csrf, exp} signed with HMAC-SHA256 and is HttpOnly and SameSite=Lax. Every state-changing
staff request must also carry the session's CSRF token (a hidden form field). The chat uses a different cookie
that never grants staff access.
"""
import base64
import hashlib
import hmac
import json
import secrets
import time

from fastapi import Request

COOKIE = "staff_session"
SESSION_SECONDS = 8 * 3600


class BadCsrf(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Auth:
    def __init__(self, session_secret: str, workflow_token: str = ""):
        self.secret = (session_secret or secrets.token_hex(32)).encode()     # random per start when unset
        self.workflow_token = workflow_token

    # ---- cookie ---------------------------------------------------------
    def _sign(self, body: str) -> str:
        return _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())

    def issue(self, user: str = "staff") -> tuple[str, dict]:
        session = {"user": user, "csrf": secrets.token_urlsafe(24), "exp": int(time.time()) + SESSION_SECONDS}
        body = _b64(json.dumps(session).encode())
        return f"{body}.{self._sign(body)}", session

    def read(self, cookie: str | None) -> dict | None:
        if not cookie or "." not in cookie:
            return None
        body, _, sig = cookie.partition(".")
        if not hmac.compare_digest(sig.encode(), self._sign(body).encode()):
            return None
        try:
            session = json.loads(_unb64(body))
        except ValueError:
            return None
        return session if session.get("exp", 0) > time.time() else None

    # ---- request checks -------------------------------------------------
    def staff(self, request: Request) -> dict:
        return request.state.session            # set by the middleware, which issues one when there is none

    def staff_post(self, request: Request, csrf: str) -> dict:
        session = self.staff(request)
        if not csrf or not hmac.compare_digest(csrf.encode(), session["csrf"].encode()):
            raise BadCsrf()
        return session

    def is_workflow(self, request: Request) -> bool:
        header = request.headers.get("authorization", "")
        return bool(self.workflow_token) and hmac.compare_digest(
            hashlib.sha256(header.encode()).digest(),
            hashlib.sha256(f"Bearer {self.workflow_token}".encode()).digest())
