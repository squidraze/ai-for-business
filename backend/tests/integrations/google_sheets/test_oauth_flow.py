"""OAuth endpoints of Google Sheets: auth-url, callback page, me, disconnect, token refresh."""

import asyncio
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest

from app.config import settings
from app.integrations.google_sheets import client as gs
from app.lib import google_oauth
from tests.conftest import error_code, make_user

from .conftest import DRIVE_FILES, REVOKE_URL, SID, TOKEN_URL, USERINFO_URL, row, store

BASE = "/api/v1/connectors/google_sheets"
CALLBACK = f"{BASE}/callback"
FULL_SCOPE = " ".join(gs.SCOPES)


def token_response(scope=FULL_SCOPE, refresh_token="rt-new", access_token="at-new"):
    body = {"access_token": access_token, "expires_in": 3599, "scope": scope, "token_type": "Bearer"}
    if refresh_token:
        body["refresh_token"] = refresh_token
    return httpx.Response(200, json=body)


def app_redirect(r: httpx.Response) -> dict:
    """The forbusiness:// link in the callback page, parsed."""
    href = r.text.split('<a href="', 1)[1].split('"', 1)[0].replace("&amp;", "&")
    u = urlparse(href)
    assert f"{u.scheme}://{u.netloc}" == "forbusiness://connectors"
    return {k: v[0] for k, v in parse_qs(u.query).items()}


def drive_route(respx_mock):
    return respx_mock.get(url__startswith=DRIVE_FILES)


# --------------------------------------------------------------------------- auth-url


async def test_auth_url_has_scopes_redirect_state_offline_consent(authed, user):
    r = await authed.get(f"{BASE}/auth-url")
    assert r.status_code == 200
    u = urlparse(r.json()["url"])
    assert f"{u.scheme}://{u.netloc}{u.path}" == google_oauth.AUTH_URL
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert q["client_id"] == settings.GOOGLE_CLIENT_ID
    assert q["redirect_uri"] == "http://testserver" + CALLBACK
    assert q["response_type"] == "code"
    assert set(q["scope"].split()) == {
        "openid", "email",
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive.metadata.readonly",
    }
    assert q["access_type"] == "offline"
    assert q["prompt"] == "consent"
    assert google_oauth.read_state(q["state"], gs.STATE_PURPOSE) == user.id


async def test_auth_url_requires_login(api):
    r = await api.get(f"{BASE}/auth-url")
    assert r.status_code == 401


