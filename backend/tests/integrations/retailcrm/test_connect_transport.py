"""connect / disconnect, the transport (headers, error mapping, retries) and the rate limiter."""

import json
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.integrations.errors import IntegrationError
from app.integrations.retailcrm import client as crm
from app.integrations.retailcrm.models import RetailcrmConnection

from .conftest import BASE, HOST, KEY

CONNECT = "/api/v1/connectors/retailcrm/connect"
KEY2 = "otherKey0987654321zyxwvuABCDEF12"
CRED_OK = {"success": True, "scopes": ["order_read", "customer_read"], "siteAccess": "access_selective",
           "sitesAvailable": ["main", "second"]}
ORDERS_EMPTY = {"success": True, "pagination": {"limit": 20, "totalCount": 0, "currentPage": 1, "totalPageCount": 0},
                "orders": []}


def _row(user_id):
    with SessionLocal() as db:
        return db.scalar(select(RetailcrmConnection).where(RetailcrmConnection.user_id == user_id))


def _code(r):
    return r.json()["detail"]["code"]


# ----------------------------------------------------------------------------- connect


async def test_connect_ok_stores_row_and_sends_key_header(authed, user, respx_mock):
    cred = respx_mock.get(f"{BASE}/api/credentials").mock(return_value=httpx.Response(200, json=CRED_OK))
    orders = respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=ORDERS_EMPTY))
    r = await authed.post(CONNECT, json={"url": "shop.retailcrm.ru/orders", "api_key": f"  {KEY} "})
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ok", "account": {"host": HOST, "sites": ["main", "second"]}}
    req = cred.calls.last.request
    assert req.headers["X-API-KEY"] == KEY
    assert req.headers["Accept"] == "application/json"
    assert "apiKey" not in str(req.url)  # the key is never put in the URL
    probe = orders.calls.last.request.url.params
    assert probe["limit"] == "20" and probe["page"] == "1"
    row = _row(user.id)
    assert row.base_url == BASE and row.api_key == KEY
    assert row.account == {"host": HOST, "sites": ["main", "second"], "scopes": ["order_read", "customer_read"]}
    assert await crm.is_connected(user.id) is True
    assert crm.account_summary(user.id) == {"host": HOST, "sites": ["main", "second"]}


async def test_connect_again_updates_the_same_row(authed, user, respx_mock):
    respx_mock.get(f"{BASE}/api/credentials").mock(return_value=httpx.Response(200, json=CRED_OK))
    respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=ORDERS_EMPTY))
    respx_mock.get("https://other.retailcrm.ru/api/credentials").mock(
        return_value=httpx.Response(200, json={"success": True, "scopes": ["order_read"], "sitesAvailable": []}))
    respx_mock.get("https://other.retailcrm.ru/api/v5/orders").mock(return_value=httpx.Response(200, json=ORDERS_EMPTY))
    assert (await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})).status_code == 200
    assert (await authed.post(CONNECT, json={"url": "other.retailcrm.ru", "api_key": KEY2})).status_code == 200
    with SessionLocal() as db:
        rows = db.scalars(select(RetailcrmConnection).where(RetailcrmConnection.user_id == user.id)).all()
    assert len(rows) == 1
    assert rows[0].base_url == "https://other.retailcrm.ru" and rows[0].api_key == KEY2


@pytest.mark.parametrize("key,code", [
    ("", "required"), ("   ", "required"), ("has space in the key 12345", "retailcrm_invalid_key"),
    ("a" * 129, "too_long"), ("tab\tkey1234567890abcdef", "retailcrm_invalid_key"),
])
async def test_connect_rejects_malformed_key_locally(authed, user, respx_mock, key, code):
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": key})
    assert r.status_code == 422
    assert r.json()["detail"]["fields"] == {"api_key": code}
    assert not key.strip() or key not in r.text  # the key is never echoed back
    assert len(respx_mock.calls) == 0
    assert _row(user.id) is None


async def test_connect_body_validation(authed):
    r = await authed.post(CONNECT, json={"url": BASE})
    assert r.status_code == 422
    r = await authed.post(CONNECT, json={"url": "x" * 301, "api_key": KEY})
    assert r.status_code == 422


@pytest.mark.parametrize(
    "status,body",
    [
        (401, {"success": False, "errorMsg": "Wrong \"apiKey\" value."}),
        (403, {"success": False, "errorMsg": "Wrong apiKey value"}),
        (403, {"success": False, "errorMsg": "Invalid API key"}),
        (401, {"success": False}),
    ],
)
async def test_connect_wrong_key_is_400_not_401(authed, user, respx_mock, status, body):
    respx_mock.get(f"{BASE}/api/credentials").mock(return_value=httpx.Response(status, json=body))
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 400  # never 401: that would log the user out of the app
    assert _code(r) == "retailcrm_invalid_key"
    assert _row(user.id) is None


