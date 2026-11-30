"""Bitrix24 HTTP endpoints: connect / disconnect, deals and leads, detail, comments."""

import httpx
import pytest

from app.integrations.bitrix24 import client as bx
from app.integrations.bitrix24 import integration
from tests.conftest import error_code

from .conftest import PORTAL, WEBHOOK, row, store

BASE = "/api/v1/connectors/bitrix24"

DEAL = {
    "ID": "42", "TITLE": "Office chairs", "STAGE_ID": "PREPARATION", "CATEGORY_ID": "0",
    "OPPORTUNITY": "1500.00", "CURRENCY_ID": "USD", "CONTACT_ID": "5", "COMPANY_ID": "9",
    "ASSIGNED_BY_ID": "7", "DATE_CREATE": "2026-11-01T10:00:00+05:00", "DATE_MODIFY": "2026-11-02T10:00:00+05:00",
    "COMMENTS": "VIP",
}
LEAD = {
    "ID": "11", "TITLE": "Website request", "STATUS_ID": "NEW", "NAME": "Dilnoza", "LAST_NAME": "Karimova",
    "PHONE": [{"VALUE": "+998901112233", "VALUE_TYPE": "WORK"}], "EMAIL": [{"VALUE": "d@example.uz", "VALUE_TYPE": "WORK"}],
    "OPPORTUNITY": "", "CURRENCY_ID": "UZS", "ASSIGNED_BY_ID": None, "SOURCE_ID": "WEB",
    "DATE_CREATE": "2026-11-03T09:00:00+05:00", "DATE_MODIFY": None, "COMMENTS": "",
}
DEAL_KEYS = {"id", "title", "stage_id", "stage_name", "opportunity", "currency", "contact_name", "company_title",
             "assigned_name", "date_create", "date_modify", "comments_text", "url"}
LEAD_KEYS = {"id", "title", "status_id", "status_name", "name", "phone", "email", "opportunity", "currency",
             "assigned_name", "source", "date_create", "date_modify", "comments_text", "url"}


def stages(portal):
    portal.on("crm.status.list", fn=lambda body: httpx.Response(200, json={"result": {
        "DEAL_STAGE": [{"STATUS_ID": "NEW", "NAME": "New"}, {"STATUS_ID": "PREPARATION", "NAME": "Preparing"}],
        "DEAL_STAGE_3": [{"STATUS_ID": "C3:NEW", "NAME": "Wholesale new"}],
        "STATUS": [{"STATUS_ID": "NEW", "NAME": "Unprocessed"}],
        "SOURCE": [{"STATUS_ID": "WEB", "NAME": "Website"}],
    }.get(body["filter"]["ENTITY_ID"], [])}))


# ----------------------------------------------------------------------------- integration object


def test_integration_contract():
    assert integration.id == "bitrix24"
    assert integration.title == "Bitrix24"
    for s in (integration.prompt_scope, integration.prompt_actions, integration.prompt_hint, integration.prompt_approval):
        assert s.strip()
    paths = {r.path for r in integration.router.routes}
    assert paths and all(p.startswith(BASE) for p in paths)
    assert len(integration.tools) == 13
    assert all(t.connector == "bitrix24" for t in integration.tools)


async def test_status_connected_and_not(user):
    assert await integration.is_connected(user.id) is False
    assert integration.account_summary(user.id) is None
    store(user.id)
    assert await integration.status(user.id) is True
    assert integration.account_summary(user.id)["portal"] == "acme.bitrix24.ru"


async def test_requires_auth(api):
    r = await api.get(f"{BASE}/deals")
    assert r.status_code == 401


# ----------------------------------------------------------------------------- connect


async def test_connect_ok_stores_row(authed, user, portal):
    portal.on("profile", {"ID": "7", "NAME": "Ali", "LAST_NAME": "Valiev", "EMAIL": "ali@acme.uz"})
    portal.on("crm.deal.list", [])
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": WEBHOOK + "profile.json"})
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ok",
                        "account": {"portal": "acme.bitrix24.ru", "user_name": "Ali Valiev", "user_id": "7"}}
    assert portal.methods() == ["profile", "crm.deal.list"]
    stored = row(user.id)
    assert stored.webhook_url == WEBHOOK
    assert stored.account["user_name"] == "Ali Valiev"


async def test_connect_name_fallbacks_and_reconnect_updates(authed, user, portal):
    store(user.id, url="https://old.bitrix24.ru/rest/1/old/")
    portal.on("profile", {"ID": 7, "EMAIL": "ali@acme.uz"}).on("crm.deal.list", [])
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": WEBHOOK})
    assert r.json()["account"]["user_name"] == "ali@acme.uz"
    assert row(user.id).webhook_url == WEBHOOK

    portal.handlers["profile"] = [httpx.Response(200, json={"result": None})]
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": WEBHOOK})
    assert r.json()["account"] == {"portal": "acme.bitrix24.ru", "user_name": "Bitrix24 user", "user_id": ""}


