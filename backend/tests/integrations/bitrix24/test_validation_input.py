"""Bitrix24 input validation: the SSRF guard on the webhook, request fields, query/path params and tool args.

Every invalid value must be refused before any request reaches a portal (`portal.calls == []`)."""

import json

import httpx
import pytest

from app.ai import tools as ai_tools
from app.integrations.bitrix24 import client as bx
from app.integrations.bitrix24 import integration
from tests.conftest import error_code

from .conftest import WEBHOOK, row, store

TOOLS = {t.name: t for t in integration.tools}

BASE = "/api/v1/connectors/bitrix24"


def fields(r: httpx.Response) -> dict:
    assert r.status_code == 422, r.text
    return r.json()["detail"]["fields"]


# ----------------------------------------------------------------------------- connect: static SSRF rules


@pytest.mark.parametrize("url", [
    "http://localhost/rest/1/x/",
    "https://localhost/rest/1/secrettoken123/",
    "http://acme.bitrix24.ru/rest/7/secrettoken123/",
    "https://127.0.0.1/rest/1/secrettoken123/",
    "https://0x7f.0.0.1/rest/1/secrettoken123/",
    "https://[::1]/rest/1/secrettoken123/",
    "https://169.254.169.254/rest/1/secrettoken123/",
    "https://metadata.google.internal/rest/1/secrettoken123/",
    "https://portal.local/rest/1/secrettoken123/",
    "https://acme.bitrix24.ru:8080/rest/1/secrettoken123/",
    "https://admin:pw@acme.bitrix24.ru/rest/1/secrettoken123/",
    "https://acme.bitrix24.ru@evil.com/rest/1/secrettoken123/",
    "https://acme.bitrix24.ru/rest/1/secrettoken123/?redirect=http://10.0.0.1",
    "https://acme.bitrix24.ru/rest/1/secrettoken123/#x",
    "https://acme.bitrix24.ru/bitrix/rest/1/secrettoken123/",
    "https://acme.bitrix24.ru/rest/1/short/",
    "https://acme.bitrix24.ru/rest/x/secrettoken123/",
    "https://acme.bitrix24.ru/rest/1/secret\x00token123/",
    "https://acme.bitrix24.ru/rest/1/secrettoken123/\nprofile",
    "javascript:alert(1)",
    "https://acme.bitrix24.ru/" + "a" * 2100,
    123,
    ["https://acme.bitrix24.ru/rest/1/secrettoken123/"],
])
async def test_connect_rejects_unsafe_webhook(authed, user, portal, url):
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": url})
    assert fields(r) == {"webhook_url": "bitrix24_invalid_webhook"}
    assert portal.calls == []
    assert row(user.id) is None


@pytest.mark.parametrize("url", ["", "   ", None])
async def test_connect_empty_webhook_is_required(authed, portal, url):
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": url})
    assert fields(r) == {"webhook_url": "required"}
    assert portal.calls == []


async def test_connect_extra_field_rejected(authed, portal):
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": WEBHOOK, "admin": True})
    assert fields(r) == {"admin": "invalid"}
    assert portal.calls == []


async def test_connect_error_message_is_human_and_hides_token(authed, portal):
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": "http://acme.bitrix24.ru/rest/1/topsecret999/"})
    assert "topsecret999" not in r.text


@pytest.mark.parametrize("raw, stored", [
    ("acme.bitrix24.ru/rest/7/secrettoken123", WEBHOOK),  # no scheme → https
    ("https://ACME.bitrix24.ru:443/rest/7/secrettoken123/profile.json?x=1", WEBHOOK),
])
async def test_connect_normalizes(authed, user, portal, raw, stored):
    portal.on("profile", {"ID": "7"}).on("crm.deal.list", [])
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": raw})
    assert r.status_code == 200, r.text
    assert row(user.id).webhook_url == stored


async def test_connect_self_hosted_portal_allowed(authed, user, respx_mock):
    url = "https://crm.example.uz/rest/1/a_b-C9xyz/"
    respx_mock.post(f"{url}profile.json").mock(return_value=httpx.Response(200, json={"result": {"ID": "1"}}))
    respx_mock.post(f"{url}crm.deal.list.json").mock(return_value=httpx.Response(200, json={"result": []}))
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": url})
    assert r.status_code == 200, r.text
    assert row(user.id).account["portal"] == "crm.example.uz"