@pytest.mark.parametrize(
    "status,body",
    [
        (403, {"success": False, "errorMsg": "Access denied"}),
        (400, {"success": False, "errorMsg": "Not enough rights"}),
        (200, {"success": False, "errorMsg": "Access denied to orders"}),
    ],
)
async def test_connect_key_without_order_scope_is_missing_scopes(authed, user, respx_mock, status, body):
    """An answer without a `scopes` list (older systems): the orders probe decides."""
    respx_mock.get(f"{BASE}/api/credentials").mock(
        return_value=httpx.Response(200, json={"success": True, "sitesAvailable": []}))
    respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(status, json=body))
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 400
    assert _code(r) == "retailcrm_missing_scopes"
    assert _row(user.id) is None


async def test_connect_orders_probe_other_errors_propagate(authed, user, respx_mock):
    respx_mock.get(f"{BASE}/api/credentials").mock(return_value=httpx.Response(200, json=CRED_OK))
    respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(500, json={"success": False, "errorMsg": "boom"}))
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 502
    assert _code(r) == "retailcrm_unavailable"
    assert _row(user.id) is None


async def test_connect_credentials_success_false(authed, user, respx_mock):
    respx_mock.get(f"{BASE}/api/credentials").mock(
        return_value=httpx.Response(200, json={"success": False, "errorMsg": "Bad", "errors": {"x": "y"}}))
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 400
    assert _code(r) == "retailcrm_invalid_request"
    assert "Bad" in r.json()["detail"]["message"] and "x: y" in r.json()["detail"]["message"]
    assert _row(user.id) is None


@pytest.mark.parametrize("exc", [httpx.ConnectTimeout("t"), httpx.ReadTimeout("t")])
async def test_connect_timeout_is_unavailable(authed, user, respx_mock, exc):
    respx_mock.get(f"{BASE}/api/credentials").mock(side_effect=exc)
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 504
    assert _code(r) == "retailcrm_unavailable"
    assert _row(user.id) is None


async def test_connect_network_error_is_unavailable(authed, user, respx_mock):
    respx_mock.get(f"{BASE}/api/credentials").mock(side_effect=httpx.ConnectError("refused"))
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 502
    assert _code(r) == "retailcrm_unavailable"


async def test_connect_html_page_is_wrong_address(authed, user, respx_mock):
    respx_mock.get(f"{BASE}/api/credentials").mock(return_value=httpx.Response(200, text="<html>hello</html>"))
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 400
    assert _code(r) == "retailcrm_invalid_url"
    assert _row(user.id) is None


async def test_connect_html_5xx_is_unavailable(authed, respx_mock):
    respx_mock.get(f"{BASE}/api/credentials").mock(return_value=httpx.Response(502, text="Bad gateway"))
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 502
    assert _code(r) == "retailcrm_unavailable"


async def test_connect_malformed_credentials_body(authed, user, respx_mock):
    """A JSON list instead of an object is not a success."""
    respx_mock.get(f"{BASE}/api/credentials").mock(return_value=httpx.Response(200, json=["nope"]))
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 400
    assert _code(r) == "retailcrm_invalid_request"
    assert _row(user.id) is None


async def test_connect_requires_auth(api):
    r = await api.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 401


# ----------------------------------------------------------------------------- disconnect


async def test_disconnect(authed, connected):
    r = await authed.post("/api/v1/connectors/retailcrm/disconnect")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert _row(connected.id) is None
    assert await crm.is_connected(connected.id) is False
    assert crm.account_summary(connected.id) is None
    # idempotent
    r = await authed.post("/api/v1/connectors/retailcrm/disconnect")
    assert r.status_code == 200


# ----------------------------------------------------------------------------- transport: error mapping


@pytest.mark.parametrize(
    "status,body,http,code",
    [
        (400, {"success": False, "errorMsg": "Parameter 'x' is wrong"}, 400, "retailcrm_invalid_request"),
        (400, {"success": False, "errorMsg": "Errors in the input", "errors": {"firstName": "too long"}}, 400,
         "retailcrm_invalid_request"),
        (400, {"success": False, "errors": ["e1", "e2"]}, 400, "retailcrm_invalid_request"),
        (401, {"success": False, "errorMsg": "nope"}, 400, "retailcrm_invalid_key"),
        (403, {"success": False, "errorMsg": "Access denied"}, 403, "retailcrm_forbidden"),
        (404, {"success": False, "errorMsg": "Not found"}, 404, "retailcrm_not_found"),
        (500, {"success": False, "errorMsg": "Internal"}, 502, "retailcrm_unavailable"),
        (200, {"success": False, "errorMsg": "Soft error"}, 400, "retailcrm_invalid_request"),
        (460, {"weird": True}, 400, "retailcrm_invalid_request"),
    ],
)
async def test_error_mapping(respx_mock, status, body, http, code):
    respx_mock.get(f"{BASE}/api/v5/x").mock(return_value=httpx.Response(status, json=body))
    with pytest.raises(IntegrationError) as ei:
        await crm._request(BASE, KEY, "GET", "/api/v5/x")
    assert ei.value.status_code == http
    assert ei.value.code == code
    assert ei.value.status_code != 401


