"""AI tools over BILLZ, run the way the runner runs them (app.ai.tools.execute), plus the integration object."""

import json

import httpx
import pytest

from app.ai import tools as ai_tools
from app.integrations.billz import client as bz
from app.integrations.billz import integration
from app.integrations.billz.tools import TOOLS
from tests.integrations.billz.conftest import BASE, C1, S1, S2, billz_error

pytestmark = pytest.mark.respx(base_url=BASE, assert_all_called=False)

NAMES = {t.name for t in TOOLS}
WRITE_TOOLS = {"billz_create_client"}


def tool(name):
    return next(t for t in TOOLS if t.name == name)


def as_json(text: str):
    return json.loads(text)


def product(i, qty_main=10, qty_mall=10):
    return {"id": f"p{i}", "name": f"Item {i}", "sku": f"SKU{i}",
            "shop_measurement_values": [{"shop_id": "s1", "shop_name": "Main Store", "active_measurement_value": qty_main},
                                        {"shop_id": "s2", "shop_name": "Mall", "active_measurement_value": qty_mall}],
            "shop_prices": [{"shop_id": "s1", "retail_price": 1000, "retail_currency": "UZS"}]}


# ----------------------------------------------------------------------------- contract


def test_integration_contract():
    assert integration.id == "billz" and integration.title == "BILLZ"
    for s in (integration.prompt_scope, integration.prompt_actions, integration.prompt_hint,
              integration.prompt_approval):
        assert isinstance(s, str) and s.strip()
    assert integration.router.prefix == "/api/v1/connectors"
    paths = {r.path for r in integration.router.routes}
    assert all(p.startswith("/api/v1/connectors/billz/") for p in paths)
    assert integration.tools is TOOLS
    # Every tool named in the prompt hint exists.
    for word in integration.prompt_hint.replace(";", " ").replace(",", " ").split():
        if word.startswith("billz_"):
            assert word.rstrip(".") in NAMES


def test_registered_in_registry():
    from app.integrations import INTEGRATIONS
    assert integration in INTEGRATIONS


async def test_status_connected_and_not(user, connected):
    from tests.conftest import make_user
    other = make_user()
    assert await integration.status(connected.id) is True
    assert await integration.status(other.id) is False
    assert integration.account_summary(connected.id) == {"company_name": "Shop LLC", "shops_count": 2}
    assert integration.account_summary(other.id) is None


def test_tool_schemas():
    assert len(NAMES) == len(TOOLS)
    for t in TOOLS:
        assert t.connector == "billz"
        assert t.name.startswith("billz_")
        fn = t.schema["function"]
        assert fn["description"]
        assert set(fn["parameters"]["required"]) <= set(fn["parameters"]["properties"])


def test_only_write_tools_are_gated_and_all_have_summaries():
    assert {t.name for t in TOOLS if t.gated} == WRITE_TOOLS
    for t in TOOLS:
        if t.gated:
            assert t.summarize is not None


@pytest.mark.parametrize("args", [{}, {"first_name": None}, {"first_name": object(), "gender": 5},
                                  {"first_name": "A", "last_name": ["x"], "phone_number": {"a": 1}}, None, "garbage"])
def test_describe_never_raises(args):
    for t in TOOLS:
        title, detail = t.describe(args)
        assert isinstance(title, str) and isinstance(detail, str)


def test_create_client_summary():
    title, detail = tool("billz_create_client").describe(
        {"first_name": "Ali", "last_name": "Valiev", "phone_number": "+998901112233", "gender": "male",
         "date_of_birth": "1990-01-01"})
    assert title == "Add a customer to BILLZ"
    assert detail.splitlines() == ["Name: Ali Valiev", "Phone: +998901112233", "Birthday: 1990-01-01",
                                   "Gender: male"]


# ----------------------------------------------------------------------------- not connected


