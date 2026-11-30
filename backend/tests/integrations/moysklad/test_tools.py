"""AI tools over МойСклад, run the way the runner runs them (app.ai.tools.execute), and the integration object."""

import json

import pytest

from app.ai import tools as ai_tools
from app.integrations import INTEGRATIONS
from app.integrations.moysklad import integration
from app.integrations.moysklad import client as ms
from app.integrations.moysklad.tools import TOOLS
from tests.integrations.moysklad.conftest import AGENT_ID, ORDER_ID, ORG_HREF, PRODUCT_ID, err, ok

TOOL_NAMES = {
    "moysklad_stock", "moysklad_search_counterparties", "moysklad_list_orders", "moysklad_get_order",
    "moysklad_sales_report", "moysklad_dashboard", "moysklad_create_counterparty", "moysklad_create_order",
}
GATED = {"moysklad_create_counterparty", "moysklad_create_order"}

TOOL = {t.name: t for t in TOOLS}


async def run(user_id: int, name: str, args: dict) -> str:
    return await ai_tools.execute(user_id, name, args)


# ----------------------------------------------------------------------------- integration object


def test_integration_contract():
    assert integration.id == "moysklad"
    assert integration.title == "МойСклад"
    for text in (integration.prompt_scope, integration.prompt_actions, integration.prompt_hint,
                 integration.prompt_approval):
        assert isinstance(text, str) and text.strip()
    assert integration.router is not None
    assert integration.router.prefix == "/api/v1/connectors"
    paths = {r.path for r in integration.router.routes}
    assert all(p.startswith("/api/v1/connectors/moysklad/") for p in paths)
    assert integration in INTEGRATIONS
    assert {t.name for t in integration.tools} == TOOL_NAMES


async def test_is_connected_and_summary(user, connected):
    assert await integration.is_connected(connected.id) is True
    assert await integration.status(connected.id) is True
    summary = integration.account_summary(connected.id)
    assert summary == {"organization": "OOO Test", "login": "admin@test", "user_name": "Admin Test",
                       "currency": "UZS"}


async def test_not_connected_state():
    from tests.conftest import make_user

    u = make_user()
    assert await integration.is_connected(u.id) is False
    assert integration.account_summary(u.id) is None


def test_tool_schemas():
    for t in TOOLS:
        assert t.connector == "moysklad"
        fn = t.schema["function"]
        assert fn["name"] == t.name and fn["description"]
        assert t.gated == (t.name in GATED)
        if t.gated:
            assert t.summarize is not None


@pytest.mark.parametrize("name", sorted(TOOL_NAMES))
@pytest.mark.parametrize("args", [{}, {"positions": "x"}, {"positions": [1, None]}, {"agent_id": None}, [], None, 5])
def test_describe_never_raises(name, args):
    title, detail = TOOL[name].describe(args)
    assert isinstance(title, str) and isinstance(detail, str)


def test_order_summary_text():
    title, detail = TOOL["moysklad_create_order"].describe({
        "agent_id": AGENT_ID, "agent_name": "Ali",
        "positions": [{"id": PRODUCT_ID, "name": "Cola", "quantity": 2, "price": 12000},
                      {"id": PRODUCT_ID, "quantity": 1}, "junk"],
        "description": "Deliver tomorrow",
    })
    assert title == "Create a МойСклад customer order"
    lines = detail.splitlines()
    assert lines[0] == f"Customer: Ali ({AGENT_ID})"
    assert lines[1] == "• Cola: 2 × 12000"
    assert lines[2] == f"• {PRODUCT_ID}: 1 × default price"
    assert lines[3] == "Comment: Deliver tomorrow"
    _, detail = TOOL["moysklad_create_order"].describe({"agent_id": AGENT_ID, "positions": []})
    assert detail == f"Customer: {AGENT_ID}"


def test_counterparty_summary_text():
    title, detail = TOOL["moysklad_create_counterparty"].describe(
        {"name": "Ali", "phone": "+998", "company_type": "individualUZ", "email": ""})
    assert title == "Create a МойСклад counterparty"
    assert detail == "Name: Ali\nPhone: +998\nType: individualUZ"


# ----------------------------------------------------------------------------- not connected


@pytest.mark.parametrize(
    "name,args",
    [
        ("moysklad_stock", {}),
        ("moysklad_search_counterparties", {}),
        ("moysklad_list_orders", {}),
        ("moysklad_get_order", {"order_id": ORDER_ID}),
        ("moysklad_sales_report", {}),
        ("moysklad_dashboard", {}),
        ("moysklad_create_counterparty", {"name": "Ali"}),
        ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": [{"id": PRODUCT_ID, "quantity": 1,
                                                                         "price": 1}]}),
    ],
)
async def test_tools_not_connected(user, respx_mock, name, args):
    text = await run(user.id, name, args)
    assert text.startswith("Error: МойСклад is not connected")
    assert not respx_mock.calls