async def test_auth_url_not_configured(authed, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    r = await authed.get(f"{BASE}/auth-url")
    assert r.status_code == 503
    assert error_code(r) == "google_sheets_not_configured"


# --------------------------------------------------------------------------- callback


async def test_callback_success_stores_tokens_and_email(api, user, respx_mock):
    exchange = respx_mock.post(TOKEN_URL).mock(return_value=token_response())
    info = respx_mock.get(USERINFO_URL).mock(return_value=httpx.Response(200, json={"email": "shop@gmail.com"}))
    state = google_oauth.make_state(user.id, gs.STATE_PURPOSE)

    r = await api.get(CALLBACK, params={"code": "the-code", "state": state})

    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert app_redirect(r) == {"google_sheets": "connected"}
    assert 'window.location.href="forbusiness://connectors?google_sheets=connected"' in r.text
    form = parse_qs(exchange.calls.last.request.content.decode())
    assert form["code"] == ["the-code"]
    assert form["grant_type"] == ["authorization_code"]
    assert form["redirect_uri"] == ["http://testserver" + CALLBACK]
    assert form["client_secret"] == [settings.GOOGLE_CLIENT_SECRET]
    assert info.calls.last.request.headers["Authorization"] == "Bearer at-new"
    saved = row(user.id)
    assert saved.email == "shop@gmail.com"
    assert saved.token["access_token"] == "at-new"
    assert saved.token["refresh_token"] == "rt-new"
    assert saved.token["expires_at"] > time.time() + 3000


async def test_callback_reconnect_keeps_old_refresh_token(api, user, respx_mock):
    """Google may omit refresh_token on a re-consent: the stored one must survive."""
    store(user.id, refresh_token="rt-old", email="old@gmail.com")
    respx_mock.post(TOKEN_URL).mock(return_value=token_response(refresh_token=None))
    respx_mock.get(USERINFO_URL).mock(return_value=httpx.Response(500))
    state = google_oauth.make_state(user.id, gs.STATE_PURPOSE)
    r = await api.get(CALLBACK, params={"code": "c", "state": state})
    assert r.status_code == 200
    saved = row(user.id)
    assert saved.token["access_token"] == "at-new"
    assert saved.token["refresh_token"] == "rt-old"
    assert saved.email == "old@gmail.com"


@pytest.mark.parametrize("missing", [gs.SCOPE_SHEETS, gs.SCOPE_DRIVE_META])
async def test_callback_missing_scope_revokes_and_fails(api, user, respx_mock, missing):
    scope = " ".join(s for s in gs.SCOPES if s != missing)
    respx_mock.post(TOKEN_URL).mock(return_value=token_response(scope=scope))
    revoke = respx_mock.post(REVOKE_URL).mock(return_value=httpx.Response(200))
    state = google_oauth.make_state(user.id, gs.STATE_PURPOSE)

    r = await api.get(CALLBACK, params={"code": "c", "state": state})

    assert r.status_code == 400
    q = app_redirect(r)
    assert q["google_sheets"] == "error"
    assert "spreadsheets" in q["message"]
    assert parse_qs(revoke.calls.last.request.content.decode())["token"] == ["at-new"]
    assert row(user.id) is None


async def test_handle_callback_missing_scope_code(user, respx_mock):
    respx_mock.post(TOKEN_URL).mock(return_value=token_response(scope="openid email"))
    respx_mock.post(REVOKE_URL).mock(return_value=httpx.Response(200))
    with pytest.raises(gs.IntegrationError) as e:
        await gs.handle_callback("c", google_oauth.make_state(user.id, gs.STATE_PURPOSE))
    assert e.value.code == "google_sheets_missing_scopes"
    assert e.value.status_code == 400


async def test_callback_error_param(api):
    r = await api.get(CALLBACK, params={"error": "access_denied"})
    assert r.status_code == 400
    assert app_redirect(r) == {"google_sheets": "error", "message": "Google returned: access_denied"}


async def test_callback_missing_code_or_state(api):
    r = await api.get(CALLBACK, params={"code": "c"})
    assert r.status_code == 400
    assert app_redirect(r)["google_sheets"] == "error"


def _state(payload: dict, secret: str | None = None) -> str:
    return jwt.encode(payload, secret or settings.JWT_SECRET, algorithm="HS256")


async def test_callback_tampered_state_rejected(api, user):
    state = google_oauth.make_state(user.id, gs.STATE_PURPOSE)
    head, body, sig = state.split(".")
    # swap the user id inside the payload but keep the old signature
    forged_body = jwt.utils.base64url_encode(
        jwt.utils.base64url_decode(body).replace(str(user.id).encode(), str(user.id + 1).encode())).decode()
    r = await api.get(CALLBACK, params={"code": "c", "state": f"{head}.{forged_body}.{sig}"})
    assert r.status_code == 400
    assert app_redirect(r)["message"] == "Invalid OAuth state"
    assert row(user.id) is None and row(user.id + 1) is None


@pytest.mark.parametrize("bad", ["other-secret", "purpose", "garbage"])
async def test_handle_callback_invalid_state(user, bad):
    now = datetime.now(timezone.utc)
    if bad == "other-secret":
        state = _state({"sub": str(user.id), "purpose": gs.STATE_PURPOSE, "exp": now + timedelta(minutes=5)}, "x" * 32)
    elif bad == "purpose":  # e.g. a Gmail state replayed into Sheets
        state = google_oauth.make_state(user.id, "gmail_oauth")
    else:
        state = "not-a-jwt"
    with pytest.raises(gs.IntegrationError) as e:
        await gs.handle_callback("c", state)
    assert e.value.code == "google_sheets_invalid_state"
    assert e.value.status_code == 400


async def test_callback_expired_state(api, user):
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    state = _state({"sub": str(user.id), "purpose": gs.STATE_PURPOSE, "iat": past, "exp": past + timedelta(minutes=15)})
    with pytest.raises(gs.IntegrationError) as e:
        await gs.handle_callback("c", state)
    assert e.value.code == "google_sheets_state_expired"
    r = await api.get(CALLBACK, params={"code": "c", "state": state})
    assert r.status_code == 400
    assert "expired" in app_redirect(r)["message"]


async def test_callback_state_is_bound_to_its_user(api, respx_mock):
    """The tokens land on the user the state was made for, never another one."""
    alice, bob = make_user(), make_user()
    respx_mock.post(TOKEN_URL).mock(return_value=token_response())
    respx_mock.get(USERINFO_URL).mock(return_value=httpx.Response(200, json={"email": "a@gmail.com"}))
    r = await api.get(CALLBACK, params={"code": "c", "state": google_oauth.make_state(alice.id, gs.STATE_PURPOSE)})
    assert r.status_code == 200
    assert row(alice.id) is not None
    assert row(bob.id) is None


async def test_callback_code_exchange_refused(api, user, respx_mock):
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(
        400, json={"error": "invalid_grant", "error_description": "Bad Request"}))
    with pytest.raises(gs.IntegrationError) as e:
        await gs.handle_callback("c", google_oauth.make_state(user.id, gs.STATE_PURPOSE))
    assert e.value.code == "google_sheets_auth_failed"
    r = await api.get(CALLBACK, params={"code": "c", "state": google_oauth.make_state(user.id, gs.STATE_PURPOSE)})
    assert r.status_code == 400
    assert "Bad Request" in app_redirect(r)["message"]
    assert row(user.id) is None


