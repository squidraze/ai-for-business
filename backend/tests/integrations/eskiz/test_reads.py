"""GET endpoints (balance, messages, nicks, templates), provider error mapping, account and status reads."""

import re
from datetime import datetime

import httpx
import pytest

from app.integrations.errors import IntegrationError
from app.integrations.eskiz import client as eskiz
from tests.conftest import error_code
from tests.integrations.eskiz.conftest import BASE, form, stored

ENDPOINTS = [
    ("get", "/api/v1/connectors/eskiz/balance"),
    ("get", "/api/v1/connectors/eskiz/messages"),
    ("get", "/api/v1/connectors/eskiz/nicks"),
    ("get", "/api/v1/connectors/eskiz/templates"),
]

# Fields of EskizSms in mobile/src/features/connectors/integrations/eskiz/eskiz.api.ts
SMS_FIELDS = {"id", "request_id", "to", "text", "status", "sender", "parts", "cost", "is_ad", "sent_at", "delivered_at"}

SMS = {
    "id": 101,
    "request_id": "c1f0-uuid",
    "to": "998901234567",
    "message": "Buyurtmangiz tayyor",
    "status": "DELIVERED",
    "nick": "MyShop",
    "parts_count": 2,
    "price": "75",
    "is_ad": False,
    "sent_at": "2026-11-29 10:00:00",
    "delivery_sm_at": "2026-11-29 10:00:05",
}


@pytest.mark.parametrize("method, path", ENDPOINTS)
async def test_not_connected_is_409(authed, method, path):
    r = await getattr(authed, method)(path)
    assert r.status_code == 409
    assert error_code(r) == "eskiz_not_connected"
    assert set(r.json()["detail"]) >= {"code", "message", "field"}


@pytest.mark.parametrize("method, path", ENDPOINTS + [("post", "/api/v1/connectors/eskiz/disconnect")])
async def test_requires_our_auth(api, method, path):
    r = await getattr(api, method)(path)
    assert r.status_code == 401


# ----------------------------------------------------------------------------- balance


async def test_balance(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/user/get-limit").mock(
        return_value=httpx.Response(200, json={"status": "success", "data": {"balance": "15000.5"}})
    )
    r = await authed.get("/api/v1/connectors/eskiz/balance")
    assert r.status_code == 200
    assert r.json() == {"balance": 15000.5, "currency": "UZS"}
    # the fresh balance is cached into the account summary (Connectors screen)
    assert eskiz.account_summary(connected.id) == {"email": "owner@shop.uz", "name": "Shop", "balance": 15000.5}


@pytest.mark.parametrize("payload", [{}, {"data": {}}, {"data": {"balance": "n/a"}}, {"data": None}])
async def test_balance_unknown(authed, connected, respx_mock, payload):
    respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=httpx.Response(200, json=payload))
    r = await authed.get("/api/v1/connectors/eskiz/balance")
    assert r.status_code == 200
    assert r.json() == {"balance": None, "currency": "UZS"}


# ----------------------------------------------------------------------------- provider error mapping


@pytest.mark.parametrize(
    "response, status, code",
    [
        (httpx.Response(400, json={"message": "Bad request"}), 400, "eskiz_invalid_request"),
        (httpx.Response(422, json={"errors": "bad"}), 400, "eskiz_invalid_request"),
        (httpx.Response(403, json={"message": "Forbidden"}), 403, "eskiz_forbidden"),
        (httpx.Response(404, json={"message": "Not found"}), 404, "eskiz_not_found"),
        (httpx.Response(500, text="boom"), 502, "eskiz_unavailable"),
        (httpx.Response(503, text=""), 502, "eskiz_unavailable"),
        (httpx.Response(200, text="<html>maintenance</html>"), 502, "eskiz_unavailable"),
    ],
)
async def test_provider_errors(authed, connected, respx_mock, response, status, code):
    respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=response)
    r = await authed.get("/api/v1/connectors/eskiz/balance")
    assert r.status_code == status
    assert error_code(r) == code


async def test_provider_message_is_passed_through(connected, respx_mock):
    respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=httpx.Response(400, json={"message": "Нет доступа"}))
    with pytest.raises(IntegrationError) as e:
        await eskiz.get_balance(connected.id)
    assert "Нет доступа" in e.value.message


@pytest.mark.parametrize("exc", [httpx.ConnectTimeout("t"), httpx.ReadTimeout("t"), httpx.RemoteProtocolError("x")])
async def test_timeouts_are_unavailable(authed, connected, respx_mock, exc):
    respx_mock.get(f"{BASE}/user/get-limit").mock(side_effect=exc)
    r = await authed.get("/api/v1/connectors/eskiz/balance")
    assert r.status_code == 502
    assert error_code(r) == "eskiz_unavailable"


