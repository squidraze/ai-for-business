"""send_sms / send_batch: payloads, sender choice, validation before any HTTP, refused sends."""

import json

import httpx
import pytest

from app.integrations.errors import IntegrationError, NotConnected
from app.integrations.eskiz import client as eskiz
from tests.integrations.eskiz.conftest import BASE, bearer, form

SEND = f"{BASE}/message/sms/send"
BATCH = f"{BASE}/message/sms/send-batch"
NICKS = f"{BASE}/nick/me"


def nicks(respx_mock, payload=("MyShop",), status=200):
    return respx_mock.get(NICKS).mock(return_value=httpx.Response(status, json=list(payload)))


# ----------------------------------------------------------------------------- single


async def test_send_sms_payload(connected, respx_mock):
    nicks(respx_mock)
    route = respx_mock.post(SEND).mock(
        return_value=httpx.Response(200, json={"id": "req-uuid", "message": "Waiting for SMS provider", "status": "waiting"})
    )
    out = await eskiz.send_sms(connected.id, "+998 (90) 123-45-67", "  Buyurtmangiz tayyor  ")

    req = route.calls.last.request
    assert bearer(req) == "Bearer tok-1"
    assert req.headers["content-type"].startswith("application/x-www-form-urlencoded")
    assert form(req) == {"mobile_phone": "998901234567", "message": "Buyurtmangiz tayyor", "from": "MyShop"}
    assert out == {"request_id": "req-uuid", "status": "waiting", "message": "Waiting for SMS provider",
                   "to": "998901234567", "sender": "MyShop"}


async def test_explicit_sender_is_checked_against_nicks(connected, respx_mock):
    lookup = nicks(respx_mock, ("MyShop", "Brand"))
    route = respx_mock.post(SEND).mock(return_value=httpx.Response(200, json={"id": "r"}))
    out = await eskiz.send_sms(connected.id, "901234567", "Hi", sender="  brand  ")
    assert lookup.called
    assert form(route.calls.last.request)["from"] == "Brand"  # the registered spelling
    assert out["sender"] == "Brand"


async def test_default_sender_skips_nick_lookup(connected, respx_mock):
    lookup = respx_mock.get(NICKS)
    route = respx_mock.post(SEND).mock(return_value=httpx.Response(200, json={"id": "r"}))
    await eskiz.send_sms(connected.id, "901234567", "Hi", sender=" 4546 ")
    assert not lookup.called
    assert form(route.calls.last.request)["from"] == "4546"


async def test_unregistered_sender_is_refused_before_sending(connected, respx_mock):
    nicks(respx_mock, ("MyShop",))
    send = respx_mock.post(SEND)
    batch = respx_mock.post(BATCH)
    with pytest.raises(IntegrationError) as e:
        await eskiz.send_sms(connected.id, "901234567", "Hi", sender="Bank")
    assert e.value.code == "eskiz_unknown_sender" and e.value.field == "sender"
    assert "MyShop" in e.value.message and "4546" in e.value.message
    with pytest.raises(IntegrationError) as e:
        await eskiz.send_batch(connected.id, ["901234567"], "Hi", sender="Bank")
    assert e.value.code == "eskiz_unknown_sender"
    assert not send.called and not batch.called


async def test_explicit_sender_when_nicks_unavailable_is_not_sent(connected, respx_mock):
    respx_mock.get(NICKS).mock(return_value=httpx.Response(500))
    send = respx_mock.post(SEND)
    with pytest.raises(IntegrationError) as e:
        await eskiz.send_sms(connected.id, "901234567", "Hi", sender="MyShop")
    assert e.value.code == "eskiz_unavailable"
    assert not send.called


@pytest.mark.parametrize(
    "response",
    [httpx.Response(200, json=[]), httpx.Response(500), httpx.Response(403, json={"message": "no"})],
)
async def test_default_sender_when_no_nicks(connected, respx_mock, response):
    respx_mock.get(NICKS).mock(return_value=response)
    route = respx_mock.post(SEND).mock(return_value=httpx.Response(200, json={"id": "r"}))
    await eskiz.send_sms(connected.id, "901234567", "Hi")
    assert form(route.calls.last.request)["from"] == eskiz.DEFAULT_SENDER == "4546"


async def test_send_non_dict_answer(connected, respx_mock):
    respx_mock.post(SEND).mock(return_value=httpx.Response(200, json=["ok"]))
    out = await eskiz.send_sms(connected.id, "901234567", "Hi", sender="4546")
    assert out["request_id"] is None and out["to"] == "998901234567"


@pytest.mark.parametrize(
    "phone, text, code",
    [
        ("12345", "Hi", "eskiz_invalid_phone"),
        ("+7 901 234 56 78", "Hi", "eskiz_invalid_phone"),
        ("901234567", "", "eskiz_empty_message"),
        ("901234567", "   ", "eskiz_empty_message"),
        ("901234567", "x" * 1001, "eskiz_message_too_long"),
    ],
)
async def test_send_validation_happens_before_http(connected, respx_mock, phone, text, code):
    with pytest.raises(IntegrationError) as e:
        await eskiz.send_sms(connected.id, phone, text, sender="4546")
    assert e.value.code == code and e.value.status_code == 400
    assert not respx_mock.calls