# ----------------------------------------------------------------------------- connect / requests: DNS guard


@pytest.mark.parametrize("ips", [["127.0.0.1"], ["10.0.0.5"], ["169.254.169.254"], ["93.184.216.34", "192.168.1.1"], ["::1"]])
async def test_connect_host_resolving_inside_is_refused(authed, user, portal, dns, ips):
    dns["acme.bitrix24.ru"] = ips
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": WEBHOOK})
    assert r.status_code == 400
    assert error_code(r) == "bitrix24_invalid_webhook"
    assert r.json()["detail"]["field"] == "webhook_url"
    assert portal.calls == []
    assert row(user.id) is None


async def test_connect_unresolvable_host_is_a_field_error(authed, portal):
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": "https://typo.bitrx24.ru/rest/1/secrettoken123/"})
    assert r.status_code == 400
    assert error_code(r) == "bitrix24_invalid_webhook"
    assert r.json()["detail"]["field"] == "webhook_url"


async def test_stored_webhook_now_pointing_inside_is_refused(authed, connected, portal, dns):
    dns["acme.bitrix24.ru"] = ["127.0.0.1"]
    r = await authed.get(f"{BASE}/deals")
    assert r.status_code == 400
    assert error_code(r) == "bitrix24_invalid_webhook"
    assert portal.calls == []


async def test_stored_webhook_dns_outage_is_unavailable(authed, connected, portal, dns):
    del dns["acme.bitrix24.ru"]
    r = await authed.get(f"{BASE}/deals")
    assert r.status_code == 502
    assert error_code(r) == "bitrix24_unavailable"
    assert portal.calls == []


@pytest.mark.parametrize("legacy", [
    "http://crm.local/rest/1/tok/", "http://localhost/rest/1/x/", "https://10.0.0.1/rest/1/secrettoken123/",
    "https://example.uz/bitrix/rest/12/tok/",
])
async def test_stored_legacy_webhook_counts_as_not_connected(authed, user, respx_mock, legacy):
    store(user.id, url=legacy)
    assert await integration.is_connected(user.id) is False
    r = await authed.get(f"{BASE}/deals")
    assert r.status_code == 409
    assert error_code(r) == "bitrix24_not_connected"
    assert not respx_mock.calls
    out = await ai_tools.execute(user.id, "bitrix_list_deals", {})
    assert out.startswith("Error: Bitrix24 is not connected")


async def test_redirects_are_not_followed(connected, respx_mock):
    respx_mock.post(f"{WEBHOOK}crm.deal.list.json").mock(
        return_value=httpx.Response(302, headers={"Location": "http://127.0.0.1/admin"}))
    inner = respx_mock.route(host="127.0.0.1").mock(return_value=httpx.Response(200, json={"result": []}))
    with pytest.raises(bx.IntegrationError) as e:
        await bx.list_deals(connected.id)
    assert e.value.code == "bitrix24_invalid_webhook"
    assert not inner.called


async def test_dns_is_rechecked_before_every_call_after_ttl(connected, portal, dns, monkeypatch):
    from app.lib import url_guard

    clock = [1000.0]
    monkeypatch.setattr(url_guard.time, "monotonic", lambda: clock[0])
    portal.on("crm.deal.list", [])
    await bx.list_deals(connected.id)
    dns["acme.bitrix24.ru"] = ["10.0.0.1"]  # DNS rebinding
    clock[0] += url_guard.HOST_OK_TTL + 1
    with pytest.raises(bx.IntegrationError):
        await bx.list_deals(connected.id)
    assert len(portal.calls) == 1


# ----------------------------------------------------------------------------- query & path params


