"""GET/POST endpoints: shapes the mobile app expects, empty pages, pagination, filters, not connected."""

import json
from urllib.parse import parse_qs

import httpx
import pytest

from app.integrations.retailcrm import client as crm

from .conftest import BASE

P = "/api/v1/connectors/retailcrm"

STATUSES = {"success": True, "statuses": {
    "new": {"code": "new", "name": "New", "group": "new", "ordering": 10, "active": True},
    "complete": {"code": "complete", "name": "Completed", "group": "complete", "ordering": 50, "active": True},
    "old": {"code": "old", "name": "Old", "group": "cancel", "ordering": 1, "active": False},
    "assembling": {"code": "assembling", "name": "Assembling", "group": "assembling", "ordering": 20},
}}

ORDER = {
    "id": 101, "number": "1234A", "status": "new", "totalSumm": "150000.5", "summ": 140000, "prepaySum": 0,
    "currency": "UZS", "firstName": "Ali", "lastName": "Valiyev", "phone": "+998901234567", "email": "a@b.uz",
    "createdAt": "2024-03-21 05:14:07", "statusUpdatedAt": "2024-03-22 10:00:00", "fullPaidAt": None,
    "site": "main", "customer": {"id": 7, "firstName": "Ali"},
    "items": [
        {"offer": {"displayName": "Shirt L", "article": "SH-1"}, "quantity": 2, "initialPrice": 50000},
        {"productName": "Gift wrap", "quantity": 1, "initialPrice": "0", "isCanceled": True},
    ],
    "delivery": {"cost": 10000, "address": {"text": "Tashkent, <b>Chilonzor</b> 1"}},
    "customerComment": "Call before", "managerComment": "x" * 600, "statusComment": None,
}

ORDER_KEYS = {"id", "number", "status", "status_name", "total", "currency", "customer_name", "phone", "email",
              "created_at", "items_count", "site", "url"}
ORDER_DETAIL_KEYS = ORDER_KEYS | {"customer_id", "items", "subtotal", "prepaid", "delivery_cost", "delivery_address",
                                  "customer_comment", "manager_comment", "status_comment", "status_updated_at",
                                  "paid_at"}
CUSTOMER_KEYS = {"id", "name", "phone", "email", "orders_count", "total_spent", "average_check", "created_at", "vip",
                 "bad", "url"}
CUSTOMER_DETAIL_KEYS = CUSTOMER_KEYS | {"phones", "address", "site", "personal_discount", "notes", "orders"}


def page(key, items, current=1, total_pages=1, total=None):
    return {"success": True, key: items, "pagination": {"limit": 20, "totalCount": total if total is not None else len(items),
                                                         "currentPage": current, "totalPageCount": total_pages}}


def _code(r):
    return r.json()["detail"]["code"]


def mock_statuses(respx_mock, status=200, body=None):
    return respx_mock.get(f"{BASE}/api/v5/reference/statuses").mock(
        return_value=httpx.Response(status, json=body if body is not None else STATUSES))


# ----------------------------------------------------------------------------- not connected


@pytest.mark.parametrize("method,path,body", [
    ("get", "/orders", None), ("get", "/orders/1", None), ("get", "/customers", None), ("get", "/customers/1", None),
    ("post", "/customers/1/notes", {"text": "hi"}), ("get", "/statuses", None),
])
async def test_not_connected_is_409(authed, respx_mock, method, path, body):
    kwargs = {"json": body} if body is not None else {}
    r = await getattr(authed, method)(P + path, **kwargs)
    assert r.status_code == 409
    assert _code(r) == "retailcrm_not_connected"
    assert len(respx_mock.calls) == 0


async def test_endpoints_require_auth(api):
    assert (await api.get(P + "/orders")).status_code == 401


# ----------------------------------------------------------------------------- orders


async def test_orders_list_shape_and_pagination(authed, connected, respx_mock):
    route = respx_mock.get(f"{BASE}/api/v5/orders").mock(
        return_value=httpx.Response(200, json=page("orders", [ORDER], current=2, total_pages=3, total=45)))
    mock_statuses(respx_mock)
    r = await authed.get(P + "/orders", params={"page": 2})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["next"] == 3 and body["total"] == 45
    o = body["items"][0]
    assert ORDER_KEYS <= set(o)
    assert o["id"] == "101" and o["number"] == "1234A"
    assert o["status_name"] == "New"
    assert o["total"] == 150000.5
    assert o["customer_name"] == "Ali Valiyev"
    assert o["created_at"] == "2024-03-21T05:14:07"  # 'Y-m-d H:i:s' → ISO
    assert o["items_count"] == 1  # canceled line excluded
    assert o["url"] == f"{BASE}/orders/101/edit"
    params = route.calls.last.request.url.params
    assert params["limit"] == "20" and params["page"] == "2"