async def test_tool_revoked_token_reads_as_not_connected(connected, ms_route):
    ms_route("GET", "report/stock/all").mock(return_value=err(401))
    assert "is not connected" in await run(connected.id, "moysklad_stock", {})


# ----------------------------------------------------------------------------- read tools


async def test_stock_tool(connected, ms_route):
    route = ms_route("GET", "report/stock/all").mock(return_value=ok({
        "meta": {"size": 1},
        "rows": [{"meta": {"href": f"{ms.BASE_URL}/entity/product/{PRODUCT_ID}", "type": "product"},
                  "name": "Cola", "stock": 5, "salePrice": 120000}]}))
    text = await run(connected.id, "moysklad_stock", {"query": "co;la", "only_in_stock": True, "offset": 50})
    data = json.loads(text)
    assert data["items"][0]["id"] == PRODUCT_ID and data["items"][0]["sale_price"] == 1200.0
    params = route.calls.last.request.url.params
    assert params["filter"] == "stockMode=positiveOnly;quantityMode=all;search=co\\;la"
    assert params["limit"] == "50" and params["offset"] == "50"


async def test_stock_tool_only_in_stock_needs_true(connected, ms_route):
    route = ms_route("GET", "report/stock/all").mock(return_value=ok({"rows": [{}]}))
    await run(connected.id, "moysklad_stock", {"only_in_stock": "yes"})
    assert route.calls.last.request.url.params["filter"].startswith("stockMode=all")


@pytest.mark.parametrize("args,suffix", [({}, "."), ({"query": "cola"}, " for “cola”.")])
async def test_stock_tool_empty(connected, ms_route, args, suffix):
    ms_route("GET", "report/stock/all").mock(return_value=ok({"rows": []}))
    assert await run(connected.id, "moysklad_stock", args) == "No products found in МойСклад" + suffix


async def test_counterparties_tool(connected, ms_route):
    route = ms_route("GET", "entity/counterparty").mock(return_value=ok({"rows": [{"id": AGENT_ID, "name": "Ali"}]}))
    data = json.loads(await run(connected.id, "moysklad_search_counterparties", {"query": "Ali"}))
    assert data["items"][0]["id"] == AGENT_ID
    params = route.calls.last.request.url.params
    assert params["search"] == "Ali" and params["limit"] == "20"


@pytest.mark.parametrize("args,suffix", [({}, "."), ({"query": "Bob"}, " for “Bob”.")])
async def test_counterparties_tool_empty(connected, ms_route, args, suffix):
    ms_route("GET", "entity/counterparty").mock(return_value=ok({"rows": []}))
    assert await run(connected.id, "moysklad_search_counterparties", args) == \
        "No counterparties found in МойСклад" + suffix


async def test_list_orders_tool(connected, ms_route):
    route = ms_route("GET", "entity/customerorder").mock(return_value=ok({"rows": [
        {"id": ORDER_ID, "name": "0001", "moment": "2026-11-01 09:00:00.000", "sum": 100}]}))
    data = json.loads(await run(connected.id, "moysklad_list_orders",
                                {"query": "0001", "date_from": "2026-11-01", "date_to": "2026-11-02"}))
    assert data["items"][0]["moment"] == "2026-11-01T09:00:00+03:00"
    params = route.calls.last.request.url.params
    assert params["filter"] == "moment>=2026-11-01 00:00:00;moment<=2026-11-02 23:59:59"
    assert params["search"] == "0001" and params["limit"] == "50"


async def test_list_orders_tool_empty(connected, ms_route):
    ms_route("GET", "entity/customerorder").mock(return_value=ok({"rows": []}))
    assert await run(connected.id, "moysklad_list_orders", {}) == \
        "No customer orders found in МойСклад for these conditions."


async def test_list_orders_tool_bad_date(connected, respx_mock):
    text = await run(connected.id, "moysklad_list_orders", {"date_from": "yesterday"})
    assert text.startswith("Error: invalid arguments for moysklad_list_orders: date_from:")
    assert not respx_mock.calls


async def test_get_order_tool(connected, ms_route):
    ms_route("GET", f"entity/customerorder/{ORDER_ID}").mock(return_value=ok({"id": ORDER_ID, "name": "0001"}))
    data = json.loads(await run(connected.id, "moysklad_get_order", {"order_id": ORDER_ID}))
    assert data["id"] == ORDER_ID and data["positions"] == []


