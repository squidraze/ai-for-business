"""Connect / disconnect / not-connected behaviour of the BILLZ endpoints."""

import json

import httpx
import pytest

from app.integrations.billz import client as bz
from tests.conftest import error_code
from tests.integrations.billz.conftest import BASE, C1, SECRET, billz_error, get_row, insert_connection, pair, wrapped

pytestmark = pytest.mark.respx(base_url=BASE, assert_all_called=False)

URL = "/api/v1/connectors/billz"


async def test_connect_ok_stores_row_and_account(authed, user, respx_mock):
    login = respx_mock.post("/v1/auth/login").mock(return_value=wrapped(pair("acc-1", "ref-1", 3600)))
    company = respx_mock.get("/v1/company").mock(return_value=wrapped({"name": "Shop LLC", "shops_count": 3}))
    shops = respx_mock.get("/v1/shop")

    r = await authed.post(f"{URL}/connect", json={"secret_key": f"  {SECRET}\n"})

    assert r.status_code == 200
    assert r.json() == {"status": "ok", "account": {"company_name": "Shop LLC", "shops_count": 3}}
    req = login.calls.last.request
    assert json.loads(req.content) == {"secret_token": SECRET}  # stripped
    assert req.headers["platform-id"] == bz.PLATFORM_ID
    assert "authorization" not in req.headers
    assert company.calls.last.request.headers["authorization"] == "Bearer acc-1"
    assert not shops.called  # shops_count came from the company
    row = get_row(user.id)
    assert row.secret_token == SECRET and row.access_token == "acc-1" and row.refresh_token == "ref-1"
    assert row.account == {"company_name": "Shop LLC", "shops_count": 3}
    assert row.access_expires_at is not None and row.refresh_expires_at is not None
    assert await bz.is_connected(user.id) is True
    assert bz.account_summary(user.id) == {"company_name": "Shop LLC", "shops_count": 3}

    summary = await authed.get("/api/v1/connectors")
    billz_row = next(x for x in summary.json() if x["id"] == "billz")
    assert billz_row == {"id": "billz", "connected": True, "account": {"company_name": "Shop LLC", "shops_count": 3}}


async def test_connect_unwrapped_login_and_shop_count_fallback(authed, user, respx_mock):
    respx_mock.post("/v1/auth/login").mock(return_value=httpx.Response(200, json=pair()))
    respx_mock.get("/v1/company").mock(return_value=httpx.Response(200, json={"legal_name": "OOO Legal"}))
    shops = respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json={"count": 7, "shops": []}))

    r = await authed.post(f"{URL}/connect", json={"secret_key": SECRET})

    assert r.status_code == 200
    assert r.json()["account"] == {"company_name": "OOO Legal", "shops_count": 7}
    assert dict(shops.calls.last.request.url.params) == {"page": "1", "limit": "1"}


async def test_connect_optional_company_and_shop_calls_failing_still_connect(authed, user, respx_mock):
    respx_mock.post("/v1/auth/login").mock(return_value=wrapped(pair()))
    respx_mock.get("/v1/company").mock(return_value=billz_error(403, "permission denied"))
    respx_mock.get("/v1/shop").mock(return_value=billz_error(500, "boom"))

    r = await authed.post(f"{URL}/connect", json={"secret_key": SECRET})

    assert r.status_code == 200
    assert r.json()["account"] == {"company_name": None, "shops_count": None}
    assert get_row(user.id) is not None


async def test_connect_shop_count_not_int_is_none(authed, user, respx_mock):
    respx_mock.post("/v1/auth/login").mock(return_value=wrapped(pair()))
    respx_mock.get("/v1/company").mock(return_value=wrapped({"name": "X", "shops_count": "3"}))
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json={"count": "lots"}))
    r = await authed.post(f"{URL}/connect", json={"secret_key": SECRET})
    assert r.json()["account"] == {"company_name": "X", "shops_count": None}


@pytest.mark.parametrize("key,code", [
    ("", "required"), ("   ", "required"), ("has space inside", "billz_invalid_key"), ("a" * 4097, "too_long"),
    ("tab	key12345", "control_chars"), ("k3y!x", "too_short"), ("ключ-ключ-ключ", "billz_invalid_key"),
])
async def test_connect_rejects_bad_key_without_calling_billz(authed, user, respx_mock, key, code):
    login = respx_mock.post("/v1/auth/login")
    r = await authed.post(f"{URL}/connect", json={"secret_key": key})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["code"] == "validation_error" and detail["fields"] == {"secret_key": code}
    assert key.strip() == "" or key not in r.text  # the key is never echoed back
    assert not login.called
    assert get_row(user.id) is None


async def test_connect_missing_body_field_is_422(authed):
    r = await authed.post(f"{URL}/connect", json={})
    assert r.status_code == 422


