"""AI tools: run through app.ai.tools.execute, gating, summaries, and the write payloads."""

import json
from urllib.parse import parse_qs

import httpx
import pytest

from app.ai import tools as ai_tools
from app.integrations.errors import IntegrationError
from app.integrations.retailcrm import client as crm
from app.integrations.retailcrm import integration
from app.integrations.retailcrm.tools import TOOLS

from .conftest import BASE, connect_row
from .test_endpoints import CUSTOMER, ORDER, STATUSES, page

BY_NAME = {t.name: t for t in TOOLS}
GATED = {"retailcrm_create_order", "retailcrm_change_order_status", "retailcrm_add_customer_note",
         "retailcrm_create_customer"}
READ = set(BY_NAME) - GATED


def form_of(route):
    return {k: v[0] for k, v in parse_qs(route.calls.last.request.content.decode()).items()}


def mock_statuses(respx_mock):
    return respx_mock.get(f"{BASE}/api/v5/reference/statuses").mock(return_value=httpx.Response(200, json=STATUSES))


# ----------------------------------------------------------------------------- contract


def test_integration_contract():
    assert integration.id == "retailcrm" and integration.title == "RetailCRM"
    for s in (integration.prompt_scope, integration.prompt_actions, integration.prompt_hint, integration.prompt_approval):
        assert isinstance(s, str) and s.strip()
    assert integration.router.prefix == "/api/v1/connectors/retailcrm"
    assert integration.tools is TOOLS
    assert all(t.connector == "retailcrm" for t in TOOLS)
    assert all(t.name.startswith("retailcrm_") for t in TOOLS)


def test_registered_in_registry():
    from app.integrations import INTEGRATIONS  # noqa: F401 - the registry name may differ

    assert any(i.id == "retailcrm" for i in INTEGRATIONS)


async def test_status_connected_and_not(user):
    assert await integration.status(user.id) is False
    assert integration.account_summary(user.id) is None
    connect_row(user.id, sites=["main"])
    assert await integration.status(user.id) is True
    assert integration.account_summary(user.id) == {"host": "shop.retailcrm.ru", "sites": ["main"]}


def test_gating():
    assert GATED <= set(BY_NAME)
    for name, tool in BY_NAME.items():
        if name in GATED:
            assert tool.gated is True and tool.summarize is not None, name
        else:
            assert tool.gated is False, name


@pytest.mark.parametrize("name", sorted(GATED))
@pytest.mark.parametrize("args", [{}, {"items": "junk"}, {"items": [None, 5, {"x": object()}]},
                                  {"customer_id": None, "text": 123, "status": ["a"]}, {"price": float("nan")}])
def test_describe_never_raises(name, args):
    title, detail = BY_NAME[name].describe(args)
    assert isinstance(title, str) and title and isinstance(detail, str)


def test_order_summary_content():
    title, detail = BY_NAME["retailcrm_create_order"].describe({
        "first_name": "Ali", "phone": "+998901234567", "site": "main",
        "items": [{"product_name": "Shirt", "quantity": 2, "price": 50000}, {"offer_id": "33"}, "junk"],
        "customer_comment": "Call me", "manager_comment": ""})
    assert title == "Create a RetailCRM order"
    assert "first_name: Ali" in detail and "phone: +998901234567" in detail and "site: main" in detail
    assert "• Shirt: 2 × 50000" in detail and "• offer 33: 1" in detail
    assert "customer_comment: Call me" in detail and "manager_comment" not in detail


def test_simple_summaries():
    t, d = BY_NAME["retailcrm_change_order_status"].describe({"order_id": "101", "status": "complete", "comment": ""})
    assert t == "Change a RetailCRM order status" and d == "order_id: 101\nstatus: complete"
    t, d = BY_NAME["retailcrm_add_customer_note"].describe({"customer_id": "7", "text": "Hello"})
    assert t == "Add a note in RetailCRM" and "text: Hello" in d
    t, d = BY_NAME["retailcrm_create_customer"].describe({"first_name": "Ali", "email": "a@b.uz"})
    assert t == "Create a RetailCRM customer" and d == "first_name: Ali\nemail: a@b.uz"


# ----------------------------------------------------------------------------- not connected


@pytest.mark.parametrize("name,args", [
    ("retailcrm_list_orders", {}), ("retailcrm_get_order", {"order_id": "1"}), ("retailcrm_order_statuses", {}),
    ("retailcrm_search_customers", {}), ("retailcrm_get_customer", {"customer_id": "1"}),
    ("retailcrm_search_products", {}),
])
async def test_read_tools_not_connected_text(user, respx_mock, name, args):
    text = await ai_tools.execute(user.id, name, args)
    assert "RetailCRM is not connected" in text
    assert len(respx_mock.calls) == 0


