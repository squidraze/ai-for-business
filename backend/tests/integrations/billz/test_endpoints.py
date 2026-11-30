"""GET endpoints: shapes the mobile app expects (billz.api.ts), empty, pagination, params, error mapping."""

from datetime import datetime, timedelta

import httpx
import pytest

from app.integrations.billz import client as bz
from tests.conftest import error_code
from tests.integrations.billz.conftest import BASE, C1, S1, S2, billz_error

pytestmark = pytest.mark.respx(base_url=BASE, assert_all_called=False)

URL = "/api/v1/connectors/billz"

PRODUCT_KEYS = {"id", "name", "sku", "barcode", "brand", "categories", "unit", "image_url", "price", "currency",
                "total_stock", "stocks", "prices"}
CLIENT_KEYS = {"id", "name", "phones", "balance", "first_purchase", "last_purchase", "created_at"}
DETAIL_KEYS = CLIENT_KEYS | {"birth_date", "registered_shop", "purchase_amount", "debt_amount", "average_purchase",
                             "visits_count", "groups", "tags", "notes", "debts", "debts_available"}
DEBT_KEYS = {"id", "order_number", "customer_id", "customer_name", "phones", "amount", "paid_amount", "left",
             "status", "repayment_date", "created_at", "shop_name", "comment"}
SALE_KEYS = {"id", "order_id", "number", "date", "type", "shop_name", "customer_name", "seller_names",
             "cashier_name", "items_sold", "items_returned", "total", "gross_sales", "discount_percent", "payments"}
TOTALS_KEYS = {"start_date", "end_date", "gross_sales", "total", "items_sold", "items_returned", "discount_percent",
               "average_item_price", "payments"}

PRODUCT = {
    "id": "p1", "name": "T-shirt", "sku": "TS-1", "barcode": "4780000000001", "brand_name": "Acme",
    "categories": [{"name": "Clothes"}, {"name": None}, "junk"],
    "measurement_unit": {"short_name": "pcs"}, "main_image_url": "https://img/1.jpg",
    "shop_measurement_values": [
        {"shop_id": "s1", "shop_name": "Main", "active_measurement_value": 4},
        {"shop_id": "s2", "shop_name": "Mall", "active_measurement_value": None}, "junk"],
    "shop_prices": [
        {"shop_id": "s1", "shop_name": "Main", "retail_price": "120000", "retail_currency": "UZS", "promo_price": 0},
        {"shop_id": "s2", "shop_name": "Mall", "retail_price": 0}],
}


def today_tashkent() -> str:
    return datetime.now(bz.TZ).date().isoformat()


# ----------------------------------------------------------------------------- shops


async def test_shops(authed, connected, respx_mock):
    route = respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json={"count": 3, "shops": [
        {"id": "s1", "name": "Main", "address": "Tashkent", "phone_numbers": ["+1", "+2", "+3", "+4"]},
        {"id": "s2", "name": "Old", "deleted_at": "2026-01-01"},
        "junk",
        {"id": "s3", "name": "Mall", "address": "", "phone_numbers": None},
    ]}))
    r = await authed.get(f"{URL}/shops")
    assert r.status_code == 200
    assert r.json() == {"items": [
        {"id": "s1", "name": "Main", "address": "Tashkent", "phones": ["+1", "+2", "+3"]},
        {"id": "s3", "name": "Mall", "address": None, "phones": []},
    ]}
    assert dict(route.calls.last.request.url.params) == {"page": "1", "limit": "100"}


@pytest.mark.parametrize("body", [{"count": 0, "shops": []}, {}, {"shops": None}])
async def test_shops_empty(authed, connected, respx_mock, body):
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json=body))
    r = await authed.get(f"{URL}/shops")
    assert r.status_code == 200 and r.json() == {"items": []}


# ----------------------------------------------------------------------------- products


