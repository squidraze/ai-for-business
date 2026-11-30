"""Connect / disconnect and the token lifecycle: login, refresh, re-login, early refresh, locking."""

import asyncio

import httpx
import pytest

from app.integrations.errors import IntegrationError, NotConnected
from app.integrations.eskiz import client as eskiz
from tests.conftest import error_code
from tests.integrations.eskiz.conftest import (
    BASE,
    EMAIL,
    PASSWORD,
    bearer,
    days_ago,
    form,
    make_connection,
    stored,
    token_body,
)

USER_DATA = {"data": {"id": 11, "email": EMAIL, "name": "My Shop", "status": "active", "balance": "12500.50"}}


def mock_login(respx_mock, response):
    return respx_mock.post(f"{BASE}/auth/login").mock(return_value=response)


def balance_ok(balance=500):
    return httpx.Response(200, json={"data": {"balance": balance}})


# ----------------------------------------------------------------------------- connect


async def test_connect_logs_in_with_form_and_stores_account(authed, user, respx_mock):
    login = mock_login(respx_mock, httpx.Response(200, json=token_body("tok-new")))
    me = respx_mock.get(f"{BASE}/auth/user").mock(return_value=httpx.Response(200, json=USER_DATA))

    r = await authed.post("/api/v1/connectors/eskiz/connect", json={"email": f"  {EMAIL} ", "password": PASSWORD})

    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["account"] == {"email": EMAIL, "name": "My Shop", "status": "active", "balance": 12500.5}

    req = login.calls.last.request
    assert req.headers["content-type"].startswith("application/x-www-form-urlencoded")
    assert form(req) == {"email": EMAIL, "password": PASSWORD}
    assert "Authorization" not in req.headers
    assert bearer(me.calls.last.request) == "Bearer tok-new"

    row = stored(user.id)
    assert row.email == EMAIL and row.password == PASSWORD and row.token == "tok-new"
    assert row.token_issued_at is not None
    assert eskiz.account_summary(user.id)["balance"] == 12500.5
    assert await eskiz.is_connected(user.id) is True

    summary = await authed.get("/api/v1/connectors")
    item = next(i for i in summary.json() if i["id"] == "eskiz")
    assert item["connected"] is True and item["account"]["name"] == "My Shop"


async def test_reconnect_updates_the_same_row(authed, user, respx_mock):
    make_connection(user.id, token="old")
    mock_login(respx_mock, httpx.Response(200, json=token_body("tok-2")))
    respx_mock.get(f"{BASE}/auth/user").mock(return_value=httpx.Response(200, json=USER_DATA))

    r = await authed.post("/api/v1/connectors/eskiz/connect", json={"email": EMAIL, "password": "new-pass"})
    assert r.status_code == 200
    row = stored(user.id)
    assert row.token == "tok-2" and row.password == "new-pass"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, json={"message": "Invalid credentials"}),
        httpx.Response(400, json={"message": "Bad"}),
        httpx.Response(403, json={"message": "Blocked"}),
        httpx.Response(404, text=""),
        httpx.Response(422, json={"errors": {"email": ["required"]}}),
        httpx.Response(200, json={"message": "ok", "data": {}}),  # no token
        httpx.Response(200, text="<html>hi</html>"),  # not JSON
        httpx.Response(200, json=["weird"]),
    ],
)
async def test_connect_invalid_credentials(authed, user, respx_mock, response):
    mock_login(respx_mock, response)
    r = await authed.post("/api/v1/connectors/eskiz/connect", json={"email": EMAIL, "password": "wrong"})
    assert r.status_code == 400  # never 401: that would log the user out of our app
    assert error_code(r) == "eskiz_invalid_credentials"
    assert stored(user.id) is None


async def test_connect_other_login_error_is_invalid_request(authed, user, respx_mock):
    mock_login(respx_mock, httpx.Response(418, json={"message": "teapot"}))
    r = await authed.post("/api/v1/connectors/eskiz/connect", json={"email": EMAIL, "password": "x"})
    assert r.status_code == 400
    assert error_code(r) == "eskiz_invalid_request"
    assert stored(user.id) is None


@pytest.mark.parametrize("email, password", [("", "x"), ("   ", "x"), (EMAIL, "")])
async def test_connect_blank_fields_never_call_eskiz(authed, user, respx_mock, email, password):
    r = await authed.post("/api/v1/connectors/eskiz/connect", json={"email": email, "password": password})
    assert r.status_code == 422
    assert r.json()["detail"]["fields"] == {"email" if not email.strip() else "password": "required"}
    assert not respx_mock.calls
    assert stored(user.id) is None


async def test_connect_missing_field_is_validation_error(authed):
    r = await authed.post("/api/v1/connectors/eskiz/connect", json={"email": EMAIL})
    assert r.status_code == 422


