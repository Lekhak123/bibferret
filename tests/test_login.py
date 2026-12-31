import pytest

pytest.importorskip("itsdangerous")
from starlette.applications import Starlette  # noqa: E402
from starlette.responses import PlainTextResponse  # noqa: E402
from starlette.routing import Route, WebSocketRoute  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from bibferret.login import COOKIE, TRIES_PER_ADDRESS, Login, in_group, signing_key  # noqa: E402

ORIGIN = {"origin": "https://bib.example"}
HTML = {"accept": "text/html"}


async def page(request):
    return PlainTextResponse("secret")


async def socket(ws):
    await ws.accept()
    await ws.send_text("secret")
    await ws.close()


def client(url="https://bib.example", member=lambda u, g: True, **more):
    app = Starlette(routes=[Route("/{p:path}", page, methods=["GET", "POST", "PUT"]), WebSocketRoute("/ws", socket)])
    app = Login(app, "k" * 64, check=lambda u, p, s: (u, p) == ("ann", "right"), member=member, **more)
    return TestClient(app, base_url=url, follow_redirects=False)


def log_in(c, password="right", headers=ORIGIN):
    return c.post("/login", data={"username": "ann", "password": password}, headers=headers)


def test_nothing_without_login():
    c = client()
    assert c.get("/", headers=HTML).headers["location"] == "/login"
    assert c.get("/static/x.js").status_code == 401 and c.put("/upload", headers=ORIGIN).status_code == 401
    assert c.get("/health").text == "ok"
    with pytest.raises(WebSocketDisconnect), c.websocket_connect("wss://bib.example/ws", headers=ORIGIN):
        pass


def test_login_and_logout():
    c = client()
    assert log_in(c, "wrong").status_code == 401 and COOKIE not in c.cookies
    r = log_in(c)
    assert r.status_code == 303 and all(x in r.headers["set-cookie"] for x in ("HttpOnly", "Secure", "SameSite=lax"))
    assert c.get("/").text == "secret"
    with c.websocket_connect("wss://bib.example/ws", headers=ORIGIN) as ws:
        assert ws.receive_text() == "secret"
    c.post("/logout", headers=ORIGIN)
    assert c.get("/").status_code == 401


def test_other_sites_are_refused():
    c = client()
    assert log_in(c, headers={"origin": "https://evil.example"}).status_code == 403 and log_in(c, headers={}).status_code == 403
    log_in(c)
    with pytest.raises(WebSocketDisconnect), c.websocket_connect("wss://bib.example/ws", headers={"origin": "https://evil.example"}):
        pass


def test_forged_cookie_and_plain_http():
    c = client()
    c.cookies.set(COOKIE, "ann.abc.def")
    assert c.get("/").status_code == 401
    assert "HTTPS" in client("http://bib.example").get("/login").text


def test_too_many_tries():
    c = client()
    for _ in range(TRIES_PER_ADDRESS):
        assert log_in(c, "wrong").status_code == 401
    assert log_in(c).status_code == 429


def test_account_must_stay_a_member():
    c = client(member=lambda u, g: False)
    assert log_in(c).status_code == 401
    assert not in_group("root", None) and not in_group("no-such-user", None)


def test_base_path():
    c = client(base="/bib")
    assert c.get("/bib/", headers=HTML).headers["location"] == "/bib/login" and "/bib/login" in c.get("/bib/login").text


def test_key_is_private_and_stable(tmp_path):
    k = signing_key(tmp_path / "k")
    assert signing_key(tmp_path / "k") == k and (tmp_path / "k").stat().st_mode & 0o777 == 0o600