async def test_callback_google_down(user, respx_mock):
    respx_mock.post(TOKEN_URL).mock(side_effect=httpx.ConnectTimeout("t"))
    with pytest.raises(gs.IntegrationError) as e:
        await gs.handle_callback("c", google_oauth.make_state(user.id, gs.STATE_PURPOSE))
    assert e.value.code == "google_sheets_unavailable"
    assert e.value.status_code == 503


async def test_callback_unexpected_error_still_renders_page(api, monkeypatch):
    async def boom(code, state):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(gs, "handle_callback", boom)
    r = await api.get(CALLBACK, params={"code": "c", "state": "s"})
    assert r.status_code == 400
    assert app_redirect(r)["google_sheets"] == "error"


# --------------------------------------------------------------------------- me / disconnect / summary


async def test_me_not_connected(authed):
    r = await authed.get(f"{BASE}/me")
    assert r.status_code == 409
    assert error_code(r) == "google_sheets_not_connected"


async def test_me_returns_stored_email(authed, connected):
    r = await authed.get(f"{BASE}/me")
    assert r.status_code == 200
    assert r.json() == {"email": "owner@gmail.com"}


async def test_me_fetches_missing_email(authed, user, respx_mock):
    store(user.id, email=None)
    respx_mock.get(USERINFO_URL).mock(return_value=httpx.Response(200, json={"email": "late@gmail.com"}))
    r = await authed.get(f"{BASE}/me")
    assert r.json() == {"email": "late@gmail.com"}
    assert row(user.id).email == "late@gmail.com"


async def test_disconnect_revokes_and_deletes(authed, connected, respx_mock):
    revoke = respx_mock.post(REVOKE_URL).mock(return_value=httpx.Response(200))
    r = await authed.post(f"{BASE}/disconnect")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert parse_qs(revoke.calls.last.request.content.decode())["token"] == ["rt-1"]
    assert row(connected.id) is None
    r = await authed.get(f"{BASE}/spreadsheets")
    assert error_code(r) == "google_sheets_not_connected"


async def test_disconnect_when_google_down_still_deletes(authed, connected, respx_mock):
    respx_mock.post(REVOKE_URL).mock(side_effect=httpx.ConnectTimeout("t"))
    r = await authed.post(f"{BASE}/disconnect")
    assert r.status_code == 200
    assert row(connected.id) is None


async def test_disconnect_not_connected_is_ok(authed):
    r = await authed.post(f"{BASE}/disconnect")
    assert r.status_code == 200


async def test_connectors_summary_lists_sheets(authed, connected):
    r = await authed.get("/api/v1/connectors")
    entry = next(i for i in r.json() if i["id"] == "google_sheets")
    assert entry == {"id": "google_sheets", "connected": True, "account": {"email": "owner@gmail.com"}}


