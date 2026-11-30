"""Gmail OAuth: auth URL, state, callback page, token refresh, disconnect."""

import asyncio
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest

from app.config import settings
from app.integrations.gmail import client as gm
from app.integrations.gmail import integration
from tests.conftest import error_code

from .conftest import HOST, PREFIX, REVOKE_URL, TOKEN_URL, row, store

BASE = "/api/v1/connectors/gmail"
CALLBACK_URL = "http://testserver/api/v1/connectors/gmail/callback"


def form(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


# ----------------------------------------------------------------------------- integration object


def test_integration_contract():
    assert integration.id == "gmail" and integration.title == "Gmail"
    for s in (integration.prompt_scope, integration.prompt_actions, integration.prompt_hint, integration.prompt_approval):
        assert s.strip()
    assert all(r.path.startswith(BASE) for r in integration.router.routes)
    assert [t.name for t in integration.tools] == ["gmail_list_threads", "gmail_read_thread", "gmail_send_email", "gmail_reply"]


async def test_status(user):
    assert await integration.is_connected(user.id) is False
    assert integration.account_summary(user.id) is None
    store(user.id, email="me@gmail.com")
    assert await integration.status(user.id) is True
    assert integration.account_summary(user.id) == {"email": "me@gmail.com"}


async def test_row_without_access_token_is_not_connected(user):
    store(user.id, access_token=None)
    assert await integration.is_connected(user.id) is False
    assert integration.account_summary(user.id) is None


# ----------------------------------------------------------------------------- auth URL & state


async def test_auth_url(authed, user):
    r = await authed.get(f"{BASE}/auth-url")
    assert r.status_code == 200
    url = urlparse(r.json()["url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == gm.AUTH_URL
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert q["client_id"] == settings.GOOGLE_CLIENT_ID
    assert q["redirect_uri"] == CALLBACK_URL
    assert q["response_type"] == "code"
    assert q["access_type"] == "offline" and q["prompt"] == "consent"
    assert "https://www.googleapis.com/auth/gmail.send" in q["scope"].split()
    assert gm.read_state(q["state"]) == user.id


async def test_auth_url_not_configured(authed, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    r = await authed.get(f"{BASE}/auth-url")
    assert r.status_code == 503
    assert error_code(r) == "gmail_not_configured"


def test_redirect_uri_default(monkeypatch):
    monkeypatch.setattr(settings, "BACKEND_PUBLIC_URL", "")
    assert gm.redirect_uri() == "http://localhost:8000/api/v1/connectors/gmail/callback"


def _state(**payload) -> str:
    now = datetime.now(timezone.utc)
    body = {"sub": "1", "purpose": "gmail_oauth", "iat": now, "exp": now + timedelta(minutes=5), **payload}
    return jwt.encode(body, settings.JWT_SECRET, algorithm="HS256")


@pytest.mark.parametrize("state, code", [
    (_state(exp=datetime.now(timezone.utc) - timedelta(seconds=5)), "gmail_state_expired"),
    (_state(purpose="login"), "gmail_invalid_state"),
    ("garbage", "gmail_invalid_state"),
    (jwt.encode({"sub": "1", "purpose": "gmail_oauth"}, "other-secret", algorithm="HS256"), "gmail_invalid_state"),
])
def test_read_state_rejects(state, code):
    with pytest.raises(gm.IntegrationError) as e:
        gm.read_state(state)
    assert e.value.code == code


# ----------------------------------------------------------------------------- callback


async def test_callback_success(api, user, respx_mock):
    token = respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={
        "access_token": "at-new", "refresh_token": "rt-new", "expires_in": 3599, "scope": "s", "token_type": "Bearer"}))
    profile = respx_mock.get(host=HOST, path=f"{PREFIX}/profile").mock(
        return_value=httpx.Response(200, json={"emailAddress": "owner@gmail.com"}))
    r = await api.get(f"{BASE}/callback", params={"code": "auth-code", "state": gm.make_state(user.id)})
    assert r.status_code == 200
    assert "forbusiness://connectors?gmail=connected" in r.text
    sent = form(token.calls[0].request)
    assert sent == {"code": "auth-code", "client_id": settings.GOOGLE_CLIENT_ID,
                    "client_secret": settings.GOOGLE_CLIENT_SECRET, "redirect_uri": CALLBACK_URL,
                    "grant_type": "authorization_code"}
    assert profile.calls[0].request.headers["Authorization"] == "Bearer at-new"
    stored = row(user.id)
    assert stored.email == "owner@gmail.com"
    assert stored.token["access_token"] == "at-new" and stored.token["refresh_token"] == "rt-new"
    assert stored.token["expires_at"] > time.time() + 3000


async def test_callback_profile_failure_still_connects(api, authed, user, respx_mock):
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "at-new", "expires_in": 3600}))
    profile = respx_mock.get(host=HOST, path=f"{PREFIX}/profile")
    profile.side_effect = [httpx.ConnectTimeout("t"), httpx.Response(200, json={"emailAddress": "late@gmail.com"})]
    r = await api.get(f"{BASE}/callback", params={"code": "c", "state": gm.make_state(user.id)})
    assert r.status_code == 200
    assert row(user.id).email is None
    # /me fetches the address later and stores it
    r = await authed.get(f"{BASE}/me")
    assert r.json() == {"email": "late@gmail.com"}
    assert row(user.id).email == "late@gmail.com"


