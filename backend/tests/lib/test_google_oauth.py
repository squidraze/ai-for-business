"""Shared Google OAuth helpers (app/lib/google_oauth.py), tested without any integration."""

import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest

from app.config import settings
from app.lib import google_oauth as go
from app.lib.google_oauth import GoogleOAuthError
from tests.integrations.google_sheets.conftest import _fast_ssl  # noqa: F401  (autouse: one shared SSL context)


def kind_of(exc_info) -> str:
    return exc_info.value.kind


# --------------------------------------------------------------------------- config


def test_is_configured(monkeypatch):
    assert go.is_configured() is True
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    assert go.is_configured() is False
    with pytest.raises(GoogleOAuthError) as e:
        go.require_config()
    assert kind_of(e) == "not_configured"


def test_not_configured_when_secret_missing(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "")
    with pytest.raises(GoogleOAuthError) as e:
        go.auth_url(["openid"], "http://x/cb", "s")
    assert kind_of(e) == "not_configured"


def test_redirect_uri(monkeypatch):
    assert go.redirect_uri("/cb") == "http://testserver/cb"
    monkeypatch.setattr(settings, "BACKEND_PUBLIC_URL", "https://api.example.uz/")
    assert go.redirect_uri("/api/v1/x") == "https://api.example.uz/api/v1/x"
    monkeypatch.setattr(settings, "BACKEND_PUBLIC_URL", "")
    assert go.redirect_uri("/cb") == "http://localhost:8000/cb"


# --------------------------------------------------------------------------- state


def test_state_round_trip():
    state = go.make_state(42, "p")
    assert go.read_state(state, "p") == 42
    payload = jwt.decode(state, settings.JWT_SECRET, algorithms=["HS256"])
    assert payload["exp"] - payload["iat"] == int(go.STATE_TTL.total_seconds())


def test_state_wrong_purpose():
    with pytest.raises(GoogleOAuthError) as e:
        go.read_state(go.make_state(1, "gmail"), "sheets")
    assert kind_of(e) == "invalid_state"


def test_state_expired():
    past = datetime.now(timezone.utc) - timedelta(minutes=20)
    state = jwt.encode({"sub": "1", "purpose": "p", "iat": past, "exp": past + go.STATE_TTL},
                       settings.JWT_SECRET, algorithm="HS256")
    with pytest.raises(GoogleOAuthError) as e:
        go.read_state(state, "p")
    assert kind_of(e) == "state_expired"


@pytest.mark.parametrize("state", [
    "", "garbage", jwt.encode({"sub": "1", "purpose": "p"}, "another-secret-of-enough-length!!", algorithm="HS256"),
])
def test_state_invalid(state):
    with pytest.raises(GoogleOAuthError) as e:
        go.read_state(state, "p")
    assert kind_of(e) == "invalid_state"


def test_state_alg_none_rejected():
    unsigned = jwt.encode({"sub": "1", "purpose": "p"}, None, algorithm="none")
    with pytest.raises(GoogleOAuthError) as e:
        go.read_state(unsigned, "p")
    assert kind_of(e) == "invalid_state"


# --------------------------------------------------------------------------- auth url


def test_auth_url_params():
    url = go.auth_url(["openid", "email", "https://www.googleapis.com/auth/spreadsheets"], "http://x/cb", "st&ate")
    u = urlparse(url)
    assert f"{u.scheme}://{u.netloc}{u.path}" == go.AUTH_URL
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert q == {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": "http://x/cb",
        "response_type": "code",
        "scope": "openid email https://www.googleapis.com/auth/spreadsheets",
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": "st&ate",
    }


def test_granted_scopes():
    assert go.granted_scopes({"scope": "a  b c"}) == {"a", "b", "c"}
    assert go.granted_scopes({"scope": None}) == set()
    assert go.granted_scopes({}) == set()


# --------------------------------------------------------------------------- error_text


@pytest.mark.parametrize(("resp", "text"), [
    (httpx.Response(403, json={"error": {"code": 403, "message": "No access"}}), "No access"),
    (httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED"}}), "PERMISSION_DENIED"),
    (httpx.Response(403, json={"error": {}}), "403"),
    (httpx.Response(400, json={"error": "invalid_grant", "error_description": "Token expired"}), "Token expired"),
    (httpx.Response(400, json={"error": "invalid_grant"}), "invalid_grant"),
    (httpx.Response(400, json=["x"]), "400"),
    (httpx.Response(502, text="Bad gateway"), "Bad gateway"),
    (httpx.Response(502, text=""), "HTTP 502"),
])
def test_error_text(resp, text):
    assert go.error_text(resp) == text


def test_error_text_long_body_clipped():
    assert len(go.error_text(httpx.Response(500, text="x" * 1000))) == 200


# --------------------------------------------------------------------------- token endpoint


async def test_exchange_code(respx_mock):
    route = respx_mock.post(go.TOKEN_URL).mock(return_value=httpx.Response(200, json={
        "access_token": "a", "refresh_token": "r", "expires_in": 100, "scope": "openid", "token_type": "Bearer",
        "id_token": "ignored"}))
    before = int(time.time())
    tok = await go.exchange_code("code-1", "http://x/cb")
    assert tok["access_token"] == "a" and tok["refresh_token"] == "r" and tok["scope"] == "openid"
    assert tok["token_type"] == "Bearer" and "id_token" not in tok
    assert before + 100 <= tok["expires_at"] <= int(time.time()) + 100
    form = parse_qs(route.calls.last.request.content.decode())
    assert form == {"code": ["code-1"], "client_id": [settings.GOOGLE_CLIENT_ID],
                    "client_secret": [settings.GOOGLE_CLIENT_SECRET], "redirect_uri": ["http://x/cb"],
                    "grant_type": ["authorization_code"]}


async def test_token_default_expiry(respx_mock):
    respx_mock.post(go.TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "a"}))
    tok = await go.exchange_code("c", "r")
    assert tok["expires_at"] >= int(time.time()) + 3599
    assert tok["refresh_token"] is None