@pytest.mark.parametrize("name", sorted(NAMES))
async def test_every_tool_not_connected_gives_explicit_text(user, respx_mock, name):
    args = {"billz_get_client": {"client_id": C1}, "billz_create_client": {"first_name": "Ali"}}.get(name, {})
    out = await ai_tools.execute(user.id, name, args)
    assert out.startswith("Error: BILLZ is not connected")
    assert "Connectors" in out
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- read tools


async def test_list_shops_tool(connected, respx_mock):
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json={"shops": [{"id": "s1", "name": "Main"}]}))
    out = as_json(await ai_tools.execute(connected.id, "billz_list_shops", {}))
    assert out[0]["name"] == "Main"


async def test_list_shops_tool_empty(connected, respx_mock):
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json={"shops": []}))
    out = await ai_tools.execute(connected.id, "billz_list_shops", {})
    assert out.startswith("No shops found in BILLZ")


async def test_search_products_tool(connected, respx_mock):
    route = respx_mock.get("/v2/products").mock(return_value=httpx.Response(200, json={
        "count": 25, "products": [{**product(1), "main_image_url": "https://img"}]}))
    out = as_json(await ai_tools.execute(connected.id, "billz_search_products",
                                         {"query": "item", "page": 1, "include_out_of_stock": False}))
    assert out["next_page"] == 2 and out["total"] == 25
    item = out["items"][0]
    assert "image_url" not in item and "stocks" not in item
    assert item["shops"][0] == {"shop": "Main Store", "qty": 10.0, "price": 1000.0, "promo_price": None,
                                "currency": "UZS"}
    assert item["shops"][1]["price"] is None
    params = route.calls.last.request.url.params
    assert params["limit"] == "20" and params["search"] == "item" and "include_empty_stocks" not in params


async def test_search_products_tool_defaults_and_empty(connected, respx_mock):
    route = respx_mock.get("/v2/products").mock(return_value=httpx.Response(200, json={"products": []}))
    out = await ai_tools.execute(connected.id, "billz_search_products", {})
    assert out == ai_tools.EMPTY_RESULT
    assert route.calls.last.request.url.params["include_empty_stocks"] == "true"


async def test_low_stock_total(connected, respx_mock):
    respx_mock.get("/v2/products").mock(return_value=httpx.Response(200, json={
        "count": 3, "products": [product(1, 1, 1), product(2, 10, 0), product(3, 2, 2)]}))
    res = await bz.low_stock(connected.id, threshold=4)
    assert [x["name"] for x in res["items"]] == ["Item 1", "Item 3"]
    assert res["items"][0]["total_stock"] == 2.0
    assert res["scanned"] == 3 and res["complete"] is True


async def test_low_stock_per_shop_name(connected, respx_mock):
    respx_mock.get("/v2/products").mock(return_value=httpx.Response(200, json={
        "count": 2, "products": [product(1, 10, 0), product(2, 1, 50)]}))
    out = as_json(await ai_tools.execute(connected.id, "billz_low_stock", {"threshold": 0, "shop_name": "mall"}))
    assert out["items"] == [{"name": "Item 1", "sku": "SKU1",
                             "low": [{"shop_id": "s2", "shop_name": "Mall", "qty": 0.0}]}]


async def test_low_stock_scan_is_capped(connected, respx_mock):
    pages = []

    def handler(request):
        page = int(request.url.params["page"])
        pages.append(page)
        assert request.url.params["limit"] == "100"
        return httpx.Response(200, json={"count": 100000,
                                         "products": [product(page * 1000 + i, 0, 0) for i in range(100)]})

    respx_mock.get("/v2/products").mock(side_effect=handler)
    res = await bz.low_stock(connected.id, threshold=3)
    assert pages == [1, 2, 3, 4, 5]  # 5 pages max
    assert res["scanned"] == 500 and res["complete"] is False
    assert len(res["items"]) == 100  # result list capped


