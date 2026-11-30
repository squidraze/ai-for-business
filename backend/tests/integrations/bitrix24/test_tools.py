"""Bitrix24 AI tools, run the way the runner runs them (app.ai.tools.execute)."""

import json

import httpx
import pytest

from app.ai import tools as ai_tools
from app.integrations.bitrix24 import integration

from .conftest import PORTAL

TOOLS = {t.name: t for t in integration.tools}
READ = ["bitrix_list_deals", "bitrix_get_deal", "bitrix_list_leads", "bitrix_get_lead", "bitrix_search_contacts",
        "bitrix_search_companies", "bitrix_deal_stages", "bitrix_list_tasks"]
WRITE = ["bitrix_create_lead", "bitrix_create_deal", "bitrix_update_deal", "bitrix_add_comment", "bitrix_create_task"]
MIN_ARGS = {
    "bitrix_get_deal": {"deal_id": "1"}, "bitrix_get_lead": {"lead_id": "1"},
    "bitrix_search_contacts": {"query": "Ali"}, "bitrix_search_companies": {"query": "Acme"},
    "bitrix_create_lead": {"title": "T"}, "bitrix_create_deal": {"title": "T"},
    "bitrix_update_deal": {"deal_id": "1", "title": "x"}, "bitrix_add_comment": {"entity": "deal", "entity_id": "1", "text": "x"},
    "bitrix_create_task": {"title": "T"},
}


def run(user, name, args):
    return ai_tools.execute(user.id, name, args)


def test_tool_set_and_gating():
    assert set(TOOLS) == set(READ) | set(WRITE)
    for name in READ:
        assert TOOLS[name].gated is False, name
    for name in WRITE:
        tool = TOOLS[name]
        assert tool.gated is True, name
        assert tool.summarize is not None, name
        assert "approv" in tool.schema["function"]["description"].lower(), name


@pytest.mark.parametrize("name", WRITE)
@pytest.mark.parametrize("garbage", [{}, None, "text", [1, 2], {"title": None, "text": {"a": 1}}])
def test_describe_never_raises(name, garbage):
    title, detail = TOOLS[name].describe(garbage)
    assert isinstance(title, str) and title
    assert isinstance(detail, str)


def test_summaries_show_the_change():
    title, detail = TOOLS["bitrix_update_deal"].describe({"deal_id": "42", "stage_id": "WON", "title": "", "comments": None})
    assert title == "Update a Bitrix24 deal"
    assert detail == "deal_id: 42\nstage_id: WON"
    title, detail = TOOLS["bitrix_create_lead"].describe({"title": "New", "phone": "+998901112233", "opportunity": 0})
    assert title == "Create a Bitrix24 lead"
    assert "title: New" in detail and "phone: +998901112233" in detail and "opportunity: 0" in detail
    assert TOOLS["bitrix_add_comment"].describe({"entity": "deal", "entity_id": "1", "text": "Hi"})[1] == \
        "entity: deal\nentity_id: 1\ntext: Hi"
    assert TOOLS["bitrix_create_deal"].describe({"title": "D", "currency": "UZS"})[0] == "Create a Bitrix24 deal"
    assert "deadline: 2026-12-01" in TOOLS["bitrix_create_task"].describe({"title": "T", "deadline": "2026-12-01"})[1]


@pytest.mark.parametrize("name", READ + WRITE)
async def test_not_connected_text(user, name, portal):
    out = await run(user, name, MIN_ARGS.get(name, {}))
    assert out.startswith("Error: Bitrix24 is not connected")
    assert portal.calls == []


async def test_list_deals_tool(connected, portal):
    portal.on("crm.status.list", [])
    portal.on("crm.deal.list", [{"ID": "1", "TITLE": "Chairs", "STAGE_ID": "NEW", "OPPORTUNITY": "10"}], next=50)
    out = await run(connected, "bitrix_list_deals", {"query": "Chairs", "stage_id": "NEW", "start": "50"})
    data = json.loads(out)
    assert data["items"][0]["title"] == "Chairs"
    assert data["next"] == 50
    body = portal.body("crm.deal.list")
    assert body["filter"] == {"%TITLE": "Chairs", "STAGE_ID": "NEW"} and body["start"] == 50


async def test_list_tools_empty_text(connected, portal):
    portal.on("crm.deal.list", []).on("crm.lead.list", []).on("crm.contact.list", []).on("crm.company.list", [])
    portal.on("crm.status.list", []).on("tasks.task.list", {"tasks": []})
    for name, args in [("bitrix_list_deals", {}), ("bitrix_list_leads", {}), ("bitrix_search_contacts", {"query": "x"}),
                       ("bitrix_search_companies", {"query": "x"}), ("bitrix_deal_stages", {}), ("bitrix_list_tasks", {})]:
        assert await run(connected, name, args) == ai_tools.EMPTY_RESULT, name


