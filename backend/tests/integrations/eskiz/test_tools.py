"""AI tools: run through app.ai.tools.execute like the runner does; gating and approval summaries."""

import json

import httpx
import pytest

from app.ai.tools import EMPTY_RESULT, execute
from app.integrations.eskiz import integration
from app.integrations.eskiz.tools import TOOLS
from tests.integrations.eskiz.conftest import BASE, form

TOOL = {t.name: t for t in TOOLS}
GATED = {"eskiz_send_sms", "eskiz_send_batch"}
SMS = {"id": 1, "to": "998901234567", "message": "Salom " + "z" * 400, "status": "DELIVERED", "price": 50,
       "parts_count": 1}


# ----------------------------------------------------------------------------- integration contract


def test_integration_contract():
    assert integration.id == "eskiz" and integration.title == "Eskiz SMS"
    for s in (integration.prompt_scope, integration.prompt_actions, integration.prompt_hint, integration.prompt_approval):
        assert isinstance(s, str) and s.strip()
    paths = {r.path for r in integration.router.routes}
    assert paths == {f"/api/v1/connectors/eskiz/{p}" for p in
                     ("connect", "disconnect", "balance", "messages", "nicks", "templates")}
    from app.integrations import INTEGRATIONS

    assert integration in INTEGRATIONS


async def test_integration_status(user, connected):
    from tests.conftest import make_user

    assert await integration.status(connected.id) is True
    assert integration.account_summary(connected.id)["email"] == "owner@shop.uz"
    other = make_user()
    assert await integration.status(other.id) is False
    assert integration.account_summary(other.id) is None


def test_tool_list_and_gating():
    assert set(TOOL) == {
        "eskiz_balance", "eskiz_account", "eskiz_sms_history", "eskiz_sender_names", "eskiz_templates",
        "eskiz_sms_status", "eskiz_send_sms", "eskiz_send_batch",
    }
    for t in TOOLS:
        assert t.connector == "eskiz"
        assert t.schema["function"]["description"]
        if t.name in GATED:
            assert t.gated is True and t.summarize is not None
        else:
            assert t.gated is False


# ----------------------------------------------------------------------------- read tools


VALID_ARGS = {
    "eskiz_sms_status": {"message_id": "1"},
    "eskiz_send_sms": {"phone": "901234567", "text": "Hi"},
    "eskiz_send_batch": {"phones": ["901234567"], "text": "Hi"},
}


@pytest.mark.parametrize("name, args", [(n, VALID_ARGS.get(n, {})) for n in TOOL])
async def test_every_tool_not_connected(user, respx_mock, name, args):
    out = await execute(user.id, name, args)
    assert out.startswith("Error: Eskiz SMS is not connected")
    assert not respx_mock.calls


async def test_balance_tool(connected, respx_mock):
    respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=httpx.Response(200, json={"data": {"balance": 9000}}))
    assert json.loads(await execute(connected.id, "eskiz_balance", {})) == {"balance": 9000.0, "currency": "UZS"}


async def test_account_tool(connected, respx_mock):
    respx_mock.get(f"{BASE}/auth/user").mock(
        return_value=httpx.Response(200, json={"data": {"email": "owner@shop.uz", "name": "Shop", "balance": 5}})
    )
    out = json.loads(await execute(connected.id, "eskiz_account", {}))
    assert out["name"] == "Shop" and out["balance"] == 5.0


async def test_history_tool(connected, respx_mock):
    route = respx_mock.post(f"{BASE}/message/sms/get-user-messages").mock(
        return_value=httpx.Response(200, json={"data": {"result": [SMS], "current_page": 1, "last_page": 2}})
    )
    out = json.loads(await execute(connected.id, "eskiz_sms_history", {"start_date": "2026-11-01",
                                                                       "end_date": "2026-11-07", "page": 1}))
    sent = form(route.calls.last.request)
    assert sent["page_size"] == "50"
    assert sent["start_date"] == "2026-11-01 00:00" and sent["to_date"] == "2026-11-07 23:59"
    assert out["next"] == 2
    assert out["items"][0]["text"].endswith("…") and len(out["items"][0]["text"]) == 201
    assert out["items"][0]["cost"] == 50.0


async def test_history_tool_defaults_to_7_days(connected, respx_mock):
    from datetime import datetime

    route = respx_mock.post(f"{BASE}/message/sms/get-user-messages").mock(
        return_value=httpx.Response(200, json={"data": {"result": [SMS]}})
    )
    await execute(connected.id, "eskiz_sms_history", {})
    sent = form(route.calls.last.request)
    fmt = "%Y-%m-%d %H:%M"
    assert (datetime.strptime(sent["to_date"], fmt) - datetime.strptime(sent["start_date"], fmt)).days == 7