@pytest.mark.parametrize(
    "side_effect",
    [httpx.ConnectTimeout("slow"), httpx.ReadTimeout("slow"), httpx.ConnectError("down")],
)
async def test_connect_provider_unreachable(authed, user, respx_mock, side_effect):
    respx_mock.post(f"{BASE}/auth/login").mock(side_effect=side_effect)
    r = await authed.post("/api/v1/connectors/eskiz/connect", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 502
    assert error_code(r) == "eskiz_unavailable"
    assert stored(user.id) is None


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_connect_provider_5xx(authed, user, respx_mock, status):
    mock_login(respx_mock, httpx.Response(status, text="oops"))
    r = await authed.post("/api/v1/connectors/eskiz/connect", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 502
    assert error_code(r) == "eskiz_unavailable"
    assert stored(user.id) is None


async def test_connect_login_rate_limited(authed, user, respx_mock, sleeps):
    mock_login(respx_mock, httpx.Response(429))
    r = await authed.post("/api/v1/connectors/eskiz/connect", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 429
    assert error_code(r) == "eskiz_rate_limited"
    assert sleeps == [1.0, 2.0]
    assert stored(user.id) is None


@pytest.mark.parametrize(
    "response",
    [httpx.Response(403, json={"message": "no"}), httpx.Response(200, text="not json"), httpx.Response(200, json={})],
)
async def test_connect_survives_a_broken_profile_call(authed, user, respx_mock, response):
    mock_login(respx_mock, httpx.Response(200, json=token_body("tok-1")))
    respx_mock.get(f"{BASE}/auth/user").mock(return_value=response)
    r = await authed.post("/api/v1/connectors/eskiz/connect", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 200
    assert r.json()["account"] == {"email": EMAIL, "name": None, "status": None, "balance": None}
    assert stored(user.id).token == "tok-1"


async def test_disconnect_removes_the_row(authed, connected):
    r = await authed.post("/api/v1/connectors/eskiz/disconnect")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert stored(connected.id) is None
    assert eskiz.account_summary(connected.id) is None
    assert await eskiz.is_connected(connected.id) is False
    # idempotent
    assert (await authed.post("/api/v1/connectors/eskiz/disconnect")).status_code == 200
    r = await authed.get("/api/v1/connectors/eskiz/balance")
    assert r.status_code == 409 and error_code(r) == "eskiz_not_connected"


async def test_connections_are_per_user(api, connected, respx_mock):
    from app.auth import create_access_token
    from tests.conftest import make_user

    other = make_user()
    headers = {"Authorization": f"Bearer {create_access_token(other)}"}
    r = await api.get("/api/v1/connectors/eskiz/balance", headers=headers)
    assert r.status_code == 409
    assert stored(connected.id) is not None


# ----------------------------------------------------------------------------- token lifecycle


async def test_valid_token_is_sent_as_bearer(connected, respx_mock):
    route = respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=balance_ok())
    await eskiz.get_balance(connected.id)
    req = route.calls.last.request
    assert bearer(req) == "Bearer tok-1"
    assert req.headers["Accept"] == "application/json"


async def test_401_refreshes_then_retries(connected, respx_mock):
    calls = respx_mock.get(f"{BASE}/user/get-limit").mock(side_effect=[httpx.Response(401), balance_ok(777)])
    refresh = respx_mock.patch(f"{BASE}/auth/refresh").mock(return_value=httpx.Response(200, json=token_body("tok-2")))
    login = respx_mock.post(f"{BASE}/auth/login")

    assert (await eskiz.get_balance(connected.id))["balance"] == 777.0

    assert bearer(refresh.calls.last.request) == "Bearer tok-1"
    assert [bearer(c.request) for c in calls.calls] == ["Bearer tok-1", "Bearer tok-2"]
    assert not login.called
    assert stored(connected.id).token == "tok-2"


@pytest.mark.parametrize(
    "refresh_response",
    [
        httpx.Response(401, json={"message": "expired"}),
        httpx.Response(200, json={"message": "no token"}),
        httpx.Response(500),  # refresh blows up → still falls back to login
        httpx.ConnectTimeout("slow"),
    ],
)
async def test_failed_refresh_relogs_with_stored_password(connected, respx_mock, refresh_response):
    calls = respx_mock.get(f"{BASE}/user/get-limit").mock(side_effect=[httpx.Response(401), balance_ok()])
    route = respx_mock.patch(f"{BASE}/auth/refresh")
    if isinstance(refresh_response, Exception):
        route.mock(side_effect=refresh_response)
    else:
        route.mock(return_value=refresh_response)
    login = mock_login(respx_mock, httpx.Response(200, json=token_body("tok-login")))

    await eskiz.get_balance(connected.id)

    assert form(login.calls.last.request) == {"email": EMAIL, "password": PASSWORD}
    assert bearer(calls.calls.last.request) == "Bearer tok-login"
    assert stored(connected.id).token == "tok-login"


async def test_password_changed_in_cabinet_means_not_connected(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=httpx.Response(401))
    respx_mock.patch(f"{BASE}/auth/refresh").mock(return_value=httpx.Response(401))
    mock_login(respx_mock, httpx.Response(401, json={"message": "Invalid credentials"}))

    r = await authed.get("/api/v1/connectors/eskiz/balance")
    assert r.status_code == 409  # never 401
    assert error_code(r) == "eskiz_not_connected"
    assert "reconnect" in r.json()["detail"]["message"].lower()


async def test_relogin_unavailable_is_not_hidden_as_not_connected(connected, respx_mock):
    respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=httpx.Response(401))
    respx_mock.patch(f"{BASE}/auth/refresh").mock(return_value=httpx.Response(401))
    mock_login(respx_mock, httpx.Response(503))
    with pytest.raises(IntegrationError) as e:
        await eskiz.get_balance(connected.id)
    assert e.value.code == "eskiz_unavailable"


async def test_still_401_after_new_token_means_not_connected(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=httpx.Response(401))
    respx_mock.patch(f"{BASE}/auth/refresh").mock(return_value=httpx.Response(200, json=token_body("tok-2")))
    r = await authed.get("/api/v1/connectors/eskiz/balance")
    assert r.status_code == 409
    assert error_code(r) == "eskiz_not_connected"


async def test_token_older_than_25_days_is_refreshed_first(user, respx_mock):
    make_connection(user.id, token="tok-old", issued_at=days_ago(26))
    refresh = respx_mock.patch(f"{BASE}/auth/refresh").mock(return_value=httpx.Response(200, json=token_body("tok-2")))
    calls = respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=balance_ok())

    await eskiz.get_balance(user.id)

    assert refresh.call_count == 1
    assert bearer(refresh.calls.last.request) == "Bearer tok-old"
    assert calls.call_count == 1 and bearer(calls.calls.last.request) == "Bearer tok-2"
    row = stored(user.id)
    assert row.token == "tok-2"
    assert eskiz.utcnow() - eskiz._aware(row.token_issued_at) < eskiz.TOKEN_REFRESH_AFTER


async def test_token_younger_than_25_days_is_used_as_is(user, respx_mock):
    make_connection(user.id, token="tok-1", issued_at=days_ago(24))
    calls = respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=balance_ok())
    await eskiz.get_balance(user.id)
    assert bearer(calls.calls.last.request) == "Bearer tok-1"