async def test_get_deal_and_lead_tools(connected, portal):
    portal.on("crm.status.list", [])
    portal.on("crm.deal.get", {"ID": "1", "TITLE": "Chairs"}).on("crm.lead.get", {"ID": "2", "TITLE": "Lead"})
    portal.on("crm.timeline.comment.list", [])
    assert json.loads(await run(connected, "bitrix_get_deal", {"deal_id": 1}))["title"] == "Chairs"
    assert json.loads(await run(connected, "bitrix_get_lead", {"lead_id": 2}))["title"] == "Lead"
    assert portal.body("crm.deal.get") == {"id": "1"}


async def test_get_deal_tool_not_found_and_missing_arg(connected, portal):
    portal.on("crm.deal.get", None)
    out = await run(connected, "bitrix_get_deal", {"deal_id": "9"})
    assert out.startswith("Error: bitrix_get_deal failed") and "not found" in out
    out = await run(connected, "bitrix_get_deal", {})
    assert out.startswith("Error: invalid arguments for bitrix_get_deal: deal_id: This field is required")


async def test_list_leads_tool(connected, portal):
    portal.on("crm.status.list", [])
    portal.on("crm.lead.list", [{"ID": "3", "TITLE": "From site"}])
    data = json.loads(await run(connected, "bitrix_list_leads", {"query": "site"}))
    assert data["items"][0]["id"] == "3"


@pytest.mark.parametrize("query, filters", [
    ("Ali", [{"%LAST_NAME": "Ali"}, {"%NAME": "Ali"}]),
    ("ali@acme.uz", [{"EMAIL": "ali@acme.uz"}]),
    ("+998 (90) 111-22-33", [{"PHONE": "+998 (90) 111-22-33"}]),
])
async def test_search_contacts_filters(connected, portal, query, filters):
    portal.on("crm.contact.list", [{"ID": 5, "NAME": "Ali", "LAST_NAME": "Valiev", "COMPANY_ID": "9", "POST": "CEO",
                                    "PHONE": [{"VALUE": "+998901112233"}], "EMAIL": [{"VALUE": "ali@acme.uz"}]}])
    portal.on("crm.company.get", {"TITLE": "Acme"})
    data = json.loads(await run(connected, "bitrix_search_contacts", {"query": query}))
    assert data == [{"id": "5", "name": "Ali Valiev", "phone": "+998901112233", "email": "ali@acme.uz",
                     "position": "CEO", "company": "Acme", "url": f"{PORTAL}/crm/contact/details/5/"}]  # deduplicated
    assert [b["filter"] for m, b in portal.calls if m == "crm.contact.list"] == filters


async def test_search_companies_tool(connected, portal):
    portal.on("crm.company.list", [{"ID": "9", "TITLE": "Acme", "INDUSTRY": "IT", "PHONE": [{"VALUE": "1"}]}])
    data = json.loads(await run(connected, "bitrix_search_companies", {"query": "Ac"}))
    assert data == [{"id": "9", "title": "Acme", "phone": "1", "email": None, "industry": "IT",
                     "url": f"{PORTAL}/crm/company/details/9/"}]
    assert portal.body("crm.company.list")["filter"] == {"%TITLE": "Ac"}


async def test_list_tasks_tool(connected, portal):
    portal.on("tasks.task.list", {"tasks": [{"id": "8", "title": "Call", "status": "2", "deadline": "2026-12-01",
                                             "responsibleId": "7"}]})
    data = json.loads(await run(connected, "bitrix_list_tasks", {"query": "Call"}))
    assert data == [{"id": "8", "title": "Call", "status": "2", "deadline": "2026-12-01", "responsible_id": "7"}]
    assert portal.body("tasks.task.list")["filter"] == {"!STATUS": 5, "%TITLE": "Call", "RESPONSIBLE_ID": "7"}
    await run(connected, "bitrix_list_tasks", {"only_mine": False})
    assert portal.calls[-1][1]["filter"] == {"!STATUS": 5}


# ----------------------------------------------------------------------------- gated writes (impl called = approved)