async def test_connect_invalid_url_calls_nothing(authed, user, portal):
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": "https://acme.bitrix24.ru/"})
    assert r.status_code == 422
    assert r.json()["detail"]["fields"] == {"webhook_url": "bitrix24_invalid_webhook"}
    assert portal.calls == []
    assert row(user.id) is None


async def test_connect_missing_field_is_validation_error(authed):
    r = await authed.post(f"{BASE}/connect", json={})
    assert r.status_code == 422


async def test_connect_rejected_credentials(authed, user, portal):
    portal.on("profile", response=httpx.Response(401, json={"error": "INVALID_CREDENTIALS",
                                                            "error_description": "Invalid request credentials"}))
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": WEBHOOK})
    assert r.status_code == 400
    assert error_code(r) == "bitrix24_invalid_webhook"
    assert row(user.id) is None


async def test_connect_without_crm_scope(authed, user, portal):
    portal.on("profile", {"ID": "7", "NAME": "Ali"})
    portal.on("crm.deal.list", response=httpx.Response(401, json={"error": "insufficient_scope"}))
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": WEBHOOK})
    assert r.status_code == 400
    assert error_code(r) == "bitrix24_crm_not_allowed"
    assert row(user.id) is None


async def test_connect_portal_down(authed, user, respx_mock):
    respx_mock.post(url__startswith=WEBHOOK).mock(side_effect=httpx.ConnectTimeout("timeout"))
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": WEBHOOK})
    assert r.status_code == 502
    assert error_code(r) == "bitrix24_unavailable"
    assert row(user.id) is None


async def test_connect_crm_check_unavailable_is_not_a_scope_error(authed, user, portal):
    portal.on("profile", {"ID": "7"})
    portal.on("crm.deal.list", response=httpx.Response(503, text="maintenance"))
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": WEBHOOK})
    assert error_code(r) == "bitrix24_unavailable"
    assert row(user.id) is None


async def test_connect_not_a_bitrix_host(authed, user, portal):
    portal.on("profile", response=httpx.Response(200, text="<html>Welcome to nginx</html>"))
    r = await authed.post(f"{BASE}/connect", json={"webhook_url": WEBHOOK})
    assert r.status_code == 400
    assert error_code(r) == "bitrix24_invalid_webhook"


async def test_disconnect(authed, user):
    store(user.id)
    r = await authed.post(f"{BASE}/disconnect")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert row(user.id) is None
    # idempotent
    r = await authed.post(f"{BASE}/disconnect")
    assert r.status_code == 200


# ----------------------------------------------------------------------------- not connected


@pytest.mark.parametrize("method, path, body", [
    ("get", "/deals", None),
    ("get", "/deals/1", None),
    ("get", "/leads", None),
    ("get", "/leads/1", None),
    ("post", "/deals/1/comments", {"text": "hi"}),
    ("post", "/leads/1/comments", {"text": "hi"}),
])
async def test_not_connected_is_409(authed, portal, method, path, body):
    kwargs = {"json": body} if body is not None else {}
    r = await getattr(authed, method)(f"{BASE}{path}", **kwargs)
    assert r.status_code == 409
    assert error_code(r) == "bitrix24_not_connected"
    assert portal.calls == []


# ----------------------------------------------------------------------------- deals & leads


async def test_list_deals(authed, connected, portal):
    stages(portal)
    portal.on("crm.deal.list", [DEAL, {**DEAL, "ID": "43", "STAGE_ID": "UNKNOWN", "ASSIGNED_BY_ID": "7"}],
              next=50, total=120)
    portal.on("user.get", [{"ID": "7", "NAME": "Ali", "LAST_NAME": "Valiev"}])
    r = await authed.get(f"{BASE}/deals", params={"q": "chair", "start": 50})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["next"] == 50 and data["total"] == 120
    first = data["items"][0]
    assert set(first) == DEAL_KEYS
    assert first == {
        "id": "42", "title": "Office chairs", "stage_id": "PREPARATION", "stage_name": "Preparing",
        "opportunity": 1500.0, "currency": "USD", "contact_name": None, "company_title": None,
        "assigned_name": "Ali Valiev", "date_create": DEAL["DATE_CREATE"], "date_modify": DEAL["DATE_MODIFY"],
        "comments_text": "VIP", "url": f"{PORTAL}/crm/deal/details/42/",
    }
    assert data["items"][1]["stage_name"] == "UNKNOWN"  # unknown stage falls back to its id
    body = portal.body("crm.deal.list")
    assert body["filter"] == {"%TITLE": "chair"}
    assert body["start"] == 50
    assert body["order"] == {"DATE_MODIFY": "DESC"}
    # the stage dictionary and the user name are fetched once and cached
    assert portal.methods().count("crm.status.list") == 1
    assert portal.methods().count("user.get") == 1


