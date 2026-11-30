"""Boundary validation: the connect body, the history query and every AI tool's arguments.

Every invalid class answers 422 with the right `fields` code (HTTP) or an "Invalid arguments"
text (tools), and nothing reaches Eskiz (respx would record the call)."""

import json

import httpx
import pytest

from app.ai.tools import execute
from app.integrations.errors import IntegrationError
from app.integrations.eskiz import client as eskiz
from app.integrations.eskiz import schemas
from app.integrations.eskiz.tools import TOOLS
from tests.integrations.eskiz.conftest import BASE, EMAIL, form, token_body

CONNECT = "/api/v1/connectors/eskiz/connect"
MESSAGES = "/api/v1/connectors/eskiz/messages"
TOOL = {t.name: t for t in TOOLS}
N = "998901234567"
UUID = "0b9e5c1e-1a2b-4c3d-8e9f-0a1b2c3d4e5f"


def fields(r: httpx.Response) -> dict:
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "validation_error"
    return detail["fields"]


def long_email(total: int) -> str:
    """A syntactically valid address of exactly `total` characters (labels ≤ 63)."""
    local = "a" * 64
    domain_len = total - len(local) - 1
    labels, left = [], domain_len - 3  # room for ".uz"
    while left > 0:
        size = min(63, left)
        if left - size == 1:  # never leave a dangling 1-char remainder that needs a dot
            size -= 2
        labels.append("b" * size)
        left -= size + 1
    domain = ".".join(labels) + ".uz"
    email = f"{local}@{domain}"
    return email if len(email) == total else email[: total]


# ----------------------------------------------------------------------------- connect