async def test_products_shape_and_params(authed, connected, respx_mock):
    route = respx_mock.get("/v2/products").mock(
        return_value=httpx.Response(200, json={"count": 61, "products": [PRODUCT, "junk"]}))
    r = await authed.get(f"{URL}/products", params={"q": "  shirt ", "page": 2})
    assert r.status_code == 200
    body = r.json()
    assert body["next"] == 3 and body["total"] == 61
    p = body["items"][0]
    assert set(p) == PRODUCT_KEYS
    assert p["brand"] == "Acme" and p["unit"] == "pcs" and p["categories"] == ["Clothes"]
    assert p["price"] == 120000.0 and p["currency"] == "UZS"
    assert p["total_stock"] == 4.0
    assert p["stocks"] == [{"shop_id": "s1", "shop_name": "Main", "qty": 4.0},
                           {"shop_id": "s2", "shop_name": "Mall", "qty": 0.0}]
    assert p["prices"][0]["promo_price"] is None and p["prices"][1]["currency"] is None
    assert dict(route.calls.last.request.url.params) == {
        "page": "2", "limit": "30", "search": "shirt", "include_empty_stocks": "true"}


async def test_products_last_page_and_empty_query(authed, connected, respx_mock):
    route = respx_mock.get("/v2/products").mock(
        return_value=httpx.Response(200, json={"count": 31, "products": [{"id": "p", "name": None}]}))
    r = await authed.get(f"{URL}/products", params={"q": "", "page": 2})
    body = r.json()
    assert body["next"] is None and body["total"] == 31
    item = body["items"][0]
    assert item["name"] == "" and item["price"] is None and item["total_stock"] == 0 and item["unit"] is None
    assert "search" not in route.calls.last.request.url.params


async def test_products_without_count_uses_page_fullness(connected, respx_mock):
    respx_mock.get("/v2/products").mock(
        return_value=httpx.Response(200, json={"products": [{"id": str(i)} for i in range(5)]}))
    res = await bz.list_products(connected.id, limit=5)
    assert res["next"] == 2 and res["total"] is None
    res = await bz.list_products(connected.id, limit=6)
    assert res["next"] is None


async def test_products_long_search_is_cut(connected, respx_mock):
    route = respx_mock.get("/v2/products").mock(return_value=httpx.Response(200, json={"products": []}))
    await bz.list_products(connected.id, q="x" * 300, include_empty=False)
    params = route.calls.last.request.url.params
    assert len(params["search"]) == 100 and "include_empty_stocks" not in params


async def test_products_empty(authed, connected, respx_mock):
    respx_mock.get("/v2/products").mock(return_value=httpx.Response(200, json={"count": 0, "products": []}))
    r = await authed.get(f"{URL}/products")
    assert r.status_code == 200 and r.json() == {"items": [], "next": None, "total": 0}


@pytest.mark.parametrize("page", [0, -1, 1001, "abc"])
async def test_products_bad_page_is_422(authed, connected, page):
    r = await authed.get(f"{URL}/products", params={"page": page})
    assert r.status_code == 422


# ----------------------------------------------------------------------------- clients


async def test_clients(authed, connected, respx_mock):
    route = respx_mock.get("/v1/client").mock(return_value=httpx.Response(200, json={"count": 1, "clients": [
        {"id": "c1", "first_name": "Ali", "last_name": "Valiev", "phone_numbers": ["+998901112233", 5],
         "balance": "15000.5", "first_transaction_date": "2026-01-01", "last_transaction_date": "",
         "created_at": "2025-12-01"},
        {"id": "c2", "company_name": "OOO Firm"},
        {"id": "c3"},
    ]}))
    r = await authed.get(f"{URL}/clients", params={"q": "ali"})
    assert r.status_code == 200
    items = r.json()["items"]
    assert all(set(c) == CLIENT_KEYS for c in items)
    assert items[0] == {"id": "c1", "name": "Ali Valiev", "phones": ["+998901112233"], "balance": 15000.5,
                        "first_purchase": "2026-01-01", "last_purchase": None, "created_at": "2025-12-01"}
    assert items[1]["name"] == "OOO Firm" and items[2]["name"] == "" and items[2]["balance"] is None
    assert dict(route.calls.last.request.url.params) == {"page": "1", "limit": "30", "search": "ali"}


async def test_clients_empty(authed, connected, respx_mock):
    respx_mock.get("/v1/client").mock(return_value=httpx.Response(200, json={"count": 0, "clients": None}))
    r = await authed.get(f"{URL}/clients")
    assert r.status_code == 200 and r.json() == {"items": [], "next": None, "total": 0}