async def test_get_order_tool_missing_arg(connected):
    assert (await run(connected.id, "moysklad_get_order", {})) == (
        "Error: invalid arguments for moysklad_get_order: order_id: required. Fix them and call the tool again.")


async def test_get_order_tool_not_found(connected, ms_route):
    ms_route("GET", f"entity/customerorder/{ORDER_ID}").mock(return_value=err(404, "Object not found"))
    text = await run(connected.id, "moysklad_get_order", {"order_id": ORDER_ID})
    assert text.startswith("Error: moysklad_get_order failed: Not found in МойСклад")


async def test_sales_report_tool(connected, ms_route):
    ms_route("GET", "report/profit/byproduct").mock(return_value=ok({"meta": {"size": 1}, "rows": [
        {"assortment": {"name": "Cola"}, "sellQuantity": 2, "sellSum": 240000}]}))
    data = json.loads(await run(connected.id, "moysklad_sales_report", {"date_from": "2026-11-01"}))
    assert data["totals"]["sales_sum"] == 2400.0
    assert data["top_products"][0]["name"] == "Cola"


async def test_sales_report_tool_empty(connected, ms_route):
    ms_route("GET", "report/profit/byproduct").mock(return_value=ok({"rows": []}))
    text = await run(connected.id, "moysklad_sales_report", {"date_from": "2026-11-01", "date_to": "2026-11-02"})
    assert text == "No sales in МойСклад from 2026-11-01 00:00:00 to 2026-11-02 23:59:59."


@pytest.mark.parametrize("period", ["day", "week", "month"])
async def test_dashboard_tool(connected, ms_route, period):
    ms_route("GET", f"report/dashboard/{period}").mock(return_value=ok({"money": {"balance": 500}}))
    data = json.loads(await run(connected.id, "moysklad_dashboard", {"period": period}))
    assert data["period"] == period and data["money"]["balance"] == 5.0


async def test_dashboard_tool_invalid_period(connected, respx_mock):
    text = await run(connected.id, "moysklad_dashboard", {"period": "year"})
    assert text == "Error: invalid arguments for moysklad_dashboard: period: Must be day, week or month. Fix them and call the tool again."
    assert not respx_mock.calls


async def test_tool_provider_error_is_text(connected, ms_route):
    ms_route("GET", "report/dashboard/day").mock(return_value=err(500, "Internal"))
    text = await run(connected.id, "moysklad_dashboard", {})
    assert text.startswith("Error: moysklad_dashboard failed:") and "500" in text


# ----------------------------------------------------------------------------- gated write tools


async def test_create_counterparty_tool_impl_payload(connected, ms_route):
    route = ms_route("POST", "entity/counterparty").mock(return_value=ok({"id": AGENT_ID, "name": "Ali"}))
    data = json.loads(await run(connected.id, "moysklad_create_counterparty",
                                {"name": "Ali", "phone": "+998901234567", "company_type": "entrepreneurUZ",
                                 "description": "From Instagram"}))
    assert data["id"] == AGENT_ID
    body = json.loads(route.calls.last.request.read())
    assert body == {"name": "Ali", "phone": "+998901234567", "companyType": "entrepreneurUZ",
                    "description": "From Instagram"}


async def test_create_order_tool_impl_payload(connected, ms_route):
    route = ms_route("POST", "entity/customerorder").mock(return_value=ok({"id": ORDER_ID, "sum": 2400000}))
    data = json.loads(await run(connected.id, "moysklad_create_order", {
        "agent_id": AGENT_ID, "agent_name": "Ali",
        "positions": [{"id": PRODUCT_ID, "type": "variant", "name": "Cola", "quantity": 2, "price": 12000}],
        "description": "Deliver tomorrow",
    }))
    assert data["sum"] == 24000.0 and data["currency"] == "UZS"
    body = json.loads(route.calls.last.request.read())
    assert body["organization"]["meta"]["href"] == ORG_HREF
    assert body["agent"]["meta"]["href"].endswith(f"/entity/counterparty/{AGENT_ID}")
    assert body["positions"] == [{"quantity": 2.0, "price": 1200000, "assortment": {"meta": {
        "href": f"{ms.BASE_URL}/entity/variant/{PRODUCT_ID}", "type": "variant", "mediaType": "application/json"}}}]
    assert body["description"] == "Deliver tomorrow"
    assert "agent_name" not in body


async def test_create_order_tool_validation_text(connected, respx_mock):
    text = await run(connected.id, "moysklad_create_order", {"agent_id": AGENT_ID, "positions": []})
    assert text == "Error: invalid arguments for moysklad_create_order: positions: Add at least one position. Fix them and call the tool again."
    assert not respx_mock.calls