async def test_refused_send_carries_template_hint(connected, respx_mock):
    respx_mock.post(SEND).mock(
        return_value=httpx.Response(400, json={"status": "error", "message": "Этот смс текст не прошел модерацию"})
    )
    with pytest.raises(IntegrationError) as e:
        await eskiz.send_sms(connected.id, "901234567", "Free text", sender="4546")
    assert e.value.code == "eskiz_send_failed" and e.value.status_code == 400
    msg = e.value.message
    assert "не прошел модерацию" in msg  # Eskiz's own reason
    assert "approved template" in msg
    for t in eskiz.TEST_TEXTS:
        assert t in msg


@pytest.mark.parametrize(
    "response, code",
    [
        (httpx.Response(403, json={"message": "no"}), "eskiz_forbidden"),
        (httpx.Response(500), "eskiz_unavailable"),
    ],
)
async def test_other_send_errors_are_not_rewritten(connected, respx_mock, response, code):
    respx_mock.post(SEND).mock(return_value=response)
    with pytest.raises(IntegrationError) as e:
        await eskiz.send_sms(connected.id, "901234567", "Hi", sender="4546")
    assert e.value.code == code


async def test_send_401_refreshes_and_resends_once(connected, respx_mock):
    route = respx_mock.post(SEND).mock(side_effect=[httpx.Response(401), httpx.Response(200, json={"id": "r"})])
    respx_mock.patch(f"{BASE}/auth/refresh").mock(
        return_value=httpx.Response(200, json={"data": {"token": "tok-2"}})
    )
    await eskiz.send_sms(connected.id, "901234567", "Hi", sender="4546")
    assert route.call_count == 2
    assert bearer(route.calls.last.request) == "Bearer tok-2"


async def test_send_not_connected(user, respx_mock):
    with pytest.raises(NotConnected):
        await eskiz.send_sms(user.id, "901234567", "Hi", sender="4546")


# ----------------------------------------------------------------------------- batch


async def test_send_batch_payload(connected, respx_mock):
    nicks(respx_mock)
    route = respx_mock.post(BATCH).mock(return_value=httpx.Response(200, json={"id": "batch-uuid", "message": "Waiting"}))
    phones = ["+998 90 123 45 67", "33 765 43 21", "998901234567", "00998990000000"]

    out = await eskiz.send_batch(connected.id, phones, " Aksiya! ")

    req = route.calls.last.request
    assert req.headers["content-type"].startswith("application/json")
    body = json.loads(req.content)
    assert body["from"] == "MyShop"
    assert isinstance(body["dispatch_id"], int) and 0 <= body["dispatch_id"] < 2_000_000_000
    assert body["messages"] == [
        {"user_sms_id": "fb0", "to": 998901234567, "text": "Aksiya!"},
        {"user_sms_id": "fb1", "to": 998337654321, "text": "Aksiya!"},
        {"user_sms_id": "fb2", "to": 998990000000, "text": "Aksiya!"},
    ]
    assert out == {"request_id": "batch-uuid", "dispatch_id": body["dispatch_id"], "status": "Waiting",
                   "recipients": 3, "sender": "MyShop"}


async def test_send_batch_100_ids_are_unique_and_short(connected, respx_mock):
    route = respx_mock.post(BATCH).mock(return_value=httpx.Response(200, json={}))
    numbers = [f"99890{i:07d}" for i in range(100)]
    out = await eskiz.send_batch(connected.id, numbers, "Hi", sender="4546")
    msgs = json.loads(route.calls.last.request.content)["messages"]
    ids = [m["user_sms_id"] for m in msgs]
    assert len(ids) == len(set(ids)) == 100
    assert all(len(i) <= 12 for i in ids)
    assert out["recipients"] == 100 and out["request_id"] is None


async def test_send_batch_accepts_a_string(connected, respx_mock):
    route = respx_mock.post(BATCH).mock(return_value=httpx.Response(200, json={}))
    await eskiz.send_batch(connected.id, "901234567\n998337654321; 99 000 00 00", "Hi", sender="4546")
    assert [m["to"] for m in json.loads(route.calls.last.request.content)["messages"]] == [
        998901234567, 998337654321, 998990000000,
    ]


@pytest.mark.parametrize(
    "phones, text, code",
    [
        ([f"99890{i:07d}" for i in range(101)], "Hi", "eskiz_too_many_recipients"),
        (["901234567", "bad"], "Hi", "eskiz_invalid_phone"),
        ([], "Hi", "eskiz_invalid_request"),
        (None, "Hi", "eskiz_invalid_request"),
        (["901234567"], "", "eskiz_empty_message"),
        (["901234567"], "x" * 1001, "eskiz_message_too_long"),
    ],
)
async def test_send_batch_validation_before_http(connected, respx_mock, phones, text, code):
    with pytest.raises(IntegrationError) as e:
        await eskiz.send_batch(connected.id, phones, text, sender="4546")
    assert e.value.code == code
    assert not respx_mock.calls


async def test_send_batch_refused(connected, respx_mock):
    respx_mock.post(BATCH).mock(return_value=httpx.Response(422, json={"message": "Template not found"}))
    with pytest.raises(IntegrationError) as e:
        await eskiz.send_batch(connected.id, ["901234567"], "Hi", sender="4546")
    assert e.value.code == "eskiz_send_failed"
    assert "Template not found" in e.value.message and "approved template" in e.value.message


async def test_send_batch_unavailable_not_rewritten(connected, respx_mock):
    respx_mock.post(BATCH).mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(IntegrationError) as e:
        await eskiz.send_batch(connected.id, ["901234567"], "Hi", sender="4546")
    assert e.value.code == "eskiz_unavailable"