CUSTOMER = {
    "id": C1, "first_name": "Ali", "last_name": "Valiev", "phone_numbers": ["+998901112233"], "balance": 100,
    "first_purchase_date": "2026-01-02", "last_purchase_date": "2026-11-20", "date_of_birth": "1990-05-05",
    "registered_shop": {"name": "Main"}, "purchase_amount": "5000000", "debt_amount": 200000,
    "average_purchase_amount": 250000, "visits_count": 20, "group_names": ["VIP", 1], "tag_names": ["loyal"],
    "notes": [{"value": "calls often"}, {"value": ""}, "junk"],
}


async def test_client_detail_with_debts(authed, connected, respx_mock):
    respx_mock.get(f"/v1/customer/{C1}").mock(return_value=httpx.Response(200, json=CUSTOMER))
    debts = respx_mock.get("/v1/debt").mock(return_value=httpx.Response(200, json={"count": 1, "data": [{
        "id": "d1", "order_number": "A-1", "customer": {"id": "c1", "first_name": "Ali", "last_name": "V"},
        "contact_phones": ["+1", "+2", "+3"], "amount": "300000", "paid_amount": "100000", "status": "partial_paid",
        "repayment_date": "2026-12-01", "created_at": "2026-11-01", "shop": {"name": "Main"},
        "comment": "x" * 500}]}))
    r = await authed.get(f"{URL}/clients/{C1}")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == DETAIL_KEYS
    assert body["first_purchase"] == "2026-01-02" and body["last_purchase"] == "2026-11-20"
    assert body["registered_shop"] == "Main" and body["purchase_amount"] == 5000000.0
    assert body["groups"] == ["VIP"] and body["notes"] == ["calls often"] and body["visits_count"] == 20
    assert body["debts_available"] is True
    d = body["debts"][0]
    assert set(d) == DEBT_KEYS
    assert d["left"] == 200000.0 and d["customer_name"] == "Ali V" and len(d["phones"]) == 2
    assert len(d["comment"]) == 200
    assert dict(debts.calls.last.request.url.params) == {"page": "1", "limit": "20", "customer_id": C1}


async def test_client_detail_debts_forbidden_still_returns_client(authed, connected, respx_mock):
    respx_mock.get(f"/v1/customer/{C1}").mock(return_value=httpx.Response(200, json={**CUSTOMER, "visits_count": "x"}))
    respx_mock.get("/v1/debt").mock(return_value=billz_error(403, "permission denied"))
    r = await authed.get(f"{URL}/clients/{C1}")
    assert r.status_code == 200
    assert r.json()["debts"] == [] and r.json()["debts_available"] is False
    assert r.json()["visits_count"] is None


async def test_client_detail_debts_other_error_propagates(authed, connected, respx_mock):
    respx_mock.get(f"/v1/customer/{C1}").mock(return_value=httpx.Response(200, json=CUSTOMER))
    respx_mock.get("/v1/debt").mock(return_value=billz_error(500, "boom"))
    r = await authed.get(f"{URL}/clients/{C1}")
    assert r.status_code == 502 and error_code(r) == "billz_unavailable"


@pytest.mark.parametrize("resp", [billz_error(404, "customer not found"), httpx.Response(200, json={}),
                                  httpx.Response(200, json={"id": ""})])
async def test_client_detail_not_found(authed, connected, respx_mock, resp):
    respx_mock.get(f"/v1/customer/{C1}").mock(return_value=resp)
    r = await authed.get(f"{URL}/clients/{C1}")
    assert r.status_code == 404 and error_code(r) == "billz_not_found"


# ----------------------------------------------------------------------------- sales


SALE_ROW = {
    "row_id": "r1", "order_id": "o1", "external_id": "000123", "date": "2026-11-30 10:00", "order_type": "SALE",
    "shop_name": "Main", "customer_name": "Ali", "seller_names": ["Bob", 3], "cashier_name": "Eve",
    "sold_measurement_value": 2, "returned_measurement_value": 0, "total_price": "240000", "gross_sales": 250000,
    "discount_percent": "4", "payments": [{"payment_type_name": "Cash", "sum": 240000}, "junk"],
}