async def test_rate_limit_retries_then_succeeds(authed, connected, respx_mock, sleeps):
    route = respx_mock.get(f"{BASE}/user/get-limit").mock(
        side_effect=[httpx.Response(429), httpx.Response(429), httpx.Response(200, json={"data": {"balance": 1}})]
    )
    r = await authed.get("/api/v1/connectors/eskiz/balance")
    assert r.status_code == 200
    assert route.call_count == 3
    assert sleeps == [1.0, 2.0]


async def test_rate_limit_exhausted(authed, connected, respx_mock, sleeps):
    route = respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=httpx.Response(429))
    r = await authed.get("/api/v1/connectors/eskiz/balance")
    assert r.status_code == 429
    assert error_code(r) == "eskiz_rate_limited"
    assert route.call_count == 3


@pytest.mark.parametrize(
    "response, expected",
    [
        (httpx.Response(400, json={"error": "e1"}), "e1"),
        (httpx.Response(400, json={"errors": ["e2"]}), "e2"),
        (httpx.Response(400, json={"data": "e3"}), "e3"),
        (httpx.Response(400, json={}), "{}"),
        (httpx.Response(400, json=["x"]), "['x']"),
        (httpx.Response(400, text="plain text"), "plain text"),
        (httpx.Response(400, text=""), "HTTP 400"),
    ],
)
def test_error_message_extraction(response, expected):
    assert expected in eskiz._message(response)


# ----------------------------------------------------------------------------- messages


async def test_messages_happy_path(authed, connected, respx_mock):
    route = respx_mock.post(f"{BASE}/message/sms/get-user-messages").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "current_page": 1,
                    "last_page": 3,
                    "total": 45,
                    "result": [SMS, {**SMS, "id": 102, "total_price": 300, "status": "REJECTED"}, "junk"],
                },
            },
        )
    )
    r = await authed.get("/api/v1/connectors/eskiz/messages", params={"days": 7})
    assert r.status_code == 200
    body = r.json()
    assert body["next"] == 2 and body["total"] == 45
    assert len(body["items"]) == 2
    first = body["items"][0]
    assert set(first) >= SMS_FIELDS
    assert first == {
        "id": "101",
        "request_id": "c1f0-uuid",
        "to": "998901234567",
        "text": "Buyurtmangiz tayyor",
        "status": "DELIVERED",
        "sender": "MyShop",
        "parts": 2,
        "cost": 150.0,  # price × parts
        "is_ad": False,
        "sent_at": "2026-11-29 10:00:00",
        "delivered_at": "2026-11-29 10:00:05",
    }
    assert body["items"][1]["cost"] == 300.0

    req = route.calls.last.request
    assert req.url.params["page"] == "1"
    sent = form(req)
    assert sent["page_size"] == "20" and sent["count"] == "0"
    fmt = "%Y-%m-%d %H:%M"
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", sent["start_date"])
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", sent["to_date"])
    span = datetime.strptime(sent["to_date"], fmt) - datetime.strptime(sent["start_date"], fmt)
    assert span.days == 7
    # dates are Tashkent wall clock (UTC+5)
    now_tashkent = datetime.now(eskiz.TASHKENT).replace(tzinfo=None)
    assert abs((now_tashkent - datetime.strptime(sent["to_date"], fmt)).total_seconds()) < 120


async def test_messages_page_is_passed(authed, connected, respx_mock):
    route = respx_mock.post(f"{BASE}/message/sms/get-user-messages").mock(
        return_value=httpx.Response(200, json={"data": {"current_page": 3, "last_page": 3, "result": [SMS]}})
    )
    r = await authed.get("/api/v1/connectors/eskiz/messages", params={"days": 90, "page": 3})
    assert r.json()["next"] is None
    assert route.calls.last.request.url.params["page"] == "3"


async def test_messages_next_from_next_page_url(authed, connected, respx_mock):
    respx_mock.post(f"{BASE}/message/sms/get-user-messages").mock(
        return_value=httpx.Response(200, json={"data": {"next_page_url": "https://x?page=2", "result": [SMS]}})
    )
    r = await authed.get("/api/v1/connectors/eskiz/messages")
    assert r.json()["next"] == 2


@pytest.mark.parametrize(
    "payload", [{"data": {"result": []}}, {"data": {}}, {"data": []}, {}, [], {"data": {"result": None}}]
)
async def test_messages_empty(authed, connected, respx_mock, payload):
    respx_mock.post(f"{BASE}/message/sms/get-user-messages").mock(return_value=httpx.Response(200, json=payload))
    r = await authed.get("/api/v1/connectors/eskiz/messages")
    assert r.status_code == 200
    body = r.json()
    assert body["items"] == [] and body["next"] is None


@pytest.mark.parametrize("params", [{"days": 0}, {"days": 367}, {"page": 0}, {"days": "abc"}])
async def test_messages_bad_query(authed, connected, params):
    r = await authed.get("/api/v1/connectors/eskiz/messages", params=params)
    assert r.status_code == 422