async def test_low_stock_custom_cap(connected, respx_mock):
    route = respx_mock.get("/v2/products").mock(return_value=httpx.Response(200, json={
        "count": 1000, "products": [product(i) for i in range(100)]}))
    res = await bz.low_stock(connected.id, max_pages=2)
    assert route.call_count == 2 and res["scanned"] == 200 and res["items"] == []


async def test_low_stock_tool_empty_text(connected, respx_mock):
    respx_mock.get("/v2/products").mock(return_value=httpx.Response(200, json={"count": 1, "products": [product(1)]}))
    out = await ai_tools.execute(connected.id, "billz_low_stock", {})
    assert out == "No products at or below that stock level (checked 1 products)."


async def test_search_clients_tool(connected, respx_mock):
    route = respx_mock.get("/v1/client").mock(return_value=httpx.Response(200, json={"clients": []}))
    out = await ai_tools.execute(connected.id, "billz_search_clients", {"query": "998", "page": 2})
    assert out == ai_tools.EMPTY_RESULT
    assert dict(route.calls.last.request.url.params) == {"page": "2", "limit": "20", "search": "998"}


async def test_get_client_tool(connected, respx_mock):
    respx_mock.get(f"/v1/customer/{C1}").mock(return_value=httpx.Response(200, json={"id": C1, "first_name": "Ali"}))
    respx_mock.get("/v1/debt").mock(return_value=httpx.Response(200, json={"data": []}))
    out = as_json(await ai_tools.execute(connected.id, "billz_get_client", {"client_id": C1.upper()}))
    assert out["name"] == "Ali" and out["debts"] == []


async def test_get_client_tool_missing_arg(connected):
    out = await ai_tools.execute(connected.id, "billz_get_client", {})
    assert out == "Error: invalid arguments for billz_get_client: client_id: This field is required. Fix them and call the tool again."


async def test_get_client_tool_not_found(connected, respx_mock):
    respx_mock.get(f"/v1/customer/{C1}").mock(return_value=billz_error(404, "nope"))
    out = await ai_tools.execute(connected.id, "billz_get_client", {"client_id": C1})
    assert out.startswith("Error: billz_get_client failed: Not found in BILLZ")


async def test_list_debts_tool(connected, respx_mock):
    route = respx_mock.get("/v1/debt").mock(return_value=httpx.Response(200, json={"count": 1, "data": [
        {"id": "d1", "customer": {"name": "Ali"}, "amount": None, "status": "unpaid"}]}))
    out = as_json(await ai_tools.execute(connected.id, "billz_list_debts", {"status": "unpaid", "query": "ali"}))
    assert out["items"][0]["customer_name"] == "Ali" and out["items"][0]["left"] is None
    assert dict(route.calls.last.request.url.params) == {"page": "1", "limit": "30", "status": "unpaid",
                                                         "search": "ali"}


async def test_list_debts_tool_bad_status_and_empty(connected, respx_mock):
    out = await ai_tools.execute(connected.id, "billz_list_debts", {"status": "whatever"})
    assert out.startswith("Error: invalid arguments for billz_list_debts: status:") and "unpaid" in out
    respx_mock.get("/v1/debt").mock(return_value=httpx.Response(200, json={"data": []}))
    assert await ai_tools.execute(connected.id, "billz_list_debts", {}) == ai_tools.EMPTY_RESULT


async def test_debt_stats_tool(connected, respx_mock):
    respx_mock.get("/v1/debt-stats").mock(return_value=httpx.Response(200, json={
        "total_debt_amount": 1000, "number_of_debtors": 2, "number_of_overdue_debts": None, "junk": 1}))
    out = as_json(await ai_tools.execute(connected.id, "billz_debt_stats", {}))
    assert out == {"total_debt_amount": 1000, "number_of_debtors": 2}