async def test_sales_default_period_is_today_in_tashkent(authed, connected, respx_mock):
    route = respx_mock.get("/v1/transaction-report-table").mock(
        return_value=httpx.Response(200, json={"count": 1, "rows": [SALE_ROW]}))
    r = await authed.get(f"{URL}/sales")
    assert r.status_code == 200
    body = r.json()
    t = today_tashkent()
    assert body["start_date"] == t and body["end_date"] == t
    assert body["next"] is None and body["total"] == 1
    s = body["items"][0]
    assert set(s) == SALE_KEYS
    assert s["id"] == "r1" and s["number"] == "000123" and s["total"] == 240000.0 and s["seller_names"] == ["Bob"]
    assert s["payments"] == [{"type": "Cash", "sum": 240000.0}]
    assert dict(route.calls.last.request.url.params) == {
        "start_date": t, "end_date": t, "page": "1", "limit": "30"}


async def test_sales_period_start_only_and_swapped(connected, respx_mock):
    route = respx_mock.get("/v1/transaction-report-table").mock(return_value=httpx.Response(200, json={"rows": []}))
    res = await bz.list_sales(connected.id, start="2026-11-05")
    assert (res["start_date"], res["end_date"]) == ("2026-11-05", "2026-11-05")
    res = await bz.list_sales(connected.id, start="2026-11-20T10:00:00", end="2026-11-01")
    assert (res["start_date"], res["end_date"]) == ("2026-11-01", "2026-11-20")
    res = await bz.list_sales(connected.id, end="2026-11-01")  # start defaults to today → swapped
    assert res["end_date"] == today_tashkent() and res["start_date"] == "2026-11-01"
    res = await bz.list_sales(connected.id, shop_ids=[S1, "", S2.upper(), S1], order_type="RETURN")
    params = route.calls.last.request.url.params
    assert params["shop_ids"] == f"{S1},{S2}" and params["order_types"] == "RETURN"
    assert res["items"] == [] and res["next"] is None


async def test_period_default_days(monkeypatch):
    monkeypatch.setattr(bz, "today", lambda: datetime(2026, 11, 30).date())
    assert bz._period(None, None, default_days=7) == ("2026-11-24", "2026-11-30")
    assert bz._period(None, None) == ("2026-11-30", "2026-11-30")


@pytest.mark.parametrize("params,field", [({"start_date": "30.11.2026"}, "start_date"),
                                          ({"end_date": "yesterday"}, "end_date")])
async def test_sales_bad_date_is_422(authed, connected, respx_mock, params, field):
    r = await authed.get(f"{URL}/sales", params=params)
    assert r.status_code == 422 and r.json()["detail"]["fields"] == {field: "invalid_date"}
    assert not respx_mock.calls


async def test_client_bad_date_is_400(connected, respx_mock):
    with pytest.raises(bz.IntegrationError) as e:
        await bz.list_sales(connected.id, start="30.11.2026")
    assert e.value.code == "billz_invalid_request"
    assert not respx_mock.calls


async def test_sales_bad_order_type(connected):
    with pytest.raises(bz.IntegrationError) as e:
        await bz.list_sales(connected.id, order_type="REFUND")
    assert e.value.code == "billz_invalid_request"


async def test_sales_empty(authed, connected, respx_mock):
    respx_mock.get("/v1/transaction-report-table").mock(return_value=httpx.Response(200, json={"count": 0}))
    r = await authed.get(f"{URL}/sales", params={"start_date": "2026-11-01", "end_date": "2026-11-30"})
    assert r.status_code == 200 and r.json()["items"] == []


