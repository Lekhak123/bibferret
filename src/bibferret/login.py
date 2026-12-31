"""Optional login with the accounts of the server (PAM). It stands in front of every page, file and websocket."""

import grp
import html
import logging
import os
import pwd
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from itsdangerous import BadSignature, TimestampSigner
from starlette.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection, Request
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse

log = logging.getLogger("bibferret.login")
COOKIE, HOURS, WINDOW = "bibferret_session", 12, 15 * 60
TRIES_PER_ADDRESS, TRIES_PER_USER = 10, 20
PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>bibferret</title><style>body{{font:16px system-ui;max-width:20rem;margin:15vh auto;padding:0 1rem}}
input,button{{font:inherit;width:100%;box-sizing:border-box;padding:.5rem;margin:.3rem 0 1rem}}</style>
<h1>bibferret</h1><p role="alert">{message}</p><form method="post" action="{action}">
<label>User name<input name="username" autocomplete="username" required autofocus></label>
<label>Password<input name="password" type="password" autocomplete="current-password" required></label>
<button>Log in</button></form><p>Use your account on this server.</p></html>"""

LOGOUT = """<!doctype html><html lang="en"><meta charset="utf-8"><title>bibferret</title>
<form method="post" action="{action}"><button>Log out</button></form></html>"""


def signing_key(path):
    """Random key that survives a restart. Only the service can read it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    for _ in range(20):  # another worker may be writing it
        if len(key := path.read_text().strip()) >= 64:
            return key
        time.sleep(0.1)
    raise ValueError(f"{path} is damaged. Delete it, and everybody logs in again.")


def pam_check(username, password, service):
    import pamela

    try:
        pamela.authenticate(username, password, service=service)
        pamela.check_account(username, service=service)  # expired or locked accounts
        return True
    except pamela.PAMError:
        return False


def in_group(username, group):
    """The account still exists and, if a group is set, belongs to it. Never root."""
    try:
        user = pwd.getpwnam(username)
        return user.pw_uid != 0 and (not group or grp.getgrnam(group).gr_gid in os.getgrouplist(username, user.pw_gid))
    except KeyError:
        return False


class Login:
    """ASGI middleware."""

    def __init__(self, app, key, group=None, service="login", base="", insecure=False, check=pam_check, member=in_group):
        self.app, self.signer = app, TimestampSigner(key, salt="bibferret-login")
        self.group, self.service, self.base, self.insecure = group, service, base.rstrip("/"), insecure
        self.check, self.member = check, member
        self.failed, self.known = defaultdict(deque), {}

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        c, http = HTTPConnection(scope), scope["type"] == "http"
        path = scope["path"].removeprefix(self.base) if self.base else scope["path"]
        if http and path == "/health":
            return await PlainTextResponse("ok")(scope, receive, send)
        if not self.insecure and scope["scheme"] not in ("https", "wss"):
            return await self._refuse(scope, receive, send, "Login needs HTTPS. Open the https:// address.")
        if (not http or scope["method"] not in ("GET", "HEAD")) and not self._same_origin(c):
            return await self._refuse(scope, receive, send, "Request from another site.")
        if http and path == "/login":
            answer = await self._post(Request(scope, receive)) if scope["method"] == "POST" else self._login()
            return await answer(scope, receive, send)
        user = await self._user(c.cookies.get(COOKIE))
        if http and path == "/logout" and scope["method"] == "POST":
            answer = RedirectResponse(self.base + "/login", 303)
            answer.delete_cookie(COOKIE, path=self.base or "/")
            return await answer(scope, receive, send)
        if http and path == "/logout":
            return await HTMLResponse(LOGOUT.format(action=html.escape(self.base + "/logout")))(scope, receive, send)
        if user:
            return await self.app(scope, receive, send)
        if http and scope["method"] == "GET" and "text/html" in c.headers.get("accept", ""):
            return await RedirectResponse(self.base + "/login", 303)(scope, receive, send)
        await self._refuse(scope, receive, send, "Log in first.", 401)

    @staticmethod
    async def _refuse(scope, receive, send, text, status=403):
        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008})
        await PlainTextResponse(text, status)(scope, receive, send)

    @staticmethod
    def _same_origin(c):
        return urlsplit(c.headers.get("origin", "")).netloc.lower() == c.headers.get("host", "-").lower()

    async def _user(self, cookie):
        try:
            user = self.signer.unsign(cookie or "", max_age=HOURS * 3600).decode()
        except BadSignature:  # also too old
            return None
        until, ok = self.known.get(user, (0, False))
        if until < time.monotonic():  # a removed account loses access within five minutes
            ok = await run_in_threadpool(self.member, user, self.group)
            self.known[user] = time.monotonic() + 300, ok
        return user if ok else None

    def _login(self, message="", status=200):
        page = PAGE.format(message=html.escape(message), action=html.escape(self.base + "/login"))
        return HTMLResponse(page, status, {"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"})

    def _blocked(self, key, limit):
        times = self.failed[key]
        while times and times[0] < time.monotonic() - WINDOW:
            times.popleft()
        if not times:
            del self.failed[key]
        return len(times) >= limit

    async def _post(self, request):
        body = b""
        async for part in request.stream():
            body += part
            if len(body) > 4096:
                return self._login("Too long.", 413)
        form = parse_qs(body.decode(errors="replace"))
        user, password = form.get("username", [""])[0].strip(), form.get("password", [""])[0]
        address = request.client.host if request.client else "?"
        if self._blocked(("address", address), TRIES_PER_ADDRESS) or self._blocked(("user", user), TRIES_PER_USER):
            log.warning("login blocked for %r from %s", user, address)
            return self._login("Too many tries. Wait 15 minutes.", 429)
        for key in (("address", address), ("user", user)):  # counted before the check, so parallel tries count too
            self.failed[key].append(time.monotonic())
        ok = bool(user and password and "\0" not in user + password) and await run_in_threadpool(self.check, user, password, self.service) and await run_in_threadpool(self.member, user, self.group)
        if not ok:
            log.warning("login failed for %r from %s", user, address)
            return self._login("Wrong user name or password, or no access.", 401)
        self.failed.pop(("address", address), None)
        self.failed.pop(("user", user), None)
        log.info("login of %r from %s", user, address)
        answer = RedirectResponse(self.base + "/", 303)
        answer.set_cookie(COOKIE, self.signer.sign(user).decode(), max_age=HOURS * 3600, path=self.base or "/", secure=not self.insecure, httponly=True, samesite="lax")
        return answer