async def test_history_tool_empty(connected, respx_mock):
    respx_mock.post(f"{BASE}/message/sms/get-user-messages").mock(
        return_value=httpx.Response(200, json={"data": {"result": []}})
    )
    out = await execute(connected.id, "eskiz_sms_history", {"start_date": "2026-11-01", "end_date": "2026-11-02"})
    assert out == "No SMS were sent between 2026-11-01 00:00 and 2026-11-02 23:59 (Tashkent time)."


async def test_history_tool_bad_date(connected):
    out = await execute(connected.id, "eskiz_sms_history", {"start_date": "last monday"})
    assert out.startswith("Error: invalid arguments for eskiz_sms_history:") and "start_date: Bad date" in out


async def test_nicks_tool(connected, respx_mock):
    respx_mock.get(f"{BASE}/nick/me").mock(return_value=httpx.Response(200, json=["MyShop"]))
    assert json.loads(await execute(connected.id, "eskiz_sender_names", {})) == ["MyShop"]


async def test_nicks_tool_empty(connected, respx_mock):
    respx_mock.get(f"{BASE}/nick/me").mock(return_value=httpx.Response(200, json=[]))
    out = await execute(connected.id, "eskiz_sender_names", {})
    assert "No sender names" in out and "4546" in out


async def test_templates_tool(connected, respx_mock):
    respx_mock.get(f"{BASE}/user/templates").mock(
        return_value=httpx.Response(200, json={"result": [{"id": 1, "original_text": "Kod %d", "status": "service"}]})
    )
    out = json.loads(await execute(connected.id, "eskiz_templates", {}))
    assert out[0]["status_text"] == "approved (service)"


async def test_templates_tool_empty(connected, respx_mock):
    respx_mock.get(f"{BASE}/user/templates").mock(return_value=httpx.Response(200, json={"result": []}))
    out = await execute(connected.id, "eskiz_templates", {})
    assert out.startswith("No SMS templates") and out != EMPTY_RESULT


async def test_status_tool(connected, respx_mock):
    respx_mock.get(f"{BASE}/message/sms/status_by_id/42").mock(
        return_value=httpx.Response(200, json={"data": SMS})
    )
    assert json.loads(await execute(connected.id, "eskiz_sms_status", {"message_id": "42"}))["status"] == "DELIVERED"


async def test_status_tool_not_found(connected, respx_mock):
    respx_mock.get(f"{BASE}/message/sms/status_by_id/42").mock(return_value=httpx.Response(200, json={"data": {}}))
    out = await execute(connected.id, "eskiz_sms_status", {"message_id": "42"})
    assert out.startswith("Error: eskiz_sms_status failed:") and "not found" in out


async def test_status_tool_missing_arg(connected):
    out = await execute(connected.id, "eskiz_sms_status", {})
    assert out.startswith("Error: invalid arguments for eskiz_sms_status: message_id: required")


async def test_tool_provider_down_is_text(connected, respx_mock):
    respx_mock.get(f"{BASE}/user/get-limit").mock(side_effect=httpx.ConnectTimeout("slow"))
    out = await execute(connected.id, "eskiz_balance", {})
    assert out.startswith("Error: eskiz_balance failed:") and "unreachable" in out


async def test_tool_password_changed_is_not_connected_text(connected, respx_mock):
    respx_mock.get(f"{BASE}/user/get-limit").mock(return_value=httpx.Response(401))
    respx_mock.patch(f"{BASE}/auth/refresh").mock(return_value=httpx.Response(401))
    respx_mock.post(f"{BASE}/auth/login").mock(return_value=httpx.Response(401))
    out = await execute(connected.id, "eskiz_balance", {})
    assert out.startswith("Error: Eskiz SMS is not connected")


# ----------------------------------------------------------------------------- gated tools (impl after approval)


async def test_send_tool_impl(connected, respx_mock):
    respx_mock.get(f"{BASE}/nick/me").mock(return_value=httpx.Response(200, json=["MyShop"]))
    route = respx_mock.post(f"{BASE}/message/sms/send").mock(return_value=httpx.Response(200, json={"id": "r1"}))
    out = json.loads(await execute(connected.id, "eskiz_send_sms",
                                   {"phone": "+998 90 123 45 67", "text": "Salom", "sender": "MyShop"}))
    assert form(route.calls.last.request) == {"mobile_phone": "998901234567", "message": "Salom", "from": "MyShop"}
    assert out["request_id"] == "r1"