async def test_sales_totals(authed, connected, respx_mock):
    route = respx_mock.get("/v1/transaction-report-totals").mock(return_value=httpx.Response(200, json={
        "gross_sales": "1000", "total_price": 900, "sold_measurement_value": 10, "returned_measurement_value": 1,
        "discount_percent": 10, "average_product_price": "90", "payments": [{"payment_type_name": "Card", "sum": 900}]}))
    r = await authed.get(f"{URL}/sales/totals", params={"start_date": "2026-11-01", "end_date": "2026-11-30"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == TOTALS_KEYS
    assert body["gross_sales"] == 1000.0 and body["average_item_price"] == 90.0
    assert body["payments"] == [{"type": "Card", "sum": 900.0}]
    assert dict(route.calls.last.request.url.params) == {"start_date": "2026-11-01", "end_date": "2026-11-30"}


async def test_sales_totals_empty_period(authed, connected, respx_mock):
    respx_mock.get("/v1/transaction-report-totals").mock(return_value=httpx.Response(200, json={}))
    r = await authed.get(f"{URL}/sales/totals")
    body = r.json()
    assert r.status_code == 200 and body["payments"] == [] and body["total"] is None


# ----------------------------------------------------------------------------- error mapping


@pytest.mark.parametrize("resp,status,code", [
    (billz_error(400, "bad filter"), 400, "billz_invalid_request"),
    (billz_error(422, "unprocessable"), 400, "billz_invalid_request"),
    (billz_error(403, "permission denied"), 403, "billz_forbidden"),
    (billz_error(403, "company is blocked"), 403, "billz_company_blocked"),
    (httpx.Response(403, json={"error": {"code": "blocked", "message": "Company blocked"}}), 403,
     "billz_company_blocked"),
    (billz_error(404, "nope"), 404, "billz_not_found"),
    (billz_error(429, "slow down"), 429, "billz_rate_limited"),
    (billz_error(500, "boom"), 502, "billz_unavailable"),
    (httpx.Response(503, text="Service Unavailable"), 502, "billz_unavailable"),
    (billz_error(409, "conflict"), 502, "billz_unavailable"),
])
async def test_provider_error_mapping(authed, connected, respx_mock, resp, status, code):
    respx_mock.get("/v1/shop").mock(return_value=resp)
    r = await authed.get(f"{URL}/shops")
    assert r.status_code == status, r.text
    detail = r.json()["detail"]
    assert detail["code"] == code and detail["message"]


async def test_forbidden_message_explains_how_to_fix(authed, connected, respx_mock):
    respx_mock.get("/v1/shop").mock(return_value=billz_error(403, "permission denied"))
    r = await authed.get(f"{URL}/shops")
    assert "Integration keys" in r.json()["detail"]["message"]


async def test_rate_limit_retry_then_success(authed, connected, respx_mock, fast_billz):
    route = respx_mock.get("/v1/shop").mock(side_effect=[billz_error(429, "x"), billz_error(429, "x"),
                                                         httpx.Response(200, json={"shops": []})])
    r = await authed.get(f"{URL}/shops")
    assert r.status_code == 200 and route.call_count == 3
    assert [s for s in fast_billz if s >= 1] == [1.0, 2.0]


async def test_5xx_retried_once_then_success(authed, connected, respx_mock):
    route = respx_mock.get("/v1/shop").mock(side_effect=[billz_error(500, "x"), httpx.Response(200, json={})])
    r = await authed.get(f"{URL}/shops")
    assert r.status_code == 200 and route.call_count == 2


@pytest.mark.parametrize("exc,status", [(httpx.ConnectTimeout("t"), 504), (httpx.ConnectError("x"), 502)])
async def test_network_errors_on_data_call(authed, connected, respx_mock, exc, status):
    respx_mock.get("/v1/shop").mock(side_effect=exc)
    r = await authed.get(f"{URL}/shops")
    assert r.status_code == status and error_code(r) == "billz_unavailable"


async def test_non_json_success_is_treated_as_empty(authed, connected, respx_mock):
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, text="ok"))
    r = await authed.get(f"{URL}/shops")
    assert r.status_code == 200 and r.json() == {"items": []}


async def test_list_body_success_is_wrapped(connected, respx_mock):
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json=[{"id": "s"}]))
    assert await bz.list_shops(connected.id) == []


def test_error_text_variants():
    r = httpx.Response(400)
    assert bz._error_text({}, r) == "HTTP 400"
    assert bz._error_text({"message": "bad", "error": "bad"}, r) == "bad"
    assert bz._error_text({"message": "bad", "error": {"code": "E1"}}, r) == "bad — E1"
    assert bz._error_text({"message": 0, "error": ""}, r) == "HTTP 400"


def test_helpers():
    assert bz._num("x") is None and bz._num("") is None and bz._num("1.5") == 1.5 and bz._num([1]) is None
    assert bz._ids(None) is None and bz._ids(["", None]) is None and bz._ids([S1, S2]) == f"{S1},{S2}"
    assert bz._name(None, None, None) is None and bz._name("A", None) == "A"
    assert bz.today() == (datetime.utcnow() + timedelta(hours=5)).date()