async def test_orders_last_page_next_is_null(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/orders").mock(
        return_value=httpx.Response(200, json=page("orders", [ORDER], current=3, total_pages=3)))
    mock_statuses(respx_mock)
    r = await authed.get(P + "/orders", params={"page": 3})
    assert r.json()["next"] is None


async def test_orders_empty(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/orders").mock(
        return_value=httpx.Response(200, json={"success": True, "orders": [], "pagination": {}}))
    mock_statuses(respx_mock)
    r = await authed.get(P + "/orders")
    assert r.status_code == 200
    assert r.json() == {"items": [], "next": None, "total": None}


async def test_orders_search_by_number_vs_customer(authed, connected, respx_mock):
    route = respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=page("orders", [])))
    mock_statuses(respx_mock)
    await authed.get(P + "/orders", params={"q": " 1234A "})
    params = route.calls.last.request.url.params
    assert params.get_list("filter[numbers][]") == ["1234A"]
    assert "filter[customer]" not in params
    await authed.get(P + "/orders", params={"q": "Ali Valiyev"})
    params = route.calls.last.request.url.params
    assert params["filter[customer]"] == "Ali Valiyev"
    assert "filter[numbers][]" not in params


async def test_orders_query_validation(authed, connected):
    assert (await authed.get(P + "/orders", params={"page": 0})).status_code == 422
    assert (await authed.get(P + "/orders", params={"q": "x" * 256})).status_code == 422


async def test_orders_without_reference_access_show_codes(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=page("orders", [ORDER])))
    mock_statuses(respx_mock, 403, {"success": False, "errorMsg": "Access denied"})
    r = await authed.get(P + "/orders")
    assert r.status_code == 200
    assert r.json()["items"][0]["status_name"] == "new"


async def test_order_detail(authed, connected, respx_mock):
    route = respx_mock.get(f"{BASE}/api/v5/orders/101").mock(
        return_value=httpx.Response(200, json={"success": True, "order": ORDER}))
    mock_statuses(respx_mock)
    r = await authed.get(P + "/orders/101")
    assert r.status_code == 200, r.text
    o = r.json()
    assert ORDER_DETAIL_KEYS <= set(o)
    assert route.calls.last.request.url.params["by"] == "id"
    assert o["customer_id"] == "7"
    assert o["items"][0] == {"name": "Shirt L", "article": "SH-1", "quantity": 2.0, "price": 50000.0, "canceled": False}
    assert o["items"][1]["name"] == "Gift wrap" and o["items"][1]["canceled"] is True
    assert o["delivery_address"] == "Tashkent, Chilonzor 1"  # HTML stripped
    assert o["manager_comment"].endswith("…") and len(o["manager_comment"]) == 501
    assert o["status_updated_at"] == "2024-03-22T10:00:00"
    assert o["paid_at"] is None and o["status_comment"] is None


async def test_order_detail_minimal_payload_does_not_crash(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/orders/5").mock(
        return_value=httpx.Response(200, json={"success": True, "order": {"id": 5, "items": ["junk", None],
                                                                          "customer": "junk", "delivery": None}}))
    mock_statuses(respx_mock)
    r = await authed.get(P + "/orders/5")
    assert r.status_code == 200
    o = r.json()
    assert o["number"] == "5" and o["items"] == [] and o["customer_id"] is None and o["total"] is None


async def test_order_detail_not_found(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/orders/999").mock(
        return_value=httpx.Response(404, json={"success": False, "errorMsg": "Not found"}))
    r = await authed.get(P + "/orders/999")
    assert r.status_code == 404
    assert _code(r) == "retailcrm_not_found"