@pytest.mark.parametrize("params, field, code", [
    ({"q": "x" * 101}, "q", "too_long"),
    ({"q": "a\x00b"}, "q", "control_chars"),
    ({"q": "a\nb"}, "q", "control_chars"),
    ({"start": -1}, "start", "out_of_range"),
    ({"start": 1_000_001}, "start", "out_of_range"),
    ({"start": "abc"}, "start", "invalid"),
])
@pytest.mark.parametrize("path", ["/deals", "/leads"])
async def test_list_params_rejected(authed, connected, portal, path, params, field, code):
    r = await authed.get(f"{BASE}{path}", params=params)
    assert fields(r) == {field: code}
    assert portal.calls == []


async def test_list_params_edges_pass(authed, connected, portal):
    portal.on("crm.deal.list", [])
    r = await authed.get(f"{BASE}/deals", params={"q": "  " + "x" * 100 + "  ", "start": 1_000_000})
    assert r.status_code == 200, r.text
    body = portal.body("crm.deal.list")
    assert body["filter"] == {"%TITLE": "x" * 100} and body["start"] == 1_000_000
    r = await authed.get(f"{BASE}/deals", params={"q": "   "})
    assert portal.calls[-1][1]["filter"] == {}


@pytest.mark.parametrize("bad", ["abc", "0", "-1", "1.5", "1%3Fx%3D1", "1..2", "1%23", "9" * 19, "%20"])
@pytest.mark.parametrize("kind, field", [("deals", "deal_id"), ("leads", "lead_id")])
async def test_detail_id_rejected(authed, connected, portal, kind, field, bad):
    r = await authed.get(f"{BASE}/{kind}/{bad}")
    assert fields(r) == {field: "bitrix24_invalid_id"}
    assert portal.calls == []


# ----------------------------------------------------------------------------- comment body


@pytest.mark.parametrize("body, field, code", [
    ({"text": ""}, "text", "required"),
    ({"text": "   \n "}, "text", "required"),
    ({}, "text", "required"),
    ({"text": None}, "text", "required"),
    ({"text": "x" * 10_001}, "text", "too_long"),
    ({"text": "hi\x00"}, "text", "control_chars"),
    ({"text": "bell\x07"}, "text", "control_chars"),
    ({"text": {"a": 1}}, "text", "invalid"),
    ({"text": "ok", "author_id": 1}, "author_id", "invalid"),
])
async def test_comment_body_rejected(authed, connected, portal, body, field, code):
    r = await authed.post(f"{BASE}/deals/1/comments", json=body)
    assert fields(r) == {field: code}
    assert portal.calls == []


async def test_comment_edges_pass(authed, connected, portal):
    portal.on("crm.timeline.comment.add", 1)
    text = "line1\n\tline2 " + "x" * (10_000 - 13)
    r = await authed.post(f"{BASE}/leads/11/comments", json={"text": f"  {text}  "})
    assert r.status_code == 200, r.text
    assert portal.body("crm.timeline.comment.add")["fields"]["COMMENT"] == text


async def test_comment_path_id_rejected(authed, connected, portal):
    r = await authed.post(f"{BASE}/deals/1%3Fx%3D1/comments", json={"text": "hi"})
    assert fields(r) == {"entity_id": "bitrix24_invalid_id"}
    assert portal.calls == []


# ----------------------------------------------------------------------------- AI tool arguments