async def test_callback_google_error_param(api, respx_mock):
    r = await api.get(f"{BASE}/callback", params={"error": "access_denied"})
    assert r.status_code == 400
    assert "gmail=error" in r.text
    assert "Google returned: access_denied" in r.text
    assert not respx_mock.calls


async def test_callback_odd_error_param_is_not_echoed(api, respx_mock):
    r = await api.get(f"{BASE}/callback", params={"error": "access_denied<script>"})
    assert r.status_code == 400
    assert "<script>" not in r.text.split("<script>setTimeout")[0]
    assert "access_denied" not in r.text
    assert "Google returned: unknown_error" in r.text


async def test_callback_missing_code(api):
    r = await api.get(f"{BASE}/callback", params={"state": "x"})
    assert r.status_code == 400
    assert "Missing code or state" in r.text


async def test_callback_bad_state_calls_nothing(api, respx_mock):
    token = respx_mock.post(TOKEN_URL)
    r = await api.get(f"{BASE}/callback", params={"code": "c", "state": "bad.state.sig"})
    assert r.status_code == 400
    assert "Invalid OAuth state" in r.text
    assert not token.called


async def test_callback_token_exchange_rejected(api, user, respx_mock):
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(400, json={
        "error": "invalid_grant", "error_description": "Bad Request"}))
    r = await api.get(f"{BASE}/callback", params={"code": "c", "state": gm.make_state(user.id)})
    assert r.status_code == 400
    assert "Google refused the sign-in: Bad Request" in r.text
    assert row(user.id) is None


async def test_callback_google_unreachable(api, user, respx_mock):
    respx_mock.post(TOKEN_URL).mock(side_effect=httpx.ConnectTimeout("t"))
    r = await api.get(f"{BASE}/callback", params={"code": "c", "state": gm.make_state(user.id)})
    assert r.status_code == 400
    assert "reach Google" in r.text
    assert row(user.id) is None


async def test_callback_unexpected_error_page(api, user, respx_mock):
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, text="not json"))
    r = await api.get(f"{BASE}/callback", params={"code": "c", "state": gm.make_state(user.id)})
    assert r.status_code == 400
    assert "Unexpected error" in r.text


@pytest.mark.parametrize("response, text", [
    (httpx.Response(400, text="plain failure"), "plain failure"),
    (httpx.Response(400, text=""), "HTTP 400"),
    (httpx.Response(403, json={"error": {"message": "Insufficient Permission", "status": "PERMISSION_DENIED"}}),
     "Insufficient Permission"),
    (httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED"}}), "PERMISSION_DENIED"),
    (httpx.Response(400, json={"error": "invalid_client"}), "invalid_client"),
    (httpx.Response(500, json={}), "500"),
])
def test_google_error_text(response, text):
    assert gm._google_error(response) == text


# ----------------------------------------------------------------------------- token refresh


async def test_expired_token_is_refreshed(authed, user, respx_mock):
    store(user.id, access_token="old", expires_in=-10, email=None)
    token = respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "fresh", "expires_in": 3600}))
    profile = respx_mock.get(host=HOST, path=f"{PREFIX}/profile").mock(
        return_value=httpx.Response(200, json={"emailAddress": "a@gmail.com"}))
    r = await authed.get(f"{BASE}/me")
    assert r.status_code == 200
    assert form(token.calls[0].request) == {"client_id": settings.GOOGLE_CLIENT_ID,
                                            "client_secret": settings.GOOGLE_CLIENT_SECRET,
                                            "refresh_token": "rt-1", "grant_type": "refresh_token"}
    assert profile.calls[0].request.headers["Authorization"] == "Bearer fresh"
    stored = row(user.id).token
    assert stored["access_token"] == "fresh"
    assert stored["refresh_token"] == "rt-1"  # Google doesn't resend it; the old one is kept


async def test_valid_token_is_not_refreshed(user, respx_mock):
    store(user.id)
    token = respx_mock.post(TOKEN_URL)
    assert await gm._access_token(user.id) == "at-1"
    assert not token.called


async def test_expired_without_refresh_token_uses_old_token(user, respx_mock):
    store(user.id, refresh_token=None, expires_in=-10)
    token = respx_mock.post(TOKEN_URL)
    assert await gm._access_token(user.id) == "at-1"
    assert not token.called