# ----------------------------------------------------------------------------- read tools


async def test_list_orders_tool_filters(connected, respx_mock):
    route = respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=page("orders", [ORDER])))
    mock_statuses(respx_mock)
    text = await ai_tools.execute(connected.id, "retailcrm_list_orders", {
        "number": "77", "customer": "Ali", "status": "new", "created_from": "2024-03-01T00:00:00",
        "created_to": "2024-03-31", "page": "2"})
    data = json.loads(text)
    assert data["items"][0]["number"] == "1234A"
    p = route.calls.last.request.url.params
    assert p.get_list("filter[numbers][]") == ["77"]
    assert p["filter[customer]"] == "Ali"
    assert p.get_list("filter[extendedStatus][]") == ["new"]
    assert p["filter[createdAtFrom]"] == "2024-03-01" and p["filter[createdAtTo]"] == "2024-03-31"
    assert p["page"] == "2" and p["limit"] == "20"


async def test_list_orders_tool_status_list_and_bad_page(connected, respx_mock):
    route = respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=page("orders", [])))
    mock_statuses(respx_mock)
    text = await ai_tools.execute(connected.id, "retailcrm_list_orders",
                                  {"status": ["new", "complete-group"], "page": "abc", "query": "Ali"})
    assert text.startswith("Error: invalid arguments") and "page" in text
    assert not route.called  # a bad page is refused, not silently replaced
    text = await ai_tools.execute(connected.id, "retailcrm_list_orders",
                                  {"status": ["new", "complete-group"], "query": "Ali"})
    assert text == ai_tools.EMPTY_RESULT
    p = route.calls.last.request.url.params
    assert p.get_list("filter[extendedStatus][]") == ["new", "complete-group"]
    assert p["page"] == "1" and p["filter[customer]"] == "Ali"


async def test_get_order_tool_by_id_and_by_number(connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/orders/101").mock(return_value=httpx.Response(200, json={"success": True, "order": ORDER}))
    lst = respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=page("orders", [ORDER])))
    mock_statuses(respx_mock)
    by_id = json.loads(await ai_tools.execute(connected.id, "retailcrm_get_order", {"order_id": 101}))
    assert by_id["id"] == "101" and by_id["items"]
    by_num = json.loads(await ai_tools.execute(connected.id, "retailcrm_get_order", {"number": "1234A"}))
    assert by_num["id"] == "101"
    assert lst.calls.last.request.url.params.get_list("filter[numbers][]") == ["1234A"]


async def test_get_order_tool_number_not_found_and_no_args(connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=page("orders", [])))
    mock_statuses(respx_mock)
    text = await ai_tools.execute(connected.id, "retailcrm_get_order", {"number": "999"})
    assert text.startswith("Error:") and "999" in text
    text = await ai_tools.execute(connected.id, "retailcrm_get_order", {})
    assert text.startswith("Error: pass order_id")


async def test_statuses_tool(connected, respx_mock):
    mock_statuses(respx_mock)
    data = json.loads(await ai_tools.execute(connected.id, "retailcrm_order_statuses", {}))
    assert [s["code"] for s in data] == ["new", "assembling", "complete"]


async def test_customer_tools(connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/customers").mock(return_value=httpx.Response(200, json=page("customers", [])))
    assert await ai_tools.execute(connected.id, "retailcrm_search_customers", {"query": "x"}) == ai_tools.EMPTY_RESULT
    respx_mock.get(f"{BASE}/api/v5/customers/7").mock(
        return_value=httpx.Response(200, json={"success": True, "customer": CUSTOMER}))
    respx_mock.get(f"{BASE}/api/v5/customers/notes").mock(return_value=httpx.Response(200, json={"success": True, "notes": []}))
    respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=page("orders", [])))
    mock_statuses(respx_mock)
    data = json.loads(await ai_tools.execute(connected.id, "retailcrm_get_customer", {"customer_id": 7}))
    assert data["name"] == "Ali Valiyev" and data["notes"] == [] and data["orders"] == []
    text = await ai_tools.execute(connected.id, "retailcrm_get_customer", {})
    assert text.startswith("Error: missing required argument")