async def test_list_sales_tool_with_single_shop_string(connected, respx_mock):
    route = respx_mock.get("/v1/transaction-report-table").mock(
        return_value=httpx.Response(200, json={"rows": [{"order_id": "o1", "order_type": "SALE"}]}))
    out = as_json(await ai_tools.execute(connected.id, "billz_list_sales", {
        "start_date": "2026-11-01", "end_date": "2026-11-07", "shop_ids": S1, "order_type": "sale"}))
    assert out["items"][0]["id"] == "o1"
    params = route.calls.last.request.url.params
    assert params["shop_ids"] == S1 and params["order_types"] == "SALE" and params["start_date"] == "2026-11-01" and params["end_date"] == "2026-11-07"


async def test_list_sales_tool_bad_date_text(connected):
    out = await ai_tools.execute(connected.id, "billz_list_sales", {"start_date": "tomorrow"})
    assert out == "Error: invalid arguments for billz_list_sales: start_date: Enter a valid date. Fix them and call the tool again."


async def test_sales_totals_tool(connected, respx_mock):
    route = respx_mock.get("/v1/transaction-report-totals").mock(return_value=httpx.Response(200, json={
        "total_price": 5}))
    out = as_json(await ai_tools.execute(connected.id, "billz_sales_totals",
                                         {"shop_ids": [S1, S2, S1], "start_date": "2026-11-01"}))
    assert out["total"] == 5.0 and out["end_date"] == "2026-11-01"
    assert route.calls.last.request.url.params["shop_ids"] == f"{S1},{S2}"


async def test_sales_by_shop_tool(connected, respx_mock):
    route = respx_mock.get("/v1/general-report-table").mock(return_value=httpx.Response(200, json={
        "count": 2, "shop_stats_by_date": [
            {"date": "2026-11-01", "shop_name": "Main", "gross_sales": 100, "returns_count": 0, "orders_count": 3,
             "unknown": 7},
            "junk"]}))
    out = as_json(await ai_tools.execute(connected.id, "billz_sales_by_shop", {
        "start_date": "2026-11-01", "end_date": "2026-11-30", "detalization": "Day", "currency": "usd"}))
    assert out["detalization"] == "day" and out["total_rows"] == 2
    assert out["items"] == [{"date": "2026-11-01", "shop_name": "Main", "gross_sales": 100, "orders_count": 3}]
    params = route.calls.last.request.url.params
    assert params["detalization"] == "day" and params["currency"] == "USD" and "shop_ids" not in params


async def test_sales_by_shop_month(connected, respx_mock):
    route = respx_mock.get("/v1/general-report-table").mock(return_value=httpx.Response(200, json={}))
    res = await bz.sales_by_shop(connected.id, detalization="month")
    assert res["items"] == [] and route.calls.last.request.url.params["detalization"] == "month"


async def test_product_sales_tool_fetches_shops_and_clamps_limit(connected, respx_mock):
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json={"shops": [{"id": S1}, {"id": S2},
                                                                                     {"name": "no id"}]}))
    route = respx_mock.get("/v1/product-general-table").mock(return_value=httpx.Response(200, json={
        "products_stats_by_date": [{"product_name": "T-shirt", "product_sku": "", "net_sold_measurement_value": "3",
                                    "net_sales": 300, "net_profit": 100, "left_end_date": 7}, "junk"],
        "products_stats_total": {"net_sales": "300"}}))
    out = as_json(await ai_tools.execute(connected.id, "billz_product_sales", {"limit": 100}))
    assert out["items"] == [{"product": "T-shirt", "sku": None, "sold": 3.0, "net_sales": 300.0,
                             "net_profit": 100.0, "stock_left": 7.0}]
    assert out["total"] == {"net_sold_measurement_value": None, "net_sales": 300.0, "net_profit": None}
    params = route.calls.last.request.url.params
    assert params["shop_ids"] == f"{S1},{S2}" and params["limit"] == "100" and params["group_without_shops"] == "true"