GARBAGE = [
    ("bitrix_list_deals", {"start": -1}, "start:"),
    ("bitrix_list_deals", {"start": "abc"}, "start:"),
    ("bitrix_list_deals", {"start": 10**9}, "start:"),
    ("bitrix_list_deals", {"start": True}, "start:"),
    ("bitrix_list_deals", {"stage_id": "NEW?x=1"}, "stage_id:"),
    ("bitrix_list_deals", {"query": "x" * 101}, "query:"),
    ("bitrix_get_deal", {"deal_id": "1/../2"}, "deal_id:"),
    ("bitrix_get_deal", {"deal_id": True}, "deal_id:"),
    ("bitrix_get_deal", {"deal_id": -5}, "deal_id:"),
    ("bitrix_get_deal", {"deal_id": "abc"}, "deal_id:"),
    ("bitrix_get_lead", {"lead_id": {"a": 1}}, "lead_id:"),
    ("bitrix_get_lead", {}, "lead_id:"),
    ("bitrix_search_contacts", {"query": ""}, "query:"),
    ("bitrix_search_contacts", {"query": "x" * 101}, "query:"),
    ("bitrix_search_contacts", {"query": "a\x00b"}, "query:"),
    ("bitrix_search_companies", {"query": ["a"]}, "query:"),
    ("bitrix_deal_stages", {"category_id": "1;DROP"}, "category_id:"),
    ("bitrix_deal_stages", {"category_id": -1}, "category_id:"),
    ("bitrix_list_tasks", {"only_mine": "maybe"}, "only_mine:"),
    ("bitrix_list_tasks", {"query": "\x1b[31m"}, "query:"),
    ("bitrix_create_lead", {"title": ""}, "title:"),
    ("bitrix_create_lead", {"title": "x" * 256}, "title:"),
    ("bitrix_create_lead", {"title": "T", "phone": "call me"}, "phone:"),
    ("bitrix_create_lead", {"title": "T", "phone": "12"}, "phone:"),
    ("bitrix_create_lead", {"title": "T", "phone": "+1234567890123456"}, "phone:"),
    ("bitrix_create_lead", {"title": "T", "email": "not-an-email"}, "email:"),
    ("bitrix_create_lead", {"title": "T", "opportunity": -1}, "opportunity:"),
    ("bitrix_create_lead", {"title": "T", "opportunity": 1e14}, "opportunity:"),
    ("bitrix_create_lead", {"title": "T", "opportunity": "NaN"}, "opportunity:"),
    ("bitrix_create_lead", {"title": "T", "opportunity": True}, "opportunity:"),
    ("bitrix_create_lead", {"title": "T", "comments": "x" * 10_001}, "comments:"),
    ("bitrix_create_lead", {"title": "T", "name": "x" * 101}, "name:"),
    ("bitrix_create_deal", {"title": "T", "currency": "US"}, "currency:"),
    ("bitrix_create_deal", {"title": "T", "currency": "usd1"}, "currency:"),
    ("bitrix_create_deal", {"title": "T", "contact_id": "x"}, "contact_id:"),
    ("bitrix_create_deal", {"title": "T", "stage_id": "a b"}, "stage_id:"),
    ("bitrix_update_deal", {"deal_id": "1"}, "Nothing to update"),
    ("bitrix_update_deal", {"deal_id": "1", "title": "", "comments": "  "}, "Nothing to update"),
    ("bitrix_update_deal", {"deal_id": "1", "opportunity": -5}, "opportunity:"),
    ("bitrix_update_deal", {"deal_id": "0", "title": "x"}, "deal_id:"),
    ("bitrix_add_comment", {"entity": "deal", "entity_id": "1", "text": ""}, "text:"),
    ("bitrix_add_comment", {"entity": "deal", "entity_id": "0", "text": "x"}, "entity_id:"),
    ("bitrix_add_comment", {"entity": "invoice", "entity_id": "1", "text": "x"}, "entity:"),
    ("bitrix_create_task", {"title": "T", "deadline": "tomorrow"}, "deadline:"),
    ("bitrix_create_task", {"title": "T", "deadline": "1999-01-01"}, "deadline:"),
    ("bitrix_create_task", {"title": "T", "deadline": "2026-13-01"}, "deadline:"),
    ("bitrix_create_task", {"title": "T", "description": "x" * 10_001}, "description:"),
    ("bitrix_create_task", "just text", ""),  # not an object: refused by Tool.check before our model
    ("bitrix_create_lead", [1, 2], ""),
]


@pytest.mark.parametrize("name, args, needle", GARBAGE)
async def test_tool_garbage_returns_text_without_calls(connected, portal, name, args, needle):
    out = await ai_tools.execute(connected.id, name, args)
    assert out.startswith(f"Error: invalid arguments for {name}: "), out
    assert needle in out
    assert portal.calls == []


@pytest.mark.parametrize("name, args, needle", GARBAGE)
def test_tool_check_refuses_before_approval_card(name, args, needle):
    tool = TOOLS[name]
    assert tool.validate is not None
    _, err = tool.check(args)
    assert err and needle in err