@pytest.mark.parametrize("status", [400, 401])
async def test_refresh_revoked_disconnects(authed, user, respx_mock, status):
    store(user.id, expires_in=-10, email=None)
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(status, json={"error": "invalid_grant"}))
    r = await authed.get(f"{BASE}/me")
    assert r.status_code == 409
    assert error_code(r) == "gmail_not_connected"
    assert row(user.id) is None


async def test_refresh_google_error_keeps_connection(authed, user, respx_mock):
    store(user.id, expires_in=-10, email=None)
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(500, text="oops"))
    r = await authed.get(f"{BASE}/me")
    assert r.status_code == 503
    assert error_code(r) == "gmail_unavailable"
    assert row(user.id) is not None


async def test_refresh_timeout(authed, user, respx_mock):
    store(user.id, expires_in=-10, email=None)
    respx_mock.post(TOKEN_URL).mock(side_effect=httpx.ConnectTimeout("t"))
    r = await authed.get(f"{BASE}/me")
    assert error_code(r) == "gmail_unavailable"


async def test_refresh_not_configured(user, monkeypatch, respx_mock):
    store(user.id, expires_in=-10)
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "")
    with pytest.raises(gm.IntegrationError) as e:
        await gm._access_token(user.id)
    assert e.value.code == "gmail_not_configured"


async def test_concurrent_refresh_is_one_call(user, respx_mock):
    store(user.id, access_token="old", expires_in=-10)

    async def slow(request):
        await asyncio.sleep(0.01)
        return httpx.Response(200, json={"access_token": "fresh", "expires_in": 3600})

    token = respx_mock.post(TOKEN_URL).mock(side_effect=slow)
    results = await asyncio.gather(*(gm._access_token(user.id) for _ in range(5)))
    assert results == ["fresh"] * 5
    assert token.call_count == 1


async def test_api_401_forces_refresh_then_retries(user, respx_mock):
    store(user.id, access_token="stale")
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "fresh", "expires_in": 3600}))
    api = respx_mock.get(host=HOST, path=f"{PREFIX}/profile")
    api.side_effect = [httpx.Response(401), httpx.Response(200, json={"emailAddress": "x@gmail.com"})]
    data = await gm._api(user.id, "GET", "/profile")
    assert data == {"emailAddress": "x@gmail.com"}
    assert [c.request.headers["Authorization"] for c in api.calls] == ["Bearer stale", "Bearer fresh"]


async def test_api_401_twice_disconnects(authed, user, respx_mock):
    store(user.id, email=None)
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "fresh", "expires_in": 3600}))
    respx_mock.get(host=HOST, path=f"{PREFIX}/profile").mock(return_value=httpx.Response(401))
    r = await authed.get(f"{BASE}/me")
    assert r.status_code == 409  # never a 401: that would log the user out of the app
    assert error_code(r) == "gmail_not_connected"
    assert row(user.id) is None


async def test_api_401_without_refresh_token_disconnects(user, respx_mock):
    store(user.id, refresh_token=None)
    respx_mock.get(host=HOST, path=f"{PREFIX}/profile").mock(return_value=httpx.Response(401))
    with pytest.raises(gm.NotConnected):
        await gm._api(user.id, "GET", "/profile")
    assert row(user.id) is None


# ----------------------------------------------------------------------------- me & disconnect


async def test_me_from_row_makes_no_call(authed, connected, respx_mock):
    r = await authed.get(f"{BASE}/me")
    assert r.json() == {"email": "owner@gmail.com"}
    assert not respx_mock.calls


async def test_me_profile_without_email(authed, user, respx_mock):
    store(user.id, email=None)
    respx_mock.get(host=HOST, path=f"{PREFIX}/profile").mock(return_value=httpx.Response(200, json={}))
    r = await authed.get(f"{BASE}/me")
    assert r.json() == {"email": None}


async def test_disconnect_revokes_and_deletes(authed, connected, respx_mock):
    revoke = respx_mock.post(REVOKE_URL).mock(return_value=httpx.Response(200))
    r = await authed.post(f"{BASE}/disconnect")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert form(revoke.calls[0].request) == {"token": "rt-1"}
    assert row(connected.id) is None


async def test_disconnect_revoke_failure_still_deletes(authed, user, respx_mock):
    store(user.id, refresh_token=None)
    revoke = respx_mock.post(REVOKE_URL).mock(side_effect=httpx.ConnectTimeout("t"))
    r = await authed.post(f"{BASE}/disconnect")
    assert r.status_code == 200
    assert form(revoke.calls[0].request) == {"token": "at-1"}
    assert row(user.id) is None


async def test_disconnect_when_not_connected(authed, respx_mock):
    r = await authed.post(f"{BASE}/disconnect")
    assert r.status_code == 200
    assert not respx_mock.calls