async def test_list_deals_empty(authed, connected, portal):
    portal.on("crm.deal.list", [])
    r = await authed.get(f"{BASE}/deals")
    assert r.status_code == 200
    assert r.json() == {"items": [], "next": None, "total": None}
    assert portal.body("crm.deal.list")["filter"] == {}


async def test_list_deals_negative_start_rejected(authed, connected):
    r = await authed.get(f"{BASE}/deals", params={"start": -1})
    assert r.status_code == 422


async def test_list_leads(authed, connected, portal):
    stages(portal)
    portal.on("crm.lead.list", [LEAD], total=1)
    r = await authed.get(f"{BASE}/leads", params={"q": "site"})
    assert r.status_code == 200
    data = r.json()
    lead = data["items"][0]
    assert set(lead) == LEAD_KEYS
    assert lead["status_name"] == "Unprocessed"
    assert lead["source"] == "Website"
    assert lead["name"] == "Dilnoza Karimova"
    assert lead["phone"] == "+998901112233"
    assert lead["email"] == "d@example.uz"
    assert lead["opportunity"] is None
    assert lead["assigned_name"] is None
    assert lead["comments_text"] is None
    assert lead["url"] == f"{PORTAL}/crm/lead/details/11/"
    assert data["next"] is None
    assert portal.body("crm.lead.list")["filter"] == {"%TITLE": "site"}


async def test_list_leads_empty(authed, connected, portal):
    portal.on("crm.lead.list", None)
    r = await authed.get(f"{BASE}/leads")
    assert r.json()["items"] == []


async def test_get_deal_detail(authed, connected, portal):
    stages(portal)
    portal.on("crm.deal.get", DEAL)
    portal.on("user.get", [{"NAME": "Ali", "LAST_NAME": "Valiev"}])
    portal.on("crm.contact.get", {"NAME": "Bobur", "LAST_NAME": "Toshmatov"})
    portal.on("crm.company.get", {"TITLE": "Acme LLC"})
    portal.on("crm.timeline.comment.list", [
        {"ID": 1, "COMMENT": "[B]Called[/B] the [URL=https://x]client[/URL]", "AUTHOR_ID": "7", "CREATED": "2026-11-02"},
    ])
    r = await authed.get(f"{BASE}/deals/42")
    assert r.status_code == 200, r.text
    d = r.json()
    assert set(d) == DEAL_KEYS | {"comments"}
    assert d["contact_name"] == "Bobur Toshmatov"
    assert d["company_title"] == "Acme LLC"
    assert d["comments"] == [{"id": "1", "text": "Called the client", "author_name": "Ali Valiev", "created": "2026-11-02"}]
    assert portal.body("crm.timeline.comment.list")["filter"] == {"ENTITY_ID": "42", "ENTITY_TYPE": "deal"}


async def test_get_deal_lookup_failures_degrade(authed, connected, portal):
    portal.on("crm.status.list", response=httpx.Response(400, json={"error": "ACCESS_DENIED"}))
    portal.on("crm.deal.get", DEAL)
    portal.on("user.get", response=httpx.Response(400, json={"error": "ACCESS_DENIED"}))
    portal.on("crm.contact.get", response=httpx.Response(400, json={"error": "Not found"}))
    portal.on("crm.company.get", response=httpx.Response(400, json={"error": "Not found"}))
    portal.on("crm.timeline.comment.list", [])
    r = await authed.get(f"{BASE}/deals/42")
    assert r.status_code == 200
    d = r.json()
    assert d["stage_name"] == "PREPARATION"
    assert d["assigned_name"] == "User 7"
    assert d["contact_name"] is None and d["company_title"] is None
    assert d["comments"] == []


async def test_get_deal_without_contact_or_company(authed, connected, portal):
    stages(portal)
    portal.on("crm.deal.get", {**DEAL, "CONTACT_ID": "0", "COMPANY_ID": None, "ASSIGNED_BY_ID": None, "STAGE_ID": None})
    portal.on("crm.timeline.comment.list", [])
    r = await authed.get(f"{BASE}/deals/42")
    d = r.json()
    assert d["contact_name"] is None and d["company_title"] is None and d["assigned_name"] is None
    assert d["stage_name"] == ""
    assert "crm.contact.get" not in portal.methods()


async def test_get_deal_not_found(authed, connected, portal):
    portal.on("crm.deal.get", None)
    r = await authed.get(f"{BASE}/deals/999")
    assert r.status_code == 404
    assert error_code(r) == "bitrix24_not_found"