async def test_history_options(connected, respx_mock):
    route = respx_mock.post(f"{BASE}/message/sms/get-user-messages").mock(
        return_value=httpx.Response(200, json={"data": {"result": [{**SMS, "message": "x" * 300}]}})
    )
    out = await eskiz.history(
        connected.id, start="2026-11-01", end="2026-11-07", page=2, page_size=500, status="DELIVERED", text_limit=200
    )
    req = route.calls.last.request
    assert req.url.params["page"] == "2" and req.url.params["status"] == "DELIVERED"
    sent = form(req)
    assert sent["start_date"] == "2026-11-01 00:00" and sent["to_date"] == "2026-11-07 23:59"
    assert sent["page_size"] == "200"  # clamped to the API maximum
    assert out["items"][0]["text"] == "x" * 200 + "…"
    assert (out["start_date"], out["to_date"]) == ("2026-11-01 00:00", "2026-11-07 23:59")


# ----------------------------------------------------------------------------- nicks & templates


@pytest.mark.parametrize(
    "payload, expected",
    [
        (["MyShop", "4546", ""], ["MyShop", "4546"]),
        ({"data": ["MyShop"]}, ["MyShop"]),
        ([], []),
        ({"data": None}, []),
        ({}, []),
        ("weird", []),
    ],
)
async def test_nicks(authed, connected, respx_mock, payload, expected):
    respx_mock.get(f"{BASE}/nick/me").mock(return_value=httpx.Response(200, json=payload))
    r = await authed.get("/api/v1/connectors/eskiz/nicks")
    assert r.status_code == 200
    assert r.json() == {"items": expected}


async def test_templates(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/user/templates").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    {"id": 1, "original_text": "Kod: %d", "status": "service"},
                    {"id": 2, "template": "Aksiya " + "z" * 600, "status": "reklama"},
                    {"id": 3, "original_text": "Pending", "status": "inproccess"},
                    {"id": 4, "original_text": "New", "status": "weird"},
                    {"id": 5, "status": None},
                    "junk",
                ],
            },
        )
    )
    r = await authed.get("/api/v1/connectors/eskiz/templates")
    assert r.status_code == 200
    items = r.json()["items"]
    assert [t["id"] for t in items] == [1, 2, 3, 4, 5]
    assert items[0] == {"id": 1, "text": "Kod: %d", "status": "service", "status_text": "approved (service)"}
    assert items[1]["status_text"] == "approved (advertising)" and len(items[1]["text"]) == 500
    assert items[2]["status_text"] == "in review"
    assert items[3]["status_text"] == "weird"
    assert items[4]["text"] == ""


@pytest.mark.parametrize("payload", [{"result": []}, {}, [], {"result": None}])
async def test_templates_empty(authed, connected, respx_mock, payload):
    respx_mock.get(f"{BASE}/user/templates").mock(return_value=httpx.Response(200, json=payload))
    r = await authed.get("/api/v1/connectors/eskiz/templates")
    assert r.status_code == 200 and r.json() == {"items": []}


# ----------------------------------------------------------------------------- account & status


async def test_get_user_updates_account(connected, respx_mock):
    respx_mock.get(f"{BASE}/auth/user").mock(
        return_value=httpx.Response(
            200,
            json={"data": {"id": 9, "email": "new@shop.uz", "name": "New", "status": "active", "is_vip": False,
                           "balance": 42, "created_at": "2025-01-01"}},
        )
    )
    out = await eskiz.get_user(connected.id)
    assert out == {"id": 9, "email": "new@shop.uz", "name": "New", "status": "active", "is_vip": False,
                   "balance": 42.0, "created_at": "2025-01-01"}
    assert stored(connected.id).account == {"email": "new@shop.uz", "name": "New", "status": "active", "balance": 42.0}


async def test_message_status(connected, respx_mock):
    route = respx_mock.get(f"{BASE}/message/sms/status_by_id/0b9e5c1e-1a2b-4c3d-8e9f-0a1b2c3d4e5f").mock(
        return_value=httpx.Response(200, json={"status": "success", "data": SMS})
    )
    out = await eskiz.message_status(connected.id, "0b9e5c1e-1a2b-4c3d-8e9f-0a1b2c3d4e5f")
    assert route.called
    assert out["status"] == "DELIVERED" and out["cost"] == 150.0


@pytest.mark.parametrize("payload", [{"data": None}, {"data": {}}, {}, []])
async def test_message_status_not_found(connected, respx_mock, payload):
    respx_mock.get(f"{BASE}/message/sms/status_by_id/42").mock(return_value=httpx.Response(200, json=payload))
    with pytest.raises(IntegrationError) as e:
        await eskiz.message_status(connected.id, "42")
    assert e.value.code == "eskiz_not_found" and e.value.status_code == 404


async def test_message_status_provider_404(connected, respx_mock):
    respx_mock.get(f"{BASE}/message/sms/status_by_id/42").mock(return_value=httpx.Response(404, json={"message": "no"}))
    with pytest.raises(IntegrationError) as e:
        await eskiz.message_status(connected.id, "42")
    assert e.value.code == "eskiz_not_found"