async def test_missing_token_logs_in_first(user, respx_mock):
    make_connection(user.id, token=None)
    login = mock_login(respx_mock, httpx.Response(200, json=token_body("tok-login")))
    refresh = respx_mock.patch(f"{BASE}/auth/refresh")
    calls = respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=balance_ok())
    await eskiz.get_balance(user.id)
    assert login.call_count == 1 and not refresh.called
    assert bearer(calls.calls.last.request) == "Bearer tok-login"


def slow(response_or_fn):
    """An async respx side effect that yields to the loop first. A plain mock answers without
    suspending, so `gather` would run the calls one after another and never race."""

    async def side_effect(request):
        await asyncio.sleep(0.01)
        return response_or_fn(request) if callable(response_or_fn) else response_or_fn

    return side_effect


async def test_concurrent_401s_refresh_once(connected, respx_mock):
    def limit(request):
        return httpx.Response(401) if bearer(request) == "Bearer tok-1" else balance_ok()

    first = respx_mock.get(f"{BASE}/user/get-limit").mock(side_effect=slow(limit))
    refresh = respx_mock.patch(f"{BASE}/auth/refresh").mock(
        side_effect=slow(httpx.Response(200, json=token_body("tok-2")))
    )
    login = respx_mock.post(f"{BASE}/auth/login")

    results = await asyncio.gather(*(eskiz.get_balance(connected.id) for _ in range(6)))

    assert all(r["balance"] == 500.0 for r in results)
    assert sum(bearer(c.request) == "Bearer tok-1" for c in first.calls) >= 2  # they really overlapped
    assert refresh.call_count == 1
    assert not login.called


async def test_concurrent_early_refresh_once(user, respx_mock):
    make_connection(user.id, token="tok-old", issued_at=days_ago(40))
    refresh = respx_mock.patch(f"{BASE}/auth/refresh").mock(
        side_effect=slow(httpx.Response(200, json=token_body("tok-2")))
    )
    respx_mock.get(f"{BASE}/user/get-limit").mock(side_effect=slow(balance_ok()))
    await asyncio.gather(*(eskiz.get_balance(user.id) for _ in range(5)))
    assert refresh.call_count == 1


async def test_concurrent_relogin_once(user, respx_mock):
    make_connection(user.id, token=None)
    login = respx_mock.post(f"{BASE}/auth/login").mock(
        side_effect=slow(httpx.Response(200, json=token_body("tok-login")))
    )
    respx_mock.get(f"{BASE}/user/get-limit").mock(side_effect=slow(balance_ok()))
    await asyncio.gather(*(eskiz.get_balance(user.id) for _ in range(5)))
    assert login.call_count == 1


async def test_not_connected_raises_before_any_http(user, respx_mock):
    with pytest.raises(NotConnected) as e:
        await eskiz.get_balance(user.id)
    assert e.value.status_code == 409 and e.value.code == "eskiz_not_connected"
    assert not respx_mock.calls