async def test_exchange_code_refused(respx_mock):
    respx_mock.post(go.TOKEN_URL).mock(return_value=httpx.Response(
        400, json={"error": "invalid_grant", "error_description": "Malformed auth code."}))
    with pytest.raises(GoogleOAuthError) as e:
        await go.exchange_code("c", "r")
    assert kind_of(e) == "auth_failed" and "Malformed auth code." in e.value.message


async def test_exchange_code_timeout(respx_mock):
    respx_mock.post(go.TOKEN_URL).mock(side_effect=httpx.ConnectTimeout("t"))
    with pytest.raises(GoogleOAuthError) as e:
        await go.exchange_code("c", "r")
    assert kind_of(e) == "unavailable"


async def test_exchange_code_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    with pytest.raises(GoogleOAuthError) as e:
        await go.exchange_code("c", "r")
    assert kind_of(e) == "not_configured"


async def test_refresh(respx_mock):
    route = respx_mock.post(go.TOKEN_URL).mock(return_value=httpx.Response(
        200, json={"access_token": "new", "expires_in": 3599}))
    tok = await go.refresh("rt")
    assert tok["access_token"] == "new" and tok["refresh_token"] is None
    form = parse_qs(route.calls.last.request.content.decode())
    assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == ["rt"]


@pytest.mark.parametrize("status", [400, 401])
async def test_refresh_invalid_grant(respx_mock, status):
    respx_mock.post(go.TOKEN_URL).mock(return_value=httpx.Response(status, json={"error": "invalid_grant"}))
    with pytest.raises(GoogleOAuthError) as e:
        await go.refresh("rt")
    assert kind_of(e) == "invalid_grant"


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_refresh_other_errors_are_unavailable(respx_mock, status):
    respx_mock.post(go.TOKEN_URL).mock(return_value=httpx.Response(status))
    with pytest.raises(GoogleOAuthError) as e:
        await go.refresh("rt")
    assert kind_of(e) == "unavailable"


async def test_refresh_timeout(respx_mock):
    respx_mock.post(go.TOKEN_URL).mock(side_effect=httpx.ReadTimeout("t"))
    with pytest.raises(GoogleOAuthError) as e:
        await go.refresh("rt")
    assert kind_of(e) == "unavailable"


async def test_revoke_best_effort(respx_mock):
    route = respx_mock.post(go.REVOKE_URL).mock(return_value=httpx.Response(400))
    await go.revoke("tok")
    assert parse_qs(route.calls.last.request.content.decode()) == {"token": ["tok"]}
    route.mock(side_effect=httpx.ConnectTimeout("t"))
    await go.revoke("tok")  # does not raise


@pytest.mark.parametrize(("resp", "email"), [
    (httpx.Response(200, json={"email": "a@gmail.com", "sub": "1"}), "a@gmail.com"),
    (httpx.Response(200, json={"sub": "1"}), None),
    (httpx.Response(401, json={"error": "invalid_token"}), None),
    (httpx.Response(200, text="not json"), None),
])
async def test_userinfo_email(respx_mock, resp, email):
    route = respx_mock.get(go.USERINFO_URL).mock(return_value=resp)
    assert await go.userinfo_email("at") == email
    assert route.calls.last.request.headers["Authorization"] == "Bearer at"


async def test_userinfo_timeout(respx_mock):
    respx_mock.get(go.USERINFO_URL).mock(side_effect=httpx.ConnectTimeout("t"))
    assert await go.userinfo_email("at") is None


# --------------------------------------------------------------------------- callback page


def test_callback_page_ok():
    r = go.callback_page(ok=True, title="Connected", message="Done", app_redirect="forbusiness://connectors",
                         query_key="google_sheets")
    body = r.body.decode()
    assert r.status_code == 200
    assert 'href="forbusiness://connectors?google_sheets=connected"' in body
    assert 'window.location.href="forbusiness://connectors?google_sheets=connected"' in body
    assert "message=" not in body
    assert "prefers-color-scheme:dark" in body


def test_callback_page_error_escapes_message():
    evil = '</script><script>alert(1)</script> "x" & <b>'
    r = go.callback_page(ok=False, title="<Failed>", message=evil, app_redirect="forbusiness://connectors",
                         query_key="gmail")
    body = r.body.decode()
    assert r.status_code == 400
    assert "<script>alert(1)" not in body
    assert "<b>" not in body and "<Failed>" not in body
    assert "&lt;Failed&gt;" in body
    # the JS string can't close the script tag
    script = body.split("<script>", 1)[1].split("</script>", 1)[0]
    assert "<" not in script and "alert(1)" not in script
    href = body.split('<a href="', 1)[1].split('"', 1)[0].replace("&amp;", "&")
    q = parse_qs(urlparse(href).query)
    assert q["gmail"] == ["error"] and q["message"] == [evil]