async def test_create_lead_payload(connected, portal):
    portal.on("crm.lead.add", 77)
    out = json.loads(await run(connected, "bitrix_create_lead", {
        "title": "Website", "name": "Dilnoza Karimova", "phone": "+998901112233", "email": "d@x.uz",
        "comments": "wants chairs", "opportunity": 100}))
    assert out == {"id": "77", "url": f"{PORTAL}/crm/lead/details/77/"}
    assert portal.body("crm.lead.add") == {"fields": {
        "TITLE": "Website", "NAME": "Dilnoza", "LAST_NAME": "Karimova",
        "PHONE": [{"VALUE": "+998901112233", "VALUE_TYPE": "WORK"}], "EMAIL": [{"VALUE": "d@x.uz", "VALUE_TYPE": "WORK"}],
        "COMMENTS": "wants chairs", "OPPORTUNITY": 100}}


async def test_create_lead_minimal(connected, portal):
    portal.on("crm.lead.add", 78)
    await run(connected, "bitrix_create_lead", {"title": "Only title", "name": "Ali"})
    assert portal.body("crm.lead.add") == {"fields": {"TITLE": "Only title", "NAME": "Ali"}}


async def test_create_deal_payload(connected, portal):
    portal.on("crm.deal.add", 90)
    out = json.loads(await run(connected, "bitrix_create_deal", {
        "title": "Chairs", "opportunity": 1500, "currency": "USD", "stage_id": "NEW", "contact_id": "5",
        "company_id": "", "comments": None}))
    assert out == {"id": "90", "url": f"{PORTAL}/crm/deal/details/90/"}
    assert portal.body("crm.deal.add") == {"fields": {
        "TITLE": "Chairs", "OPPORTUNITY": 1500, "CURRENCY_ID": "USD", "STAGE_ID": "NEW", "CONTACT_ID": "5"}}


async def test_update_deal_payload(connected, portal):
    portal.on("crm.deal.update", True)
    out = json.loads(await run(connected, "bitrix_update_deal", {"deal_id": 42, "stage_id": "WON", "opportunity": 2000,
                                                                 "title": ""}))
    assert out == {"id": "42", "updated": ["STAGE_ID", "OPPORTUNITY"]}
    assert portal.body("crm.deal.update") == {"id": "42", "fields": {"STAGE_ID": "WON", "OPPORTUNITY": 2000}}


async def test_update_deal_nothing_to_update(connected, portal):
    out = await run(connected, "bitrix_update_deal", {"deal_id": "42"})
    assert out.startswith("Error: invalid arguments for bitrix_update_deal: Nothing to update")
    assert portal.calls == []


async def test_add_comment_tool(connected, portal):
    portal.on("crm.timeline.comment.add", 3)
    out = json.loads(await run(connected, "bitrix_add_comment", {"entity": "company", "entity_id": "9", "text": "Hi"}))
    assert out == {"id": "3"}
    assert portal.body("crm.timeline.comment.add") == {"fields": {"ENTITY_ID": 9, "ENTITY_TYPE": "company", "COMMENT": "Hi"}}
    out = await run(connected, "bitrix_add_comment", {"entity": "invoice", "entity_id": "9", "text": "Hi"})
    assert out.startswith("Error: invalid arguments for bitrix_add_comment: entity: Input should be 'deal'")
    out = await run(connected, "bitrix_add_comment", {"entity": "deal", "entity_id": "nine", "text": "Hi"})
    assert out.startswith("Error: invalid arguments for bitrix_add_comment: entity_id:")
    assert len(portal.calls) == 1


async def test_create_task_payload(connected, portal):
    portal.on("tasks.task.add", {"task": {"id": "12", "title": "Call"}})
    out = json.loads(await run(connected, "bitrix_create_task", {"title": "Call", "description": "about chairs",
                                                                 "deadline": "2026-12-01T18:00:00+05:00"}))
    assert out == {"id": "12", "title": "Call"}
    assert portal.body("tasks.task.add") == {"fields": {"TITLE": "Call", "RESPONSIBLE_ID": "7", "DESCRIPTION": "about chairs",
                                                        "DEADLINE": "2026-12-01T18:00:00+05:00"}}


async def test_create_task_without_account_falls_back(user, portal):
    from .conftest import store
    store(user.id, account={})
    portal.on("tasks.task.add", {})
    out = json.loads(await run(user, "bitrix_create_task", {"title": "T"}))
    assert out == {"id": "None", "title": None}
    assert portal.body("tasks.task.add") == {"fields": {"TITLE": "T", "RESPONSIBLE_ID": 1}}


async def test_provider_error_becomes_text(connected, portal):
    portal.on("crm.lead.add", response=httpx.Response(400, json={"error": "ERROR_CORE", "error_description": "bad field"}))
    out = await run(connected, "bitrix_create_lead", {"title": "x"})
    assert out == "Error: bitrix_create_lead failed: Bitrix24 crm.lead.add: bad field"
