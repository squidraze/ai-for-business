"""HTTP endpoints /api/v1/connectors/moysklad/... as the mobile app calls them."""

import httpx
import pytest

from app.integrations.moysklad import client as ms
from tests.integrations.moysklad.conftest import (
    ACCOUNT,
    AGENT_ID,
    ORDER_ID,
    ORG_HREF,
    PRODUCT_ID,
    TOKEN,
    err,
    ok,
    stored_row,
)

BASE = "/api/v1/connectors/moysklad"

STOCK_KEYS = {"id", "type", "name", "code", "article", "stock", "reserve", "in_transit", "quantity", "uom",
              "sale_price", "cost", "folder", "currency"}
ORDER_KEYS = {"id", "name", "moment", "sum", "payed_sum", "shipped_sum", "currency", "state", "state_color",
              "agent_id", "agent_name", "description", "url"}
POSITION_KEYS = {"id", "assortment_id", "name", "code", "quantity", "price", "discount", "sum", "shipped", "reserve"}
ACCOUNT_KEYS = {"organization", "login", "user_name", "currency"}


def assert_error(r: httpx.Response, status: int, code: str):
    assert r.status_code == status, r.text
    detail = r.json()["detail"]
    assert detail["code"] == code
    assert detail["message"]
    assert "field" in detail


# ----------------------------------------------------------------------------- connect


def mock_connect(ms_route, org=None, currency=None):
    emp = ms_route("GET", "context/employee").mock(
        return_value=ok({"uid": "admin@test", "fullName": "Admin Test", "name": "admin"}))
    orgs = ms_route("GET", "entity/organization").mock(
        return_value=org if org is not None else ok({"rows": [{"name": "OOO Test", "meta": {"href": ORG_HREF}}]}))
    cur = ms_route("GET", "entity/currency").mock(
        return_value=currency if currency is not None else ok({"rows": [{"isoCode": "UZS"}]}))
    return emp, orgs, cur