async def test_send_tool_refused_text(connected, respx_mock):
    respx_mock.post(f"{BASE}/message/sms/send").mock(return_value=httpx.Response(400, json={"message": "moderation"}))
    out = await execute(connected.id, "eskiz_send_sms", {"phone": "901234567", "text": "Hi", "sender": "4546"})
    assert out.startswith("Error: eskiz_send_sms failed:")
    assert "approved template" in out and "This is test from Eskiz" in out


async def test_send_tool_invalid_phone_text(connected, respx_mock):
    out = await execute(connected.id, "eskiz_send_sms", {"phone": "12345", "text": "Hi"})
    assert out.startswith("Error: invalid arguments for eskiz_send_sms:") and "Uzbek mobile" in out
    assert not respx_mock.calls


async def test_send_batch_tool_impl(connected, respx_mock):
    respx_mock.get(f"{BASE}/nick/me").mock(return_value=httpx.Response(200, json=[]))
    route = respx_mock.post(f"{BASE}/message/sms/send-batch").mock(return_value=httpx.Response(200, json={"id": "b"}))
    out = json.loads(await execute(connected.id, "eskiz_send_batch",
                                   {"phones": ["901234567", "+998901234567", "998337654321"], "text": "Aksiya"}))
    body = json.loads(route.calls.last.request.content)
    assert body["from"] == "4546"
    assert [m["to"] for m in body["messages"]] == [998901234567, 998337654321]
    assert out["recipients"] == 2


async def test_send_batch_tool_without_phones(connected, respx_mock):
    out = await execute(connected.id, "eskiz_send_batch", {"text": "Hi"})
    assert out.startswith("Error: invalid arguments for eskiz_send_batch:") and "phones: required" in out
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- approval summaries


def test_send_summary_shows_number_sender_and_full_text():
    text = "Hurmatli mijoz! " + "Batafsil ma'lumot. " * 50  # long: must not be cut
    title, detail = TOOL["eskiz_send_sms"].describe({"phone": "90 123 45 67", "text": text, "sender": "MyShop"})
    assert title == "Send an SMS via Eskiz"
    assert "To: +998901234567" in detail
    assert "From: MyShop" in detail
    assert detail.endswith(text)


def test_send_summary_default_sender_and_invalid_number():
    _, detail = TOOL["eskiz_send_sms"].describe({"phone": "12345", "text": "Hi"})
    assert "12345 (invalid number)" in detail
    assert "From: default sender" in detail


def test_batch_summary_lists_numbers():
    phones = ["901234567", "+998 33 765 43 21", "bad"]
    title, detail = TOOL["eskiz_send_batch"].describe({"phones": phones, "text": "Aksiya -20%", "sender": "MyShop"})
    assert title == "Send an SMS to 3 numbers via Eskiz"
    assert "+998901234567" in detail and "+998337654321" in detail and "bad (invalid number)" in detail
    assert "From: MyShop" in detail and detail.endswith("Aksiya -20%")


def test_batch_summary_truncates_long_lists_but_counts_all():
    phones = [f"99890{i:07d}" for i in range(45)]
    title, detail = TOOL["eskiz_send_batch"].describe({"phones": phones, "text": "Hi"})
    assert title == "Send an SMS to 45 numbers via Eskiz"
    assert "and 25 more" in detail
    assert "+998900000019" in detail and "+998900000020" not in detail


def test_batch_summary_count_matches_what_is_sent():
    # duplicates (in any spelling) are sent once: the card must not promise more recipients
    phones = ["901234567", "+998 90 123 45 67", "998901234567", "998337654321"]
    title, detail = TOOL["eskiz_send_batch"].describe({"phones": phones, "text": "Hi"})
    assert title == "Send an SMS to 2 numbers via Eskiz"
    assert detail.count("+998901234567") == 1


def test_batch_summary_string_split_like_the_sender():
    # send_batch splits a string on commas, semicolons and newlines; the card must show the same numbers
    title, detail = TOOL["eskiz_send_batch"].describe({"phones": "901234567\n998337654321", "text": "Hi"})
    assert title == "Send an SMS to 2 numbers via Eskiz"
    assert "+998901234567" in detail and "+998337654321" in detail
    assert "invalid" not in detail


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"phone": None, "text": None},
        {"phone": object(), "text": 123},
        {"phones": None},
        {"phones": 998901234567},
        {"phones": {"a": 1}},
        {"phones": [None, {}, [], 1.5]},
        {"phones": "", "text": ""},
        {"sender": ["x"]},
    ],
)
@pytest.mark.parametrize("name", sorted(GATED))
def test_describe_never_raises(name, args):
    title, detail = TOOL[name].describe(args)
    assert isinstance(title, str) and title
    assert isinstance(detail, str)