async def test_order_detail_missing_order_key_is_not_found(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/orders/9").mock(return_value=httpx.Response(200, json={"success": True}))
    r = await authed.get(P + "/orders/9")
    assert r.status_code == 404
    assert _code(r) == "retailcrm_not_found"


@pytest.mark.parametrize("bad", ["abc", "1A", "-1"])
async def test_order_detail_non_numeric_id(authed, connected, respx_mock, bad):
    r = await authed.get(P + f"/orders/{bad}")
    assert r.status_code == 422
    assert r.json()["detail"]["fields"] == {"order_id": "retailcrm_invalid_id"}
    assert len(respx_mock.calls) == 0


# ----------------------------------------------------------------------------- statuses


async def test_statuses_active_sorted_and_cached(authed, connected, respx_mock):
    route = mock_statuses(respx_mock)
    r = await authed.get(P + "/statuses")
    assert r.status_code == 200
    assert r.json() == {"items": [
        {"code": "new", "name": "New", "group": "new"},
        {"code": "assembling", "name": "Assembling", "group": "assembling"},
        {"code": "complete", "name": "Completed", "group": "complete"},
    ]}
    await authed.get(P + "/statuses")
    assert route.call_count == 1  # cached


async def test_statuses_list_form_and_empty(authed, connected, respx_mock):
    mock_statuses(respx_mock, body={"success": True, "statuses": [{"code": "a"}]})
    r = await authed.get(P + "/statuses")
    assert r.json() == {"items": [{"code": "a", "name": "a", "group": None}]}
    crm._status_cache.clear()
    mock_statuses(respx_mock, body={"success": True})
    r = await authed.get(P + "/statuses")
    assert r.status_code == 200 and r.json() == {"items": []}


# ----------------------------------------------------------------------------- customers


CUSTOMER = {"id": 7, "firstName": "Ali", "lastName": "Valiyev", "phones": [{"number": "+998901112233"}, {"number": "+998"},
                                                                           "junk"],
            "email": "a@b.uz", "ordersCount": 3, "totalSumm": 300000, "averageSumm": "100000",
            "createdAt": "2023-01-02 03:04:05", "vip": 1, "bad": None, "address": {"text": "Samarkand"},
            "site": "main", "personalDiscount": 5}


async def test_customers_list(authed, connected, respx_mock):
    route = respx_mock.get(f"{BASE}/api/v5/customers").mock(
        return_value=httpx.Response(200, json=page("customers", [CUSTOMER], total_pages=2)))
    r = await authed.get(P + "/customers", params={"q": " Ali ", "page": 1})
    assert r.status_code == 200
    body = r.json()
    assert body["next"] == 2
    c = body["items"][0]
    assert CUSTOMER_KEYS <= set(c)
    assert c["id"] == "7" and c["name"] == "Ali Valiyev" and c["phone"] == "+998901112233"
    assert c["vip"] is True and c["bad"] is False
    assert c["created_at"] == "2023-01-02T03:04:05"
    assert c["url"] == f"{BASE}/customers/7"
    params = route.calls.last.request.url.params
    assert params["filter[name]"] == "Ali" and params["limit"] == "20" and params["page"] == "1"


async def test_customers_list_without_query_and_empty(authed, connected, respx_mock):
    route = respx_mock.get(f"{BASE}/api/v5/customers").mock(return_value=httpx.Response(200, json=page("customers", [])))
    r = await authed.get(P + "/customers")
    assert r.status_code == 200 and r.json()["items"] == [] and r.json()["next"] is None
    assert "filter[name]" not in route.calls.last.request.url.params


async def test_customer_name_falls_back_to_patronymic(respx_mock):
    v = crm._customer_view(BASE, {"id": 1, "patronymic": "Olimovich"})
    assert v["name"] == "Olimovich" and v["phone"] is None
    assert crm._customer_view(BASE, {"id": 2})["name"] is None


async def test_customer_detail_with_notes_and_orders(authed, connected, respx_mock):
    c_route = respx_mock.get(f"{BASE}/api/v5/customers/7").mock(
        return_value=httpx.Response(200, json={"success": True, "customer": CUSTOMER}))
    n_route = respx_mock.get(f"{BASE}/api/v5/customers/notes").mock(return_value=httpx.Response(200, json={
        "success": True, "notes": [{"id": 1, "text": "<p>VIP client</p>", "createdAt": "2024-01-01 09:00:00"}, "junk"]}))
    o_route = respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=page("orders", [ORDER])))
    mock_statuses(respx_mock)
    r = await authed.get(P + "/customers/7")
    assert r.status_code == 200, r.text
    c = r.json()
    assert CUSTOMER_DETAIL_KEYS <= set(c)
    assert c["phones"] == ["+998901112233", "+998"]
    assert c["address"] == "Samarkand" and c["personal_discount"] == 5.0
    assert c["notes"] == [{"id": "1", "text": "VIP client", "created_at": "2024-01-01T09:00:00"}]
    assert c["orders"][0]["id"] == "101"
    assert c_route.calls.last.request.url.params["by"] == "id"
    assert n_route.calls.last.request.url.params.get_list("filter[customerIds][]") == ["7"]
    assert o_route.calls.last.request.url.params["filter[customerId]"] == "7"