async def test_search_products_tool(connected, respx_mock):
    route = respx_mock.get(f"{BASE}/api/v5/store/products").mock(return_value=httpx.Response(200, json=page("products", [
        {"id": 1, "name": "Shirt", "article": "SH", "active": True, "quantity": 5, "offers": [
            {"id": 11, "name": "Shirt L", "article": "SH-L", "prices": [{"price": 50000, "currency": "UZS"}], "quantity": 3},
            {"id": 12, "name": "Shirt M", "price": "45000", "quantity": None},
            "junk"]},
        "junk",
    ])))
    data = json.loads(await ai_tools.execute(connected.id, "retailcrm_search_products", {"query": " shirt ", "page": 1}))
    item = data["items"][0]
    assert item["id"] == "1" and item["quantity"] == 5.0
    assert item["offers"][0] == {"offer_id": "11", "name": "Shirt L", "article": "SH-L", "price": 50000.0,
                                 "currency": "UZS", "quantity": 3.0}
    assert item["offers"][1]["price"] == 45000.0 and item["offers"][1]["currency"] is None
    p = route.calls.last.request.url.params
    assert p["filter[name]"] == "shirt" and p["page"] == "1"
    route.mock(return_value=httpx.Response(200, json=page("products", [])))
    assert await ai_tools.execute(connected.id, "retailcrm_search_products", {}) == ai_tools.EMPTY_RESULT


# ----------------------------------------------------------------------------- write tools (impl = after approval)


async def test_create_order_payload_with_single_site(connected, respx_mock):
    mock_statuses(respx_mock)  # the initial status is checked against the reference
    route = respx_mock.post(f"{BASE}/api/v5/orders/create").mock(
        return_value=httpx.Response(201, json={"success": True, "id": 202, "order": {"id": 202, "number": "202A"}}))
    res = await BY_NAME["retailcrm_create_order"].impl(connected.id, {
        "first_name": "Ali", "phone": "+998901234567", "email": "", "customer_id": "7", "status": "new",
        "customer_comment": "Позвонить", "items": [
            {"offer_id": "11", "quantity": 2, "price": "50000"},
            {"product_name": "Wrap"}]})
    assert res == {"id": "202", "number": "202A", "url": f"{BASE}/orders/202/edit"}
    req = route.calls.last.request
    assert req.headers["content-type"].startswith("application/x-www-form-urlencoded")
    form = form_of(route)
    assert form["site"] == "main"  # the only store of the key
    order = json.loads(form["order"])
    assert order == {"firstName": "Ali", "phone": "+998901234567", "status": "new", "customerComment": "Позвонить",
                     "customer": {"id": 7},
                     "items": [{"quantity": 2.0, "offer": {"id": 11}, "initialPrice": 50000.0},
                               {"quantity": 1, "productName": "Wrap"}]}


async def test_create_order_site_rules(user, respx_mock):
    route = respx_mock.post(f"{BASE}/api/v5/orders/create").mock(
        return_value=httpx.Response(200, json={"success": True, "id": 1}))
    connect_row(user.id, sites=["a", "b"])
    with pytest.raises(IntegrationError) as ei:
        await crm.create_order(user.id, first_name="Ali")
    assert ei.value.code == "retailcrm_invalid_request" and "a, b" in str(ei.value)
    assert route.call_count == 0
    await crm.create_order(user.id, first_name="Ali", site="b")
    assert form_of(route)["site"] == "b"


async def test_create_order_no_sites_lets_crm_pick(user, respx_mock):
    route = respx_mock.post(f"{BASE}/api/v5/orders/create").mock(
        return_value=httpx.Response(200, json={"success": True, "id": 1}))
    connect_row(user.id, sites=[])
    res = await crm.create_order(user.id, first_name="Ali")
    assert "site" not in form_of(route)
    assert res["id"] == "1" and res["number"] is None


async def test_create_order_nothing_to_create(connected, respx_mock):
    with pytest.raises(IntegrationError) as ei:
        await crm.create_order(connected.id, items=[{"quantity": 2}])
    assert ei.value.code == "retailcrm_invalid_request"
    assert len(respx_mock.calls) == 0


async def test_create_order_bad_ids(connected, respx_mock):
    for kwargs in ({"customer_id": "abc"}, {"items": [{"offer_id": "x1"}]}):
        with pytest.raises(IntegrationError) as ei:
            await crm.create_order(connected.id, **kwargs)
        assert ei.value.code == "retailcrm_invalid_request"
    assert len(respx_mock.calls) == 0