async def test_product_sales_explicit_shops_and_min_limit(connected, respx_mock):
    shops = respx_mock.get("/v1/shop")
    route = respx_mock.get("/v1/product-general-table").mock(return_value=httpx.Response(200, json={}))
    res = await bz.product_sales(connected.id, shop_ids=[S1], limit=0)
    assert not shops.called and res["items"] == [] and res["total"] == {
        "net_sold_measurement_value": None, "net_sales": None, "net_profit": None}
    assert route.calls.last.request.url.params["limit"] == "1"


async def test_product_sales_no_shops_is_empty_without_report_call(connected, respx_mock):
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json={"shops": []}))
    report = respx_mock.get("/v1/product-general-table")
    out = await ai_tools.execute(connected.id, "billz_product_sales", {})
    assert out == ai_tools.EMPTY_RESULT and not report.called


async def test_read_tool_forbidden_text(connected, respx_mock):
    respx_mock.get("/v1/debt-stats").mock(return_value=billz_error(403, "permission denied"))
    out = await ai_tools.execute(connected.id, "billz_debt_stats", {})
    assert out.startswith("Error: billz_debt_stats failed:") and "no permission" in out


# ----------------------------------------------------------------------------- create_client (gated write)


@pytest.mark.parametrize("args,expected", [
    ({"first_name": " Ali ", "last_name": " Valiev ", "phone_number": "998 (90) 111-22-33", "gender": "male",
      "date_of_birth": "1990-05-05T00:00:00"},
     {"first_name": "Ali", "last_name": "Valiev", "phone_number": "+998901112233", "gender": 1,
      "date_of_birth": "1990-05-05"}),
    ({"first_name": "Malika", "phone_number": "+998 90 111 22 33", "gender": "female"},
     {"first_name": "Malika", "phone_number": "+998901112233", "gender": 2}),
    ({"first_name": "X", "gender": "", "last_name": "", "phone_number": "", "date_of_birth": None},
     {"first_name": "X"}),
    ({"first_name": "Yo", "gender": "Male", "phone_number": "901112233"}, {"first_name": "Yo", "gender": 1,
                                                                         "phone_number": "+998901112233"}),
])
async def test_create_client_payload(connected, respx_mock, args, expected):
    route = respx_mock.post("/v1/client").mock(return_value=httpx.Response(200, json={"id": "new-1"}))
    out = as_json(await ai_tools.execute(connected.id, "billz_create_client", args))
    assert json.loads(route.calls.last.request.content) == expected
    assert route.calls.last.request.headers["authorization"] == "Bearer acc-1"
    assert out["id"] == "new-1"
    assert out["name"] == " ".join(x for x in (expected["first_name"], expected.get("last_name")) if x)


async def test_create_client_bad_birthday_is_not_sent(connected, respx_mock):
    route = respx_mock.post("/v1/client")
    out = await ai_tools.execute(connected.id, "billz_create_client", {"first_name": "A", "date_of_birth": "05/05/90"})
    assert out == "Error: invalid arguments for billz_create_client: date_of_birth: Enter a valid date. Fix them and call the tool again."
    assert not route.called


async def test_create_client_missing_first_name(connected, respx_mock):
    route = respx_mock.post("/v1/client")
    out = await ai_tools.execute(connected.id, "billz_create_client", {"last_name": "V"})
    assert out == "Error: invalid arguments for billz_create_client: first_name: This field is required. Fix them and call the tool again."
    assert not route.called


async def test_create_client_rejected_by_billz(connected, respx_mock):
    respx_mock.post("/v1/client").mock(return_value=billz_error(400, "phone number already exists"))
    out = await ai_tools.execute(connected.id, "billz_create_client", {"first_name": "A", "phone_number": "+998901112233"})
    assert out.startswith("Error: billz_create_client failed: BILLZ rejected creating a customer")
    assert "already exists" in out


async def test_unknown_tool():
    assert (await ai_tools.execute(1, "billz_nope", {})).startswith("Error: unknown tool")