async def test_customer_detail_notes_and_orders_fail_softly(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/customers/7").mock(
        return_value=httpx.Response(200, json={"success": True, "customer": CUSTOMER}))
    respx_mock.get(f"{BASE}/api/v5/customers/notes").mock(
        return_value=httpx.Response(403, json={"success": False, "errorMsg": "Access denied"}))
    respx_mock.get(f"{BASE}/api/v5/orders").mock(
        return_value=httpx.Response(403, json={"success": False, "errorMsg": "Access denied"}))
    r = await authed.get(P + "/customers/7")
    assert r.status_code == 200
    assert r.json()["notes"] == [] and r.json()["orders"] == []


async def test_customer_detail_not_found(authed, connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/customers/8").mock(return_value=httpx.Response(200, json={"success": True}))
    r = await authed.get(P + "/customers/8")
    assert r.status_code == 404 and _code(r) == "retailcrm_not_found"
    respx_mock.get(f"{BASE}/api/v5/customers/9").mock(
        return_value=httpx.Response(404, json={"success": False, "errorMsg": "Not found"}))
    r = await authed.get(P + "/customers/9")
    assert r.status_code == 404 and _code(r) == "retailcrm_not_found"


# ----------------------------------------------------------------------------- notes


async def test_add_note_over_api(authed, connected, respx_mock):
    route = respx_mock.post(f"{BASE}/api/v5/customers/notes/create").mock(
        return_value=httpx.Response(201, json={"success": True, "id": 55}))
    r = await authed.post(P + "/customers/7/notes", json={"text": "  Привет, call back  "})
    assert r.status_code == 200, r.text
    assert r.json() == {"id": "55", "customer_id": "7"}
    form = parse_qs(route.calls.last.request.content.decode())
    assert json.loads(form["note"][0]) == {"text": "Привет, call back", "customer": {"id": 7}}


@pytest.mark.parametrize("text", ["", "x" * 2001])
async def test_add_note_length_validated_by_schema(authed, connected, respx_mock, text):
    r = await authed.post(P + "/customers/7/notes", json={"text": text})
    assert r.status_code == 422
    assert len(respx_mock.calls) == 0


async def test_add_note_boundaries_in_client(connected, respx_mock):
    route = respx_mock.post(f"{BASE}/api/v5/customers/notes/create").mock(
        return_value=httpx.Response(200, json={"success": True, "id": 1}))
    await crm.add_customer_note(connected.id, "7", "a")
    await crm.add_customer_note(connected.id, "7", "b" * 2000)
    assert route.call_count == 2
    for text in ["", "   ", "c" * 2001, None]:
        with pytest.raises(crm.IntegrationError) as ei:
            await crm.add_customer_note(connected.id, "7", text)
        assert ei.value.code == "retailcrm_invalid_request"
    assert route.call_count == 2


async def test_add_note_whitespace_only_over_api(authed, connected, respx_mock):
    r = await authed.post(P + "/customers/7/notes", json={"text": "   "})
    assert r.status_code == 422 and r.json()["detail"]["fields"] == {"text": "required"}
    assert len(respx_mock.calls) == 0


# ----------------------------------------------------------------------------- summary / helpers


async def test_connectors_summary_lists_retailcrm(authed, connected):
    r = await authed.get("/api/v1/connectors")
    entry = next(x for x in r.json() if x["id"] == "retailcrm")
    assert entry == {"id": "retailcrm", "connected": True, "account": {"host": "shop.retailcrm.ru", "sites": ["main"]}}


def test_dt_conversion():
    assert crm._dt("2024-03-21 05:14:07") == "2024-03-21T05:14:07"
    assert crm._dt("2024-03-21T05:14:07") == "2024-03-21T05:14:07"
    assert crm._dt("2024-03-21") == "2024-03-21"
    assert crm._dt("") is None and crm._dt(None) is None and crm._dt(123) is None


def test_num_trim_name_helpers():
    assert crm._num("1.5") == 1.5 and crm._num(None) is None and crm._num("") is None and crm._num("x") is None
    assert crm._num([1]) is None
    assert crm._trim("  ") is None and crm._trim(5) is None and crm._trim("<i>a</i>") == "a"
    assert crm._name({"firstName": "A", "lastName": None}) == "A" and crm._name({}) is None


def test_account_summary_falls_back_to_base_url(user):
    from .conftest import connect_row
    from app.db import SessionLocal
    from app.integrations.retailcrm.models import RetailcrmConnection
    from sqlalchemy import select

    connect_row(user.id)
    with SessionLocal() as db:
        row = db.scalar(select(RetailcrmConnection).where(RetailcrmConnection.user_id == user.id))
        row.account = None
        db.commit()
    assert crm.account_summary(user.id) == {"host": "shop.retailcrm.ru", "sites": []}