async def test_create_order_provider_error_text_for_model(connected, respx_mock):
    respx_mock.post(f"{BASE}/api/v5/orders/create").mock(return_value=httpx.Response(400, json={
        "success": False, "errorMsg": "Order is not loaded", "errors": {"items[0].offer": "Offer not found"}}))
    # run the impl the way the runner does after approval
    tool = BY_NAME["retailcrm_create_order"]
    try:
        await tool.impl(connected.id, {"first_name": "A"})
    except IntegrationError as e:
        assert "Offer not found" in str(e)
    else:  # pragma: no cover
        pytest.fail("expected an error")


async def test_change_status_payload(connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/orders/101").mock(return_value=httpx.Response(200, json={"success": True, "order": ORDER}))
    mock_statuses(respx_mock)
    edit = respx_mock.post(f"{BASE}/api/v5/orders/101/edit").mock(
        return_value=httpx.Response(200, json={"success": True, "id": 101}))
    res = await BY_NAME["retailcrm_change_order_status"].impl(
        connected.id, {"order_id": "101", "status": " complete ", "comment": "Delivered"})
    assert res == {"id": "101", "number": "1234A", "status": "complete", "status_name": "Completed",
                   "previous_status": "new"}
    form = form_of(edit)
    assert form["by"] == "id" and form["site"] == "main"
    assert json.loads(form["order"]) == {"status": "complete", "statusComment": "Delivered"}


async def test_change_status_unknown_status_refused(connected, respx_mock):
    mock_statuses(respx_mock)
    edit = respx_mock.post(f"{BASE}/api/v5/orders/101/edit").mock(return_value=httpx.Response(200, json={"success": True}))
    with pytest.raises(IntegrationError) as ei:
        await crm.change_order_status(connected.id, "101", "nonexistent")
    assert ei.value.code == "retailcrm_invalid_request"
    with pytest.raises(IntegrationError):
        await crm.change_order_status(connected.id, "101", "  ")
    assert not edit.called


async def test_change_status_without_reference_access_and_no_site(connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/reference/statuses").mock(
        return_value=httpx.Response(403, json={"success": False, "errorMsg": "Access denied"}))
    respx_mock.get(f"{BASE}/api/v5/orders/5").mock(
        return_value=httpx.Response(200, json={"success": True, "order": {"id": 5, "status": "new"}}))
    edit = respx_mock.post(f"{BASE}/api/v5/orders/5/edit").mock(return_value=httpx.Response(200, json={"success": True}))
    res = await crm.change_order_status(connected.id, "5", "whatever")
    assert res["status_name"] == "whatever" and res["number"] is None
    form = form_of(edit)
    assert "site" not in form and json.loads(form["order"]) == {"status": "whatever"}


async def test_add_note_tool_impl(connected, respx_mock):
    route = respx_mock.post(f"{BASE}/api/v5/customers/notes/create").mock(
        return_value=httpx.Response(200, json={"success": True, "id": 9}))
    res = await BY_NAME["retailcrm_add_customer_note"].impl(connected.id, {"customer_id": 7, "text": "Hi"})
    assert res == {"id": "9", "customer_id": "7"}
    assert json.loads(form_of(route)["note"]) == {"text": "Hi", "customer": {"id": 7}}


async def test_create_customer_tool_impl(connected, respx_mock):
    route = respx_mock.post(f"{BASE}/api/v5/customers/create").mock(
        return_value=httpx.Response(201, json={"success": True, "id": 77}))
    res = await BY_NAME["retailcrm_create_customer"].impl(connected.id, {
        "first_name": " Ali ", "last_name": "Valiyev", "phone": "+998901234567", "email": "a@b.uz"})
    assert res == {"id": "77", "url": f"{BASE}/customers/77"}
    form = form_of(route)
    assert form["site"] == "main"
    assert json.loads(form["customer"]) == {"firstName": "Ali", "lastName": "Valiyev",
                                            "phones": [{"number": "+998901234567"}], "email": "a@b.uz"}


async def test_create_customer_requires_name(connected, respx_mock):
    with pytest.raises(IntegrationError):
        await crm.create_customer(connected.id, first_name="  ")
    text = await ai_tools.execute(connected.id, "retailcrm_create_customer", {})
    assert text.startswith("Error: missing required argument")
    assert len(respx_mock.calls) == 0


async def test_write_tools_not_connected(user, respx_mock):
    for name, args in [("retailcrm_create_order", {"first_name": "A"}),
                       ("retailcrm_change_order_status", {"order_id": "1", "status": "new"}),
                       ("retailcrm_add_customer_note", {"customer_id": "1", "text": "x"}),
                       ("retailcrm_create_customer", {"first_name": "A"})]:
        text = await ai_tools.execute(user.id, name, args)
        assert "RetailCRM is not connected" in text, name
    assert len(respx_mock.calls) == 0