def test_error_text():
    assert crm._error_text(None) == ""
    assert crm._error_text({"errorMsg": "A", "errors": {"0": "first", "name": "bad"}}) == "A; first; name: bad"
    assert crm._error_text({"errors": ["x"] * 10}) == "; ".join(["x"] * 5)
    assert len(crm._error_text({"errorMsg": "z" * 1000})) == 500


async def test_success_false_message_reaches_error(respx_mock):
    respx_mock.get(f"{BASE}/api/v5/x").mock(
        return_value=httpx.Response(400, json={"success": False, "errorMsg": "Order is not loaded",
                                               "errors": {"items": "offer not found"}}))
    with pytest.raises(IntegrationError) as ei:
        await crm._request(BASE, KEY, "GET", "/api/v5/x")
    assert "Order is not loaded" in str(ei.value) and "items: offer not found" in str(ei.value)


# ----------------------------------------------------------------------------- transport: rate limit


@pytest.mark.parametrize("limit_status", [503, 429])
async def test_rate_limit_retried_then_success(respx_mock, sleeps, limit_status):
    route = respx_mock.get(f"{BASE}/api/v5/x").mock(side_effect=[
        httpx.Response(limit_status, text="Service unavailable"),
        httpx.Response(limit_status, json={"success": False}),
        httpx.Response(200, json={"success": True, "v": 1}),
    ])
    assert await crm._request(BASE, KEY, "GET", "/api/v5/x") == {"success": True, "v": 1}
    assert route.call_count == 3
    assert sleeps[:2] == [1.0, 2.0]  # backoff between attempts


async def test_rate_limit_exhausted(respx_mock):
    route = respx_mock.get(f"{BASE}/api/v5/x").mock(return_value=httpx.Response(503, json={"success": False}))
    with pytest.raises(IntegrationError) as ei:
        await crm._request(BASE, KEY, "GET", "/api/v5/x")
    assert ei.value.code == "retailcrm_rate_limited"
    assert ei.value.status_code == 429
    assert route.call_count == 3


async def test_rate_limit_exhausted_with_html_body(respx_mock):
    respx_mock.get(f"{BASE}/api/v5/x").mock(return_value=httpx.Response(503, text="<html>busy</html>"))
    with pytest.raises(IntegrationError) as ei:
        await crm._request(BASE, KEY, "GET", "/api/v5/x")
    assert ei.value.code == "retailcrm_unavailable"


async def test_rate_limited_over_api(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(503, json={"success": False}))
    r = await authed.get("/api/v1/connectors/retailcrm/orders")
    assert r.status_code == 429
    assert _code(r) == "retailcrm_rate_limited"


async def test_host_limiter_caps_rate(monkeypatch):
    """The limiter lets `rate` calls through per second and waits for the window to slide for the next one."""
    clock = SimpleNamespace(now=100.0)
    waits: list[float] = []

    async def fake_sleep(d):
        waits.append(d)
        clock.now += d

    monkeypatch.setattr(crm, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(crm.asyncio, "sleep", fake_sleep)
    lim = crm._HostLimiter(rate=3, concurrency=2)
    for _ in range(3):
        await lim.slot()
    assert waits == []
    await lim.slot()
    assert len(waits) == 1 and 0.9 < waits[0] <= 1.02
    assert len(lim.stamps) <= 3


def test_limiter_is_per_host():
    # the conftest replaces _limiter; check the real function from the class dict-free path
    lim_a = crm._limiters.setdefault("a.example.com", crm._HostLimiter())
    assert lim_a.rate == 8 and lim_a.sem._value == 4


async def test_real_limiter_function(monkeypatch):
    import importlib

    fresh = importlib.reload  # noqa: F841 - keep a reference; we only call the original below
    original = crm.__dict__["_HostLimiter"]
    monkeypatch.undo()  # restore the module's own _limiter
    crm._limiters.clear()
    a1 = crm._limiter("a.example.com")
    a2 = crm._limiter("a.example.com")
    b = crm._limiter("b.example.com")
    assert a1 is a2 and a1 is not b and isinstance(a1, original)
    crm._limiters.clear()


# ----------------------------------------------------------------------------- form encoding


async def test_post_is_form_encoded(respx_mock):
    route = respx_mock.post(f"{BASE}/api/v5/x").mock(return_value=httpx.Response(200, json={"success": True}))
    await crm._request(BASE, KEY, "POST", "/api/v5/x", data={"order": json.dumps({"a": 1})})
    req = route.calls.last.request
    assert req.headers["content-type"].startswith("application/x-www-form-urlencoded")
    assert req.headers["X-API-KEY"] == KEY