@pytest.mark.parametrize("resp,status,code", [
    (billz_error(401, "invalid secret token"), 400, "billz_invalid_key"),
    (billz_error(404, "not found"), 400, "billz_invalid_key"),
    (billz_error(400, "bad request", {"code": "x", "message": "secret_token is required"}), 400, "billz_invalid_key"),
    (billz_error(401, "token is not active"), 400, "billz_key_disabled"),
    (billz_error(401, "secret token expired"), 400, "billz_key_disabled"),
    (billz_error(403, "company is blocked"), 403, "billz_company_blocked"),
    (billz_error(400, "Company is BLOCKED"), 403, "billz_company_blocked"),
    (httpx.Response(200, json={"code": 200, "data": {"token_type": "Bearer"}}), 502, "billz_unavailable"),
    (httpx.Response(200, text="<html>gateway</html>"), 502, "billz_unavailable"),
    (httpx.Response(200, json=[1, 2]), 502, "billz_unavailable"),
    (billz_error(503, "maintenance"), 502, "billz_unavailable"),
    (billz_error(418, "teapot"), 502, "billz_unavailable"),
])
async def test_connect_login_failures_store_nothing(authed, user, respx_mock, resp, status, code):
    respx_mock.post("/v1/auth/login").mock(return_value=resp)
    r = await authed.post(f"{URL}/connect", json={"secret_key": SECRET})
    assert r.status_code == status, r.text
    assert error_code(r) == code
    assert r.status_code != 401
    assert get_row(user.id) is None


@pytest.mark.parametrize("exc,status", [(httpx.ConnectTimeout("t"), 504), (httpx.ReadTimeout("t"), 504),
                                        (httpx.ConnectError("down"), 502)])
async def test_connect_provider_down(authed, user, respx_mock, exc, status):
    respx_mock.post("/v1/auth/login").mock(side_effect=exc)
    r = await authed.post(f"{URL}/connect", json={"secret_key": SECRET})
    assert r.status_code == status
    assert error_code(r) == "billz_unavailable"
    assert get_row(user.id) is None


async def test_connect_login_rate_limited_then_ok(authed, user, respx_mock, fast_billz):
    login = respx_mock.post("/v1/auth/login").mock(side_effect=[billz_error(429, "too many"), wrapped(pair())])
    respx_mock.get("/v1/company").mock(return_value=wrapped({"name": "X", "shops_count": 1}))
    r = await authed.post(f"{URL}/connect", json={"secret_key": SECRET})
    assert r.status_code == 200
    assert login.call_count == 2
    assert 1.0 in fast_billz  # exponential backoff, first step


async def test_connect_login_rate_limit_exhausted(authed, user, respx_mock, fast_billz):
    login = respx_mock.post("/v1/auth/login").mock(return_value=billz_error(429, "too many"))
    r = await authed.post(f"{URL}/connect", json={"secret_key": SECRET})
    assert r.status_code == 429
    assert error_code(r) == "billz_rate_limited"
    assert login.call_count == 3
    assert [s for s in fast_billz if s >= 1] == [1.0, 2.0]


async def test_connect_5xx_retried_once(authed, user, respx_mock):
    login = respx_mock.post("/v1/auth/login").mock(side_effect=[billz_error(502, "bad gw"), wrapped(pair())])
    respx_mock.get("/v1/company").mock(return_value=wrapped({"name": "X", "shops_count": 1}))
    r = await authed.post(f"{URL}/connect", json={"secret_key": SECRET})
    assert r.status_code == 200 and login.call_count == 2


async def test_reconnect_replaces_key_and_tokens(authed, user, respx_mock):
    insert_connection(user.id, secret="old-key", access="old-acc", refresh="old-ref")
    respx_mock.post("/v1/auth/login").mock(return_value=wrapped(pair("new-acc", "new-ref")))
    respx_mock.get("/v1/company").mock(return_value=wrapped({"name": "New", "shops_count": 1}))
    r = await authed.post(f"{URL}/connect", json={"secret_key": "new-key-456"})
    assert r.status_code == 200
    row = get_row(user.id)
    assert (row.secret_token, row.access_token, row.refresh_token) == ("new-key-456", "new-acc", "new-ref")
    assert row.account["company_name"] == "New"


async def test_disconnect(authed, connected):
    r = await authed.post(f"{URL}/disconnect")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert get_row(connected.id) is None
    assert await bz.is_connected(connected.id) is False
    assert bz.account_summary(connected.id) is None
    r = await authed.get(f"{URL}/shops")
    assert r.status_code == 409 and error_code(r) == "billz_not_connected"


async def test_disconnect_when_not_connected_is_ok(authed):
    r = await authed.post(f"{URL}/disconnect")
    assert r.status_code == 200


@pytest.mark.parametrize("path", ["/shops", "/products", "/products?q=x&page=2", "/clients", f"/clients/{C1}",
                                  "/sales", "/sales?start_date=2026-11-01", "/sales/totals"])
async def test_every_endpoint_not_connected_is_409(authed, respx_mock, path):
    r = await authed.get(f"{URL}{path}")
    assert r.status_code == 409
    assert error_code(r) == "billz_not_connected"
    assert r.json()["detail"]["message"]
    assert not respx_mock.calls  # nothing sent to BILLZ


async def test_connection_without_secret_counts_as_not_connected(authed, user, respx_mock):
    insert_connection(user.id, secret="")
    r = await authed.get(f"{URL}/shops")
    assert r.status_code == 409 and error_code(r) == "billz_not_connected"


@pytest.mark.parametrize("path", ["/shops", "/connect", "/disconnect"])
async def test_requires_auth(api, path):
    r = await (api.get(f"{URL}{path}") if path == "/shops" else api.post(f"{URL}{path}", json={"secret_key": "x"}))
    assert r.status_code == 401