def test_gated_tool_check_normalises_for_the_card():
    tool = TOOLS["bitrix_create_deal"]
    args, err = tool.check({"title": " Chairs ", "currency": "usd", "opportunity": "1 500", "contact_id": 5, "x": 1})
    assert err is None
    assert args == {"title": "Chairs", "opportunity": 1500.0, "currency": "USD", "stage_id": None, "contact_id": "5",
                    "company_id": None, "comments": None}
    assert tool.describe(args) == ("Create a Bitrix24 deal", "title: Chairs\nopportunity: 1500.0\ncurrency: USD\ncontact_id: 5")
    args, err = TOOLS["bitrix_create_lead"].check({"title": "L", "phone": "+998 (90) 111-22-33"})
    assert err is None and args["phone"] == "+998901112233"


async def test_tool_errors_do_not_echo_values(connected, portal):
    out = await ai_tools.execute(connected.id, "bitrix_create_lead", {"title": "T", "phone": "SECRET-VALUE"})
    assert "SECRET-VALUE" not in out


async def test_tool_values_are_normalised(connected, portal):
    portal.on("crm.deal.add", 1).on("crm.lead.add", 2).on("crm.deal.update", True).on("tasks.task.add", {"task": {}})
    portal.on("crm.status.list", [])
    await ai_tools.execute(connected.id, "bitrix_create_deal", {
        "title": "  " + "T" * 255 + " ", "currency": " usd ", "opportunity": "1 500,50", "contact_id": 5,
        "company_id": 9.0, "stage_id": "C3:PREPARATION", "extra": "ignored"})
    assert portal.body("crm.deal.add")["fields"] == {
        "TITLE": "T" * 255, "OPPORTUNITY": 1500.5, "CURRENCY_ID": "USD", "STAGE_ID": "C3:PREPARATION",
        "CONTACT_ID": "5", "COMPANY_ID": "9"}
    await ai_tools.execute(connected.id, "bitrix_create_lead", {"title": "L", "phone": "+998 (90) 111-22-33",
                                                                "email": " d@x.uz ", "opportunity": 0})
    assert portal.body("crm.lead.add")["fields"] == {
        "TITLE": "L", "PHONE": [{"VALUE": "+998901112233", "VALUE_TYPE": "WORK"}],
        "EMAIL": [{"VALUE": "d@x.uz", "VALUE_TYPE": "WORK"}], "OPPORTUNITY": 0}
    out = json.loads(await ai_tools.execute(connected.id, "bitrix_update_deal", {"deal_id": 42, "opportunity": 0}))
    assert out == {"id": "42", "updated": ["OPPORTUNITY"]}
    await ai_tools.execute(connected.id, "bitrix_create_task", {"title": "T", "deadline": "2026-12-01"})
    assert portal.body("tasks.task.add")["fields"]["DEADLINE"] == "2026-12-01"
    await ai_tools.execute(connected.id, "bitrix_deal_stages", {"category_id": 3})
    assert portal.body("crm.status.list")["filter"] == {"ENTITY_ID": "DEAL_STAGE_3"}


async def test_list_tasks_only_mine_string_false(connected, portal):
    portal.on("tasks.task.list", {"tasks": []})
    await ai_tools.execute(connected.id, "bitrix_list_tasks", {"only_mine": "false"})
    assert portal.body("tasks.task.list")["filter"] == {"!STATUS": 5}


# ----------------------------------------------------------------------------- client keeps defensive checks


@pytest.mark.parametrize("call", [
    lambda uid: bx.get_deal(uid, "1?x=1"),
    lambda uid: bx.get_lead(uid, "../2"),
    lambda uid: bx.add_comment(uid, "deal", "-1", "x"),
    lambda uid: bx.update_deal(uid, "abc", {"title": "x"}),
    lambda uid: bx._call_url(WEBHOOK, "../../admin"),
])
async def test_client_defensive_checks(connected, portal, call):
    with pytest.raises(bx.IntegrationError) as e:
        await call(connected.id)
    assert e.value.code == "bitrix24_invalid_request"
    assert portal.calls == []