async def test_get_lead_detail_and_not_found(authed, connected, portal):
    stages(portal)
    portal.on("crm.lead.get", LEAD).on("crm.lead.get", None)
    portal.on("crm.timeline.comment.list", [{"ID": "5", "COMMENT": "ok", "AUTHOR_ID": None, "CREATED": None}])
    r = await authed.get(f"{BASE}/leads/11")
    assert r.status_code == 200
    assert r.json()["comments"] == [{"id": "5", "text": "ok", "author_name": None, "created": None}]
    assert portal.body("crm.timeline.comment.list")["filter"]["ENTITY_TYPE"] == "lead"
    r = await authed.get(f"{BASE}/leads/12")
    assert r.status_code == 404 and error_code(r) == "bitrix24_not_found"


async def test_deals_provider_401_is_not_app_401(authed, connected, portal):
    portal.on("crm.deal.list", response=httpx.Response(401, json={"error": "INVALID_CREDENTIALS"}))
    r = await authed.get(f"{BASE}/deals")
    assert r.status_code == 400
    assert error_code(r) == "bitrix24_invalid_webhook"


async def test_deals_rate_limited(authed, connected, portal, sleeps):
    portal.on("crm.deal.list", response=httpx.Response(503, json={"error": "QUERY_LIMIT_EXCEEDED"}))
    r = await authed.get(f"{BASE}/deals")
    assert r.status_code == 429
    assert error_code(r) == "bitrix24_rate_limited"


# ----------------------------------------------------------------------------- stage dictionary cache


async def test_stage_cache_per_portal_and_category(connected, portal):
    stages(portal)
    assert await bx.deal_stages(connected.id) == [{"id": "NEW", "name": "New"}, {"id": "PREPARATION", "name": "Preparing"}]
    assert await bx.deal_stages(connected.id, "0") == [{"id": "NEW", "name": "New"}, {"id": "PREPARATION", "name": "Preparing"}]
    assert await bx.deal_stages(connected.id, "3") == [{"id": "C3:NEW", "name": "Wholesale new"}]
    filters = [b["filter"]["ENTITY_ID"] for m, b in portal.calls if m == "crm.status.list"]
    assert filters == ["DEAL_STAGE", "DEAL_STAGE_3"]
    assert (WEBHOOK, "DEAL_STAGE") in bx._dict_cache


async def test_stage_cache_not_poisoned_by_failure(connected, portal):
    portal.on("crm.status.list", response=httpx.Response(400, json={"error": "ERROR"}))
    assert await bx.deal_stages(connected.id) == []
    portal.handlers["crm.status.list"] = [httpx.Response(200, json={"result": [{"STATUS_ID": "WON", "NAME": "Won"}]})]
    assert await bx.deal_stages(connected.id) == [{"id": "WON", "name": "Won"}]


async def test_deal_in_other_pipeline_uses_its_stages(connected, portal):
    stages(portal)
    portal.on("crm.deal.list", [{**DEAL, "CATEGORY_ID": "3", "STAGE_ID": "C3:NEW", "ASSIGNED_BY_ID": None}])
    data = await bx.list_deals(connected.id, stage="C3:NEW")
    assert data["items"][0]["stage_name"] == "Wholesale new"
    assert portal.body("crm.deal.list")["filter"] == {"STAGE_ID": "C3:NEW"}


# ----------------------------------------------------------------------------- comments endpoint


async def test_comment_unknown_entity_is_404(authed, connected, portal):
    r = await authed.post(f"{BASE}/contacts/1/comments", json={"text": "hi"})
    assert r.status_code == 404
    assert error_code(r) == "bitrix24_not_found"
    assert portal.calls == []


async def test_add_comment_ok(authed, connected, portal):
    portal.on("crm.timeline.comment.add", 555)
    r = await authed.post(f"{BASE}/leads/11/comments", json={"text": "Called back"})
    assert r.status_code == 200
    assert r.json() == {"id": "555"}
    assert portal.body("crm.timeline.comment.add") == {
        "fields": {"ENTITY_ID": 11, "ENTITY_TYPE": "lead", "COMMENT": "Called back"}}


async def test_add_comment_non_numeric_id_is_422(authed, connected, portal):
    r = await authed.post(f"{BASE}/deals/abc/comments", json={"text": "x"})
    assert r.status_code == 422
    assert r.json()["detail"]["fields"] == {"entity_id": "bitrix24_invalid_id"}
    assert portal.calls == []


async def test_add_comment_missing_text(authed, connected):
    r = await authed.post(f"{BASE}/deals/1/comments", json={})
    assert r.status_code == 422


async def test_connectors_summary_lists_bitrix(authed, connected):
    r = await authed.get("/api/v1/connectors")
    entry = next(e for e in r.json() if e["id"] == "bitrix24")
    assert entry["connected"] is True
    assert entry["account"]["user_id"] == "7"