# --------------------------------------------------------------------------- token refresh


async def test_expired_token_refreshed_before_call(authed, user, respx_mock):
    store(user.id, access_token="at-old", expires_in=-10)
    refresh = respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(
        200, json={"access_token": "at-fresh", "expires_in": 3600}))
    drive = drive_route(respx_mock).mock(return_value=httpx.Response(200, json={"files": []}))
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 200
    form = parse_qs(refresh.calls.last.request.content.decode())
    assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == ["rt-1"]
    assert drive.calls.last.request.headers["Authorization"] == "Bearer at-fresh"
    saved = row(user.id).token
    assert saved["access_token"] == "at-fresh"
    assert saved["refresh_token"] == "rt-1"  # Google doesn't resend it; kept


async def test_token_expiring_within_a_minute_is_refreshed(user, respx_mock):
    store(user.id, access_token="at-old", expires_in=30)
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "at-fresh"}))
    assert await gs._access_token(user.id) == "at-fresh"


async def test_concurrent_refresh_is_done_once(user, respx_mock):
    store(user.id, access_token="at-old", expires_in=-10)

    async def slow(request):
        await asyncio.sleep(0.02)
        return httpx.Response(200, json={"access_token": "at-fresh", "expires_in": 3600})

    refresh = respx_mock.post(TOKEN_URL).mock(side_effect=slow)
    tokens = await asyncio.gather(*[gs._access_token(user.id) for _ in range(5)])
    assert tokens == ["at-fresh"] * 5
    assert refresh.call_count == 1


async def test_api_401_refreshes_once_and_retries(authed, connected, respx_mock):
    refresh = respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(
        200, json={"access_token": "at-2", "expires_in": 3600}))
    drive = drive_route(respx_mock).mock(side_effect=[
        httpx.Response(401, json={"error": {"code": 401, "message": "Invalid Credentials"}}),
        httpx.Response(200, json={"files": []}),
    ])
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 200
    assert refresh.call_count == 1
    assert [c.request.headers["Authorization"] for c in drive.calls] == ["Bearer at-1", "Bearer at-2"]


async def test_api_401_twice_disconnects_and_is_409_not_401(authed, connected, respx_mock):
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "at-2", "expires_in": 3600}))
    drive = drive_route(respx_mock).mock(return_value=httpx.Response(401, json={"error": {"code": 401}}))
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 409
    assert error_code(r) == "google_sheets_not_connected"
    assert drive.call_count == 2
    assert row(connected.id) is None


async def test_api_401_without_refresh_token_disconnects(authed, user, respx_mock):
    store(user.id, refresh_token=None)
    drive_route(respx_mock).mock(return_value=httpx.Response(401, json={}))
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 409
    assert row(user.id) is None


async def test_expired_without_refresh_token_tries_old_token(user):
    store(user.id, access_token="at-old", refresh_token=None, expires_in=-10)
    assert await gs._access_token(user.id) == "at-old"


async def test_invalid_grant_deletes_row_and_is_not_connected(authed, user, respx_mock):
    store(user.id, expires_in=-10)
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(400, json={"error": "invalid_grant"}))
    r = await authed.get(f"{BASE}/spreadsheets/{SID}")
    assert r.status_code == 409
    assert error_code(r) == "google_sheets_not_connected"
    assert row(user.id) is None


async def test_refresh_google_down_keeps_row(authed, user, respx_mock):
    store(user.id, expires_in=-10)
    respx_mock.post(TOKEN_URL).mock(side_effect=httpx.ConnectTimeout("t"))
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 503
    assert error_code(r) == "google_sheets_unavailable"
    assert row(user.id) is not None


async def test_refresh_google_5xx_keeps_row(authed, user, respx_mock):
    store(user.id, expires_in=-10)
    respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(500, text="oops"))
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 503
    assert error_code(r) == "google_sheets_unavailable"
    assert row(user.id) is not None


async def test_refresh_not_configured(authed, user, monkeypatch):
    store(user.id, expires_in=-10)
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "")
    r = await authed.get(f"{BASE}/spreadsheets")
    assert r.status_code == 503
    assert error_code(r) == "google_sheets_not_configured"