@pytest.mark.parametrize(
    "email, password",
    [
        (EMAIL, "x"),  # 1-character password
        (EMAIL, "p" * schemas.PASSWORD_MAX),
        (EMAIL, "  spaces kept  "),
        (f"  {EMAIL.upper()}  ", "пароль-123"),
        (long_email(schemas.EMAIL_MAX), "x"),
    ],
)
async def test_connect_valid_edges_reach_eskiz(authed, user, respx_mock, email, password):
    login = respx_mock.post(f"{BASE}/auth/login").mock(return_value=httpx.Response(200, json=token_body("t")))
    respx_mock.get(f"{BASE}/auth/user").mock(return_value=httpx.Response(200, json={"data": {}}))
    r = await authed.post(CONNECT, json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    sent = form(login.calls.last.request)
    assert sent["email"] == email.strip()  # trimmed, case kept
    assert sent["password"] == password  # exactly as typed


@pytest.mark.parametrize(
    "body, field, code",
    [
        ({"email": "owner", "password": "x"}, "email", "invalid_email"),
        ({"email": "owner@", "password": "x"}, "email", "invalid_email"),
        ({"email": "@shop.uz", "password": "x"}, "email", "invalid_email"),
        ({"email": "owner@shop", "password": "x"}, "email", "invalid_email"),
        ({"email": "own er@shop.uz", "password": "x"}, "email", "invalid_email"),
        ({"email": "owner@shop.uz\n", "password": "x"}, None, None),  # trailing newline is whitespace: trimmed
        ({"email": "own\x00er@shop.uz", "password": "x"}, "email", "invalid_email"),
        ({"email": "a" * 250 + "@x.uz", "password": "x"}, "email", "invalid_email"),
        ({"email": 123, "password": "x"}, "email", "invalid"),
        ({"email": None, "password": "x"}, "email", "required"),
        ({"password": "x"}, "email", "required"),
        ({"email": EMAIL}, "password", "required"),
        ({"email": EMAIL, "password": ""}, "password", "required"),
        ({"email": EMAIL, "password": "p" * (schemas.PASSWORD_MAX + 1)}, "password", "too_long"),
        ({"email": EMAIL, "password": "pa\x00ss"}, "password", "control_chars"),
        ({"email": EMAIL, "password": "pa\nss"}, "password", "control_chars"),
        ({"email": EMAIL, "password": "pa\tss"}, "password", "control_chars"),
        ({"email": EMAIL, "password": 12345678}, "password", "invalid"),
        ({"email": EMAIL, "password": "x", "token": "t"}, "token", "invalid"),
    ],
)
async def test_connect_invalid_never_calls_eskiz(authed, user, respx_mock, body, field, code):
    if field is None:
        respx_mock.post(f"{BASE}/auth/login").mock(return_value=httpx.Response(200, json=token_body("t")))
        respx_mock.get(f"{BASE}/auth/user").mock(return_value=httpx.Response(200, json={"data": {}}))
        r = await authed.post(CONNECT, json=body)
        assert r.status_code == 200
        return
    r = await authed.post(CONNECT, json=body)
    assert fields(r).get(field) == code
    assert not respx_mock.calls


async def test_connect_error_never_echoes_the_password(authed, respx_mock):
    secret = "Sup3r\x00Secret"
    r = await authed.post(CONNECT, json={"email": EMAIL, "password": secret})
    assert "Sup3r" not in r.text


# ----------------------------------------------------------------------------- history query


def _history_route(respx_mock):
    return respx_mock.post(f"{BASE}/message/sms/get-user-messages").mock(
        return_value=httpx.Response(200, json={"data": {"result": []}})
    )


@pytest.mark.parametrize(
    "params, start, end",
    [
        ({"days": 1}, None, None),
        ({"days": 366}, None, None),
        ({"page": 1000}, None, None),
        ({"start_date": "2026-01-01", "end_date": "2026-12-31"}, "2026-01-01 00:00", "2026-12-31 23:59"),  # 366 d
        ({"start_date": "2026-11-01 08:30", "end_date": "2026-11-01 08:30"}, "2026-11-01 08:30", "2026-11-01 08:30"),
        ({"start_date": " 2026-11-01T08:30 ", "end_date": "2026-11-02"}, "2026-11-01 08:30", "2026-11-02 23:59"),
        ({"end_date": "2026-11-10", "days": 5}, "2026-11-05 23:59", "2026-11-10 23:59"),
    ],
)
async def test_messages_valid_edges(authed, connected, respx_mock, params, start, end):
    route = _history_route(respx_mock)
    r = await authed.get(MESSAGES, params=params)
    assert r.status_code == 200, r.text
    sent = form(route.calls.last.request)
    if start:
        assert (sent["start_date"], sent["to_date"]) == (start, end)
    assert route.calls.last.request.url.params["page"] == str(params.get("page", 1))


@pytest.mark.parametrize(
    "params, field, code",
    [
        ({"days": 0}, "days", "out_of_range"),
        ({"days": -1}, "days", "out_of_range"),
        ({"days": 367}, "days", "out_of_range"),
        ({"days": "abc"}, "days", "invalid"),
        ({"days": "1.5"}, "days", "invalid"),
        ({"days": "9" * 50}, "days", "invalid"),
        ({"page": 0}, "page", "out_of_range"),
        ({"page": 1001}, "page", "out_of_range"),
        ({"page": "x"}, "page", "invalid"),
        ({"start_date": "yesterday"}, "start_date", "invalid_date"),
        ({"start_date": "2026-13-01"}, "start_date", "invalid_date"),
        ({"start_date": "2026-02-30"}, "start_date", "invalid_date"),
        ({"start_date": "01.11.2026"}, "start_date", "invalid_date"),
        ({"start_date": "2026-11-01 25:00"}, "start_date", "invalid_date"),
        ({"start_date": "2026-11-01&page=5"}, "start_date", "invalid_date"),
        ({"start_date": "1999-01-01", "end_date": "1999-02-01"}, "start_date", "invalid_date"),
        ({"end_date": "2026-11-01'; drop"}, "end_date", "invalid_date"),
        ({"start_date": "2026-11-07", "end_date": "2026-11-01"}, "start_date", "eskiz_date_range"),
        ({"start_date": "2099-01-01"}, "start_date", "eskiz_date_range"),  # future start, end = now
        ({"start_date": "2025-01-01", "end_date": "2026-11-01"}, "start_date", "eskiz_range_too_long"),
        ({"start_date": "2026-01-01", "end_date": "2027-01-02"}, "start_date", "eskiz_range_too_long"),
    ],
)
async def test_messages_invalid_query_never_calls_eskiz(authed, connected, respx_mock, params, field, code):
    r = await authed.get(MESSAGES, params=params)
    assert fields(r).get(field) == code
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- AI tools


async def _no_call(connected_id, respx_mock, name, args) -> str:
    out = await execute(connected_id, name, args)
    assert out.startswith(f"Error: invalid arguments for {name}: "), out
    assert not respx_mock.calls
    return out


@pytest.mark.parametrize("name", ["eskiz_balance", "eskiz_account", "eskiz_sender_names", "eskiz_templates"])
async def test_no_arg_tools_refuse_unknown_args(connected, respx_mock, name):
    out = await _no_call(connected.id, respx_mock, name, {"limit": 5})
    assert "limit: unexpected argument" in out


@pytest.mark.parametrize(
    "args, needle",
    [
        ({"days": 0}, "days"),
        ({"days": -5}, "days"),
        ({"days": 367}, "days"),
        ({"days": "lots"}, "days"),
        ({"days": True}, "days"),
        ({"days": 1.5}, "days"),
        ({"page": 0}, "page"),
        ({"page": 1001}, "page"),
        ({"page": [1]}, "page"),
        ({"start_date": "2026-13-01"}, "start_date"),
        ({"start_date": 20261101}, "start_date"),
        ({"start_date": "2026-11-01" + "x" * 5000}, "start_date"),
        ({"start_date": "2026-11-07", "end_date": "2026-11-01"}, "start_date"),
        ({"start_date": "2020-01-01", "end_date": "2026-01-01"}, "start_date"),
        ({"status": "DELIVERED"}, "status: unexpected argument"),
    ],
)
async def test_history_tool_garbage(connected, respx_mock, args, needle):
    out = await _no_call(connected.id, respx_mock, "eskiz_sms_history", args)
    assert needle in out


async def test_history_tool_accepts_numeric_strings_and_edges(connected, respx_mock):
    route = _history_route(respx_mock)
    await execute(connected.id, "eskiz_sms_history", {"days": "366", "page": "1000"})
    assert route.calls.last.request.url.params["page"] == "1000"


@pytest.mark.parametrize(
    "message_id",
    ["", "   ", "abc", "../42", "42/../../auth/user", "42?x=1", "42#x", "-1", "1" * 21, "1.5",
     "{" + UUID + "}", "urn:uuid:" + UUID, UUID.replace("-", ""), UUID + "x", True, None, ["42"], {"id": 42}],
)
async def test_status_tool_garbage(connected, respx_mock, message_id):
    await _no_call(connected.id, respx_mock, "eskiz_sms_status", {"message_id": message_id})


@pytest.mark.parametrize("message_id, path", [(42, "42"), (" 7 ", "7"), (UUID.upper(), UUID), ("9" * 20, "9" * 20)])
async def test_status_tool_valid_ids(connected, respx_mock, message_id, path):
    route = respx_mock.get(f"{BASE}/message/sms/status_by_id/{path}").mock(
        return_value=httpx.Response(200, json={"data": {"id": 1, "status": "DELIVERED"}})
    )
    out = await execute(connected.id, "eskiz_sms_status", {"message_id": message_id})
    assert route.called and json.loads(out)["status"] == "DELIVERED"


async def test_client_status_rejects_path_injection(connected, respx_mock):
    with pytest.raises(IntegrationError) as e:
        await eskiz.message_status(connected.id, "../auth/user")
    assert e.value.code == "eskiz_invalid_sms_id"
    assert not respx_mock.calls


@pytest.mark.parametrize(
    "args, needle",
    [
        ({"phone": "12345", "text": "Hi"}, "phone"),
        ({"phone": "+998" + " " * 40 + "901234567", "text": "Hi"}, "phone"),
        ({"phone": "9" * 5000, "text": "Hi"}, "phone"),
        ({"phone": ["901234567"], "text": "Hi"}, "phone"),
        ({"phone": True, "text": "Hi"}, "phone"),
        ({"phone": "901234567"}, "text: required"),
        ({"phone": "901234567", "text": ""}, "text"),
        ({"phone": "901234567", "text": " \n\t "}, "text"),
        ({"phone": "901234567", "text": "x" * (eskiz.MAX_TEXT + 1)}, "text"),
        ({"phone": "901234567", "text": "Hi\x00there"}, "text"),
        ({"phone": "901234567", "text": "Hi\x1b[31m"}, "text"),
        ({"phone": "901234567", "text": "Hi\tthere"}, "text"),
        ({"phone": "901234567", "text": {"a": 1}}, "text"),
        ({"phone": "901234567", "text": "Hi", "sender": "../nick"}, "sender"),
        ({"phone": "901234567", "text": "Hi", "sender": "a" * 21}, "sender"),
        ({"phone": "901234567", "text": "Hi", "sender": "Shop\nBank"}, "sender"),
        ({"phone": "901234567", "text": "Hi", "sender": ["MyShop"]}, "sender"),
        ({"phone": "901234567", "text": "Hi", "dispatch_id": 5}, "dispatch_id: unexpected argument"),
    ],
)
async def test_send_tool_garbage(connected, respx_mock, args, needle):
    out = await _no_call(connected.id, respx_mock, "eskiz_send_sms", args)
    assert needle in out


def _numbers(n: int) -> list[str]:
    return [f"99890{i:07d}" for i in range(n)]


@pytest.mark.parametrize(
    "args, needle",
    [
        ({"phones": _numbers(101), "text": "Hi"}, "Too many recipients"),
        ({"phones": [N] * (schemas.PHONES_RAW_MAX + 1), "text": "Hi"}, "Too many recipients"),
        ({"phones": "901234567," * 1000, "text": "Hi"}, "Too many recipients"),
        ({"phones": [N, "12345", "bad"], "text": "Hi"}, "12345, bad"),
        ({"phones": [N, {"to": N}], "text": "Hi"}, "phones"),
        ({"phones": [N, True], "text": "Hi"}, "phones"),
        ({"phones": [], "text": "Hi"}, "No phone numbers"),
        ({"phones": ["", None, "  "], "text": "Hi"}, "No phone numbers"),
        ({"phones": {"a": N}, "text": "Hi"}, "phones"),
        ({"phones": 998901234567, "text": "Hi"}, "phones"),
        ({"text": "Hi"}, "phones: required"),
        ({"phones": [N], "text": "x" * (eskiz.MAX_TEXT + 1)}, "text"),
        ({"phones": [N], "text": "Hi\x07"}, "text"),
        ({"phones": [N], "text": "Hi", "sender": "<script>"}, "sender"),
    ],
)
async def test_send_batch_tool_garbage(connected, respx_mock, args, needle):
    out = await _no_call(connected.id, respx_mock, "eskiz_send_batch", args)
    assert needle in out


async def test_send_tool_valid_edges(connected, respx_mock):
    route = respx_mock.post(f"{BASE}/message/sms/send").mock(return_value=httpx.Response(200, json={"id": "r"}))
    text = ("Salom!\r\nBuyurtma tayyor." + "я" * eskiz.MAX_TEXT)[: eskiz.MAX_TEXT + 1]  # CRLF → LF: exactly MAX
    await execute(connected.id, "eskiz_send_sms", {"phone": 901234567, "text": text, "sender": "4546"})
    sent = form(route.calls.last.request)
    assert sent["mobile_phone"] == N
    assert sent["message"].startswith("Salom!\nBuyurtma") and len(sent["message"]) == eskiz.MAX_TEXT


async def test_send_batch_tool_exactly_100_distinct(connected, respx_mock):
    route = respx_mock.post(f"{BASE}/message/sms/send-batch").mock(return_value=httpx.Response(200, json={}))
    numbers = _numbers(100)
    await execute(connected.id, "eskiz_send_batch",
                  {"phones": numbers + ["+" + n for n in numbers], "text": "Hi", "sender": "4546"})
    assert len(json.loads(route.calls.last.request.content)["messages"]) == 100


async def test_send_tool_unregistered_sender_is_text_and_not_sent(connected, respx_mock):
    respx_mock.get(f"{BASE}/nick/me").mock(return_value=httpx.Response(200, json=["MyShop"]))
    send = respx_mock.post(f"{BASE}/message/sms/send")
    out = await execute(connected.id, "eskiz_send_sms", {"phone": N, "text": "Hi", "sender": "SberBank"})
    assert out.startswith("Error: eskiz_send_sms failed:") and "not a sender name" in out and "MyShop" in out
    assert not send.called


@pytest.mark.parametrize("args", [None, [], "phone=1", 5])
async def test_tool_args_not_an_object(connected, args):
    with pytest.raises(IntegrationError) as e:
        schemas.parse_args(schemas.SendArgs, args)
    assert e.value.code == "eskiz_invalid_request"


# ----------------------------------------------------------------------------- approval card


def test_gated_check_refuses_garbage_before_any_card():
    for name, args in [
        ("eskiz_send_sms", {"phone": N, "text": "x" * (eskiz.MAX_TEXT + 1)}),
        ("eskiz_send_sms", {"phone": "12345", "text": "Hi"}),
        ("eskiz_send_batch", {"phones": _numbers(101), "text": "Hi"}),
        ("eskiz_send_batch", {"phones": [N], "text": "Hi", "sender": "../x"}),
    ]:
        _, error = TOOL[name].check(args)
        assert error and error.startswith(f"Error: invalid arguments for {name}: "), error


def test_gated_check_normalises_args_for_the_card():
    args, error = TOOL["eskiz_send_sms"].check({"phone": "+998 (90) 123-45-67", "text": "  Salom\r\nDo'kon  "})
    assert error is None
    assert args == {"phone": N, "text": "Salom\nDo'kon"}
    _, detail = TOOL["eskiz_send_sms"].describe(args)
    assert "To: +998901234567" in detail

    args, error = TOOL["eskiz_send_batch"].check(
        {"phones": "901234567; +998 33 765 43 21, 998901234567", "text": "Hi", "sender": " MyShop "}
    )
    assert error is None
    assert args == {"phones": [N, "998337654321"], "text": "Hi", "sender": "MyShop"}
    title, _ = TOOL["eskiz_send_batch"].describe(args)
    assert title == "Send an SMS to 2 numbers via Eskiz"


@pytest.mark.parametrize("name", sorted(TOOL))
def test_every_tool_has_a_validator(name):
    assert TOOL[name].validate is not None


# ----------------------------------------------------------------------------- messages


def test_field_messages_registered():
    from app.lib.errors import FIELD_MESSAGES

    for code in ("eskiz_too_many_recipients", "eskiz_invalid_sender", "eskiz_unknown_sender",
                 "eskiz_invalid_sms_id", "eskiz_date_range", "eskiz_range_too_long"):
        assert FIELD_MESSAGES.get(code)