async def test_connect_ok(authed, user, ms_route):
    emp, orgs, cur = mock_connect(ms_route)
    r = await authed.post(f"{BASE}/connect", json={"token": f"Bearer {TOKEN}"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert set(body["account"]) == ACCOUNT_KEYS  # organization_href stays internal
    assert body["account"] == {"organization": "OOO Test", "login": "admin@test", "user_name": "Admin Test",
                               "currency": "UZS"}
    assert emp.calls.last.request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert emp.calls.last.request.headers["Accept-Encoding"] == "gzip"
    assert orgs.calls.last.request.url.params["limit"] == "1"
    assert cur.calls.last.request.url.params["filter"] == "default=true"
    row = stored_row(user.id)
    assert row.token == TOKEN
    assert row.account["organization_href"] == ORG_HREF


async def test_connect_again_updates_the_row(authed, user, ms_route):
    mock_connect(ms_route)
    assert (await authed.post(f"{BASE}/connect", json={"token": "x" * 20})).status_code == 200
    assert (await authed.post(f"{BASE}/connect", json={"token": TOKEN})).status_code == 200
    assert stored_row(user.id).token == TOKEN


async def test_connect_without_org_and_currency_rights(authed, user, ms_route):
    ms_route("GET", "context/employee").mock(return_value=ok({"uid": "u@x"}))
    ms_route("GET", "entity/organization").mock(return_value=err(403))
    ms_route("GET", "entity/currency").mock(return_value=err(403))
    r = await authed.post(f"{BASE}/connect", json={"token": TOKEN})
    assert r.status_code == 200
    assert r.json()["account"] == {"organization": None, "login": "u@x", "user_name": "u@x", "currency": None}
    assert stored_row(user.id).account["organization_href"] is None


async def test_connect_empty_org_and_currency_lists(authed, ms_route):
    ms_route("GET", "context/employee").mock(return_value=ok({}))
    ms_route("GET", "entity/organization").mock(return_value=ok({"rows": []}))
    ms_route("GET", "entity/currency").mock(return_value=ok({}))
    r = await authed.post(f"{BASE}/connect", json={"token": TOKEN})
    assert r.status_code == 200
    assert r.json()["account"]["user_name"] == "МойСклад user"


async def test_connect_401_is_invalid_token_and_nothing_stored(authed, user, ms_route):
    ms_route("GET", "context/employee").mock(return_value=err(401, "Authentication error"))
    r = await authed.post(f"{BASE}/connect", json={"token": TOKEN})
    assert_error(r, 400, "moysklad_invalid_token")
    assert stored_row(user.id) is None


@pytest.mark.parametrize("token,code", [("", "required"), ("short", "moysklad_invalid_token"),
                                        ("with spaces inside token", "moysklad_invalid_token")])
async def test_connect_bad_token_format_makes_no_call(authed, user, respx_mock, token, code):
    r = await authed.post(f"{BASE}/connect", json={"token": token})
    assert_error(r, 422, "validation_error")
    assert r.json()["detail"]["fields"] == {"token": code}
    assert not respx_mock.calls
    assert stored_row(user.id) is None


async def test_connect_missing_body_is_422(authed):
    assert (await authed.post(f"{BASE}/connect", json={})).status_code == 422


async def test_connect_timeout_is_unavailable(authed, user, ms_route):
    ms_route("GET", "context/employee").mock(side_effect=httpx.ConnectTimeout("t"))
    r = await authed.post(f"{BASE}/connect", json={"token": TOKEN})
    assert_error(r, 502, "moysklad_unavailable")
    assert stored_row(user.id) is None


async def test_connect_provider_down_is_unavailable(authed, ms_route):
    ms_route("GET", "context/employee").mock(return_value=err(503))
    assert_error(await authed.post(f"{BASE}/connect", json={"token": TOKEN}), 502, "moysklad_unavailable")


@pytest.mark.parametrize("bad", [httpx.Response(200, text="<html>"), ok([1, 2]), ok("text"), ok(None)])
async def test_connect_malformed_answer_is_unavailable(authed, user, ms_route, bad):
    ms_route("GET", "context/employee").mock(return_value=bad)
    ms_route("GET", "entity/organization").mock(return_value=ok({"rows": []}))
    ms_route("GET", "entity/currency").mock(return_value=ok({"rows": []}))
    r = await authed.post(f"{BASE}/connect", json={"token": TOKEN})
    assert_error(r, 502, "moysklad_unavailable")
    assert stored_row(user.id) is None


@pytest.mark.parametrize("bad", [ok([1]), ok("x"), ok({"rows": "x"}), ok({"rows": ["x"]})])
async def test_connect_malformed_org_or_currency_is_ignored(authed, ms_route, bad):
    ms_route("GET", "context/employee").mock(return_value=ok({"uid": "u@x"}))
    ms_route("GET", "entity/organization").mock(return_value=bad)
    ms_route("GET", "entity/currency").mock(return_value=bad)
    r = await authed.post(f"{BASE}/connect", json={"token": TOKEN})
    assert r.status_code == 200, r.text
    assert r.json()["account"]["organization"] is None
    assert r.json()["account"]["currency"] is None


async def test_requires_app_auth(api):
    assert (await api.get(f"{BASE}/stock")).status_code == 401
    assert (await api.post(f"{BASE}/connect", json={"token": TOKEN})).status_code == 401


# ----------------------------------------------------------------------------- disconnect / not connected


async def test_disconnect(authed, connected):
    ms._sem(TOKEN)
    r = await authed.post(f"{BASE}/disconnect")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert stored_row(connected.id) is None
    assert TOKEN not in ms._sems


async def test_disconnect_when_not_connected(authed):
    r = await authed.post(f"{BASE}/disconnect")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


@pytest.mark.parametrize(
    "path",
    ["stock", "orders", f"orders/{ORDER_ID}", "counterparties", "dashboard", "dashboard?period=week"],
)
async def test_not_connected_is_409(authed, respx_mock, path):
    r = await authed.get(f"{BASE}/{path}")
    assert_error(r, 409, "moysklad_not_connected")
    assert not respx_mock.calls


@pytest.mark.parametrize("path", ["stock", "orders", f"orders/{ORDER_ID}", "counterparties", "dashboard"])
async def test_revoked_token_is_409_never_401(authed, connected, respx_mock, path):
    respx_mock.route(host="api.moysklad.ru").mock(return_value=err(401, "Authentication error"))
    r = await authed.get(f"{BASE}/{path}")
    assert r.status_code != 401
    assert_error(r, 409, "moysklad_not_connected")


# ----------------------------------------------------------------------------- stock


def stock_row(name="Cola 1L", stock=10):
    return {
        "meta": {"href": f"{ms.BASE_URL}/entity/product/{PRODUCT_ID}?expand=supplier", "type": "product"},
        "name": name, "code": "00001", "article": "COLA-1", "stock": stock, "reserve": 2, "inTransit": 1,
        "quantity": 9, "uom": {"name": "pcs"}, "salePrice": 1200000, "price": 800050, "folder": {"name": "Drinks"},
    }


async def test_stock_happy_path(authed, connected, ms_route):
    route = ms_route("GET", "report/stock/all").mock(return_value=ok({"meta": {"size": 60}, "rows": [stock_row()]}))
    r = await authed.get(f"{BASE}/stock")
    assert r.status_code == 200
    body = r.json()
    assert body["next"] == 1
    item = body["items"][0]
    assert set(item) == STOCK_KEYS
    assert item == {"id": PRODUCT_ID, "type": "product", "name": "Cola 1L", "code": "00001", "article": "COLA-1",
                    "stock": 10.0, "reserve": 2.0, "in_transit": 1.0, "quantity": 9.0, "uom": "pcs",
                    "sale_price": 12000.0, "cost": 8000.5, "folder": "Drinks", "currency": "UZS"}
    params = route.calls.last.request.url.params
    assert params["filter"] == "stockMode=all;quantityMode=all"
    assert params["limit"] == str(ms.PAGE)
    assert params["offset"] == "0"


async def test_stock_search_escapes_semicolon(authed, connected, ms_route):
    route = ms_route("GET", "report/stock/all").mock(return_value=ok({"rows": []}))
    r = await authed.get(f"{BASE}/stock", params={"q": "  cola;stockMode=positiveOnly ", "offset": 25})
    assert r.status_code == 200
    params = route.calls.last.request.url.params
    assert params["filter"] == "stockMode=all;quantityMode=all;search=cola\\;stockMode=positiveOnly"
    assert params["offset"] == "25"


async def test_stock_empty(authed, connected, ms_route):
    ms_route("GET", "report/stock/all").mock(return_value=ok({"meta": {"size": 0}, "rows": []}))
    r = await authed.get(f"{BASE}/stock", params={"q": "   "})
    assert r.status_code == 200
    assert r.json() == {"items": [], "next": None}


async def test_stock_negative_offset_is_422(authed, connected):
    assert (await authed.get(f"{BASE}/stock", params={"offset": -1})).status_code == 422


async def test_stock_rate_limit_retried(authed, connected, ms_route, sleeps):
    route = ms_route("GET", "report/stock/all").mock(side_effect=[
        err(429, headers={"X-Lognex-Retry-After": "500"}), ok({"rows": []})])
    r = await authed.get(f"{BASE}/stock")
    assert r.status_code == 200
    assert route.call_count == 2
    assert sleeps == [0.5]


async def test_stock_rate_limit_exhausted(authed, connected, ms_route, sleeps):
    ms_route("GET", "report/stock/all").mock(return_value=err(429))
    assert_error(await authed.get(f"{BASE}/stock"), 429, "moysklad_rate_limited")


@pytest.mark.parametrize(
    "status,http,code",
    [(400, 400, "moysklad_invalid_request"), (403, 403, "moysklad_forbidden"), (500, 502, "moysklad_unavailable")],
)
async def test_stock_provider_errors(authed, connected, ms_route, status, http, code):
    ms_route("GET", "report/stock/all").mock(return_value=err(status))
    assert_error(await authed.get(f"{BASE}/stock"), http, code)


async def test_stock_timeout(authed, connected, ms_route):
    ms_route("GET", "report/stock/all").mock(side_effect=httpx.ReadTimeout("t"))
    assert_error(await authed.get(f"{BASE}/stock"), 502, "moysklad_unavailable")


# ----------------------------------------------------------------------------- orders


def order_row(**over):
    row = {
        "id": ORDER_ID, "name": "00042", "moment": "2026-11-29 14:05:09.123", "sum": 1250050, "payedSum": 50000,
        "shippedSum": 0, "state": {"name": "New", "color": 255},
        "agent": {"id": AGENT_ID, "name": "Ali", "phone": "+998901112233", "email": "ali@x.uz",
                  "meta": {"href": f"{ms.BASE_URL}/entity/counterparty/{AGENT_ID}"}},
        "description": "  call first  ", "meta": {"uuidHref": "https://online.moysklad.ru/app/#customerorder/edit?id=1"},
    }
    row.update(over)
    return row


async def test_orders_happy_path(authed, connected, ms_route):
    route = ms_route("GET", "entity/customerorder").mock(
        return_value=ok({"meta": {"size": 1, "nextHref": None}, "rows": [order_row()]}))
    r = await authed.get(f"{BASE}/orders")
    assert r.status_code == 200
    body = r.json()
    assert body["next"] is None
    item = body["items"][0]
    assert set(item) == ORDER_KEYS
    assert item["moment"] == "2026-11-29T14:05:09+03:00"
    assert item["sum"] == 12500.5 and item["payed_sum"] == 500.0 and item["shipped_sum"] == 0.0
    assert item["state"] == "New" and item["state_color"] == "#0000ff"
    assert item["agent_id"] == AGENT_ID and item["agent_name"] == "Ali"
    assert item["description"] == "call first"
    assert item["currency"] == "UZS"
    assert item["url"].startswith("https://online.moysklad.ru/")
    params = route.calls.last.request.url.params
    assert params["order"] == "moment,desc"
    assert params["expand"] == "agent,state"
    assert params["limit"] == str(ms.PAGE)
    assert "search" not in params and "filter" not in params


async def test_orders_agent_id_from_href_when_not_expanded(authed, connected, ms_route):
    row = order_row(agent={"meta": {"href": f"{ms.BASE_URL}/entity/counterparty/{AGENT_ID}"}}, state=None)
    ms_route("GET", "entity/customerorder").mock(return_value=ok({"rows": [row]}))
    item = (await authed.get(f"{BASE}/orders")).json()["items"][0]
    assert item["agent_id"] == AGENT_ID
    assert item["agent_name"] is None
    assert item["state"] is None and item["state_color"] is None


async def test_orders_tolerates_missing_fields(authed, connected, ms_route):
    ms_route("GET", "entity/customerorder").mock(return_value=ok({"rows": [{"agent": "weird"}]}))
    item = (await authed.get(f"{BASE}/orders")).json()["items"][0]
    assert set(item) == ORDER_KEYS
    assert item["name"] == "" and item["moment"] is None and item["sum"] is None and item["agent_id"] is None


async def test_orders_search_and_paging(authed, connected, ms_route):
    route = ms_route("GET", "entity/customerorder").mock(
        return_value=ok({"meta": {"size": 100}, "rows": [order_row()] * 25}))
    r = await authed.get(f"{BASE}/orders", params={"q": " Ali ", "offset": 25})
    assert r.json()["next"] == 50
    params = route.calls.last.request.url.params
    assert params["search"] == "Ali" and params["offset"] == "25"


async def test_orders_empty(authed, connected, ms_route):
    ms_route("GET", "entity/customerorder").mock(return_value=ok({"meta": {"size": 0}, "rows": []}))
    r = await authed.get(f"{BASE}/orders")
    assert r.status_code == 200 and r.json() == {"items": [], "next": None}


async def test_list_orders_date_filter(connected, ms_route):
    route = ms_route("GET", "entity/customerorder").mock(return_value=ok({"rows": []}))
    await ms.list_orders(connected.id, date_from="2026-11-01", date_to="2026-11-30", limit=500)
    params = route.calls.last.request.url.params
    assert params["filter"] == "moment>=2026-11-01 00:00:00;moment<=2026-11-30 23:59:59"
    assert params["limit"] == "100"  # expand works only with limit <= 100


async def test_order_detail(authed, connected, ms_route):
    o = order_row(
        shipmentAddress="Tashkent, Amir Temur 1",
        positions={"rows": [
            {"id": "p1", "quantity": 2, "price": 150000, "discount": 10, "shipped": 1, "reserve": 0,
             "assortment": {"id": PRODUCT_ID, "name": "Cola", "code": "001"}},
            {"id": "p2", "quantity": 1, "price": 99,
             "assortment": {"meta": {"href": f"{ms.BASE_URL}/entity/service/{AGENT_ID}"}}},
            {"id": "p3", "assortment": None},
        ]},
    )
    route = ms_route("GET", f"entity/customerorder/{ORDER_ID}").mock(return_value=ok(o))
    r = await authed.get(f"{BASE}/orders/{ORDER_ID}")
    assert r.status_code == 200, r.text
    d = r.json()
    assert ORDER_KEYS | {"agent_phone", "agent_email", "shipment_address", "positions"} <= set(d)
    assert d["agent_phone"] == "+998901112233" and d["agent_email"] == "ali@x.uz"
    assert d["shipment_address"] == "Tashkent, Amir Temur 1"
    assert route.calls.last.request.url.params["expand"] == "agent,state,positions.assortment"
    p1, p2, p3 = d["positions"]
    assert set(p1) == POSITION_KEYS
    assert p1 == {"id": "p1", "assortment_id": PRODUCT_ID, "name": "Cola", "code": "001", "quantity": 2.0,
                  "price": 1500.0, "discount": 10.0, "sum": 2700.0, "shipped": 1.0, "reserve": 0.0}
    assert p2["assortment_id"] == AGENT_ID and p2["price"] == 0.99 and p2["sum"] == 0.99 and p2["name"] == ""
    assert p3["quantity"] == 0.0 and p3["sum"] == 0.0 and p3["assortment_id"] == ""


async def test_order_detail_without_positions(authed, connected, ms_route):
    ms_route("GET", f"entity/customerorder/{ORDER_ID}").mock(return_value=ok({"id": ORDER_ID}))
    d = (await authed.get(f"{BASE}/orders/{ORDER_ID}")).json()
    assert d["positions"] == [] and d["agent_phone"] is None


async def test_order_not_found(authed, connected, ms_route):
    ms_route("GET", f"entity/customerorder/{ORDER_ID}").mock(return_value=err(404, "Object not found"))
    assert_error(await authed.get(f"{BASE}/orders/{ORDER_ID}"), 404, "moysklad_not_found")


async def test_order_bad_id_makes_no_call(authed, connected, respx_mock):
    r = await authed.get(f"{BASE}/orders/not-a-uuid")
    assert_error(r, 422, "validation_error")
    assert r.json()["detail"]["fields"] == {"order_id": "moysklad_invalid_id"}
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- counterparties


async def test_counterparties_recent_by_default(authed, connected, ms_route):
    c = {"id": AGENT_ID, "name": "Ali", "phone": "+998", "email": "a@x", "inn": "123", "companyType": "individual",
         "actualAddress": "Tashkent", "tags": ["vip"], "salesAmount": 990000, "description": "d" * 400,
         "meta": {"uuidHref": "https://online.moysklad.ru/c"}}
    route = ms_route("GET", "entity/counterparty").mock(return_value=ok({"meta": {"size": 1}, "rows": [c]}))
    r = await authed.get(f"{BASE}/counterparties")
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert item["sales_amount"] == 9900.0
    assert item["tags"] == ["vip"]
    assert item["company_type"] == "individual" and item["address"] == "Tashkent"
    assert len(item["description"]) == 301
    assert item["url"] == "https://online.moysklad.ru/c"
    params = route.calls.last.request.url.params
    assert params["order"] == "updated,desc" and "search" not in params


async def test_counterparties_search(authed, connected, ms_route):
    route = ms_route("GET", "entity/counterparty").mock(return_value=ok({"rows": [{}]}))
    r = await authed.get(f"{BASE}/counterparties", params={"q": "+998 90"})
    assert r.json()["items"][0]["tags"] == []
    params = route.calls.last.request.url.params
    assert params["search"] == "+998 90" and "order" not in params


async def test_counterparties_empty(authed, connected, ms_route):
    ms_route("GET", "entity/counterparty").mock(return_value=ok({}))
    r = await authed.get(f"{BASE}/counterparties")
    assert r.status_code == 200 and r.json() == {"items": [], "next": None}


# ----------------------------------------------------------------------------- dashboard


@pytest.mark.parametrize("period", ["day", "week", "month"])
async def test_dashboard_periods(authed, connected, ms_route, period):
    route = ms_route("GET", f"report/dashboard/{period}").mock(
        return_value=ok({"sales": {"count": 1, "amount": 100}}))
    r = await authed.get(f"{BASE}/dashboard", params={"period": period})
    assert r.status_code == 200
    assert route.called
    assert r.json()["period"] == period
    assert r.json()["sales"]["amount"] == 1.0


async def test_dashboard_default_period_is_day(authed, connected, ms_route):
    route = ms_route("GET", "report/dashboard/day").mock(return_value=ok({}))
    assert (await authed.get(f"{BASE}/dashboard")).json()["period"] == "day"
    assert route.called


async def test_dashboard_invalid_period_is_422(authed, connected, respx_mock):
    assert (await authed.get(f"{BASE}/dashboard", params={"period": "year"})).status_code == 422
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- connectors summary


async def test_connectors_summary_shows_account_without_internal_fields(authed, connected):
    r = await authed.get("/api/v1/connectors")
    entry = next(e for e in r.json() if e["id"] == "moysklad")
    assert entry["connected"] is True
    assert entry["account"] == {k: v for k, v in ACCOUNT.items() if k != "organization_href"}


async def test_connectors_summary_not_connected(authed):
    r = await authed.get("/api/v1/connectors")
    entry = next(e for e in r.json() if e["id"] == "moysklad")
    assert entry == {"id": "moysklad", "connected": False, "account": None}
