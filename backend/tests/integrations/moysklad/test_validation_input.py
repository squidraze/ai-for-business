"""Input validation at the boundary: HTTP body/query/path and AI tool arguments. Bad input → 422 `fields`
(HTTP) or an "Invalid arguments" text (tools), and never a provider call."""

import json

import pytest

from app.ai import tools as ai_tools
from app.integrations.moysklad import client as ms
from app.integrations.moysklad import schemas
from tests.integrations.moysklad.conftest import AGENT_ID, ORDER_ID, PRODUCT_ID, ok
from tests.integrations.moysklad.test_router import mock_connect

BASE = "/api/v1/connectors/moysklad"
HEX40 = "0cbfc512618efa7d5fa306250bca064c1169b37c"  # the docs' example token (POST /security/token)


def fields_of(r) -> dict:
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "validation_error"
    return detail["fields"]


async def run(user_id: int, name: str, args) -> str:
    return await ai_tools.execute(user_id, name, args)


# ----------------------------------------------------------------------------- connect token


@pytest.mark.parametrize("token,stored", [
    (HEX40, HEX40),
    (f"  Bearer {HEX40}  ", HEX40),
    ("a" * schemas.TOKEN_MIN, "a" * schemas.TOKEN_MIN),
    ("A-b_c.d" + "9" * (schemas.TOKEN_MAX - 7), "A-b_c.d" + "9" * (schemas.TOKEN_MAX - 7)),
])
async def test_connect_token_edges_pass(authed, user, ms_route, token, stored):
    emp, _, _ = mock_connect(ms_route)
    r = await authed.post(f"{BASE}/connect", json={"token": token})
    assert r.status_code == 200, r.text
    assert emp.calls.last.request.headers["Authorization"] == f"Bearer {stored}"


@pytest.mark.parametrize("body,code", [
    ({}, "required"),
    ({"token": None}, "required"),
    ({"token": "   "}, "required"),
    ({"token": 12345678901234567890123}, "invalid"),
    ({"token": "a" * (schemas.TOKEN_MIN - 1)}, "moysklad_invalid_token"),
    ({"token": "a" * (schemas.TOKEN_MAX + 1)}, "moysklad_invalid_token"),
    ({"token": "a" * 2000}, "too_long"),
    ({"token": HEX40[:20] + " " + HEX40[20:]}, "moysklad_invalid_token"),
    ({"token": HEX40 + "\x00"}, "control_chars"),
    ({"token": HEX40[:20] + "\n" + HEX40[20:]}, "control_chars"),
    ({"token": HEX40 + "/../x"}, "moysklad_invalid_token"),
    ({"token": "токен" * 8}, "moysklad_invalid_token"),
    ({"token": "Bearer "}, "moysklad_invalid_token"),
])
async def test_connect_bad_token_is_422_without_calls(authed, user, respx_mock, body, code):
    r = await authed.post(f"{BASE}/connect", json=body)
    assert fields_of(r) == {"token": code}
    assert not respx_mock.calls


async def test_connect_rejects_extra_fields(authed, user, respx_mock):
    r = await authed.post(f"{BASE}/connect", json={"token": HEX40, "base_url": "http://169.254.169.254"})
    assert fields_of(r) == {"base_url": "invalid"}
    assert not respx_mock.calls


async def test_connect_error_never_echoes_the_token(authed, user, respx_mock):
    secret = "s3cr3t" * 3 + " leaked"
    r = await authed.post(f"{BASE}/connect", json={"token": secret})
    assert r.status_code == 422
    assert "s3cr3t" not in r.text


# ----------------------------------------------------------------------------- query / path params


@pytest.mark.parametrize("path", ["stock", "orders", "counterparties"])
@pytest.mark.parametrize("params,field,code", [
    ({"q": "x" * (schemas.SEARCH_MAX + 1)}, "q", "too_long"),
    ({"q": "cola\x00"}, "q", "control_chars"),
    ({"q": "co\nla"}, "q", "control_chars"),
    ({"offset": -1}, "offset", "out_of_range"),
    ({"offset": schemas.OFFSET_MAX + 1}, "offset", "out_of_range"),
    ({"offset": "abc"}, "offset", "invalid"),
    ({"offset": "1.5"}, "offset", "invalid"),
])
async def test_list_params_are_validated(authed, connected, respx_mock, path, params, field, code):
    assert fields_of(await authed.get(f"{BASE}/{path}", params=params)) == {field: code}
    assert not respx_mock.calls


async def test_search_edges_pass(authed, connected, ms_route):
    route = ms_route("GET", "entity/counterparty").mock(return_value=ok({"rows": [], "meta": {"size": 0}}))
    q = "Ä" * schemas.SEARCH_MAX
    r = await authed.get(f"{BASE}/counterparties", params={"q": f"  {q}  ", "offset": schemas.OFFSET_MAX})
    assert r.status_code == 200, r.text
    params = route.calls.last.request.url.params
    assert params["search"] == q and params["offset"] == str(schemas.OFFSET_MAX)


async def test_blank_search_is_no_search(authed, connected, ms_route):
    route = ms_route("GET", "entity/counterparty").mock(return_value=ok({"rows": []}))
    assert (await authed.get(f"{BASE}/counterparties", params={"q": "   "})).status_code == 200
    assert "search" not in route.calls.last.request.url.params


@pytest.mark.parametrize("order_id", ["..%2F..%2Fentity%2Fcounterparty", "123",
                                      ORDER_ID + "x", ORDER_ID.replace("4", "g"), "%3Fx%3D1"])
async def test_order_id_must_be_uuid(authed, connected, respx_mock, order_id):
    r = await authed.get(f"{BASE}/orders/{order_id}")
    if r.status_code == 404:  # an encoded slash may not even match the route; either way nothing is called
        assert not respx_mock.calls
        return
    assert fields_of(r) == {"order_id": "moysklad_invalid_id"}
    assert not respx_mock.calls


async def test_order_id_uppercase_is_normalised(authed, connected, ms_route):
    upper = "ABCDEF01-2345-6789-ABCD-EF0123456789"
    route = ms_route("GET", f"entity/customerorder/{upper.lower()}").mock(return_value=ok({"id": upper.lower()}))
    assert (await authed.get(f"{BASE}/orders/{upper}")).status_code == 200
    assert route.called


@pytest.mark.parametrize("period", ["year", "DAY", "", "day;x"])
async def test_dashboard_period_enum(authed, connected, respx_mock, period):
    assert fields_of(await authed.get(f"{BASE}/dashboard", params={"period": period})) == {"period": "invalid"}
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- tools: garbage never reaches the API


GARBAGE = [
    ("moysklad_stock", {"query": "x" * 1000}, "query"),
    ("moysklad_stock", {"query": ["a"]}, "query"),
    ("moysklad_stock", {"offset": -5}, "offset"),
    ("moysklad_stock", {"offset": True}, "offset"),
    ("moysklad_stock", {"offset": 10 ** 9}, "offset"),
    ("moysklad_search_counterparties", {"query": "a\x00b"}, "query"),
    ("moysklad_search_counterparties", {"offset": "ten"}, "offset"),
    ("moysklad_list_orders", {"date_from": "2026-02-30"}, "date_from"),
    ("moysklad_list_orders", {"date_from": "1900-01-01"}, "date_from"),
    ("moysklad_list_orders", {"date_from": "2026-11-30", "date_to": "2026-11-01"}, "date_from"),
    ("moysklad_list_orders", {"date_to": 20261101}, "date_to"),
    ("moysklad_get_order", {"order_id": "../../entity/employee"}, "order_id"),
    ("moysklad_get_order", {"order_id": 42}, "order_id"),
    ("moysklad_get_order", {}, "order_id"),
    ("moysklad_sales_report", {"date_from": "2025-01-01", "date_to": "2026-11-30"}, "date_from"),
    ("moysklad_sales_report", {"date_from": "2026-11-30", "date_to": "2026-11-01"}, "date_from"),
    ("moysklad_sales_report", {"date_from": "yesterday"}, "date_from"),
    ("moysklad_dashboard", {"period": "year"}, "period"),
    ("moysklad_dashboard", {"period": ["day"]}, "period"),
    ("moysklad_create_counterparty", {}, "name"),
    ("moysklad_create_counterparty", {"name": "   "}, "name"),
    ("moysklad_create_counterparty", {"name": "n" * 256}, "name"),
    ("moysklad_create_counterparty", {"name": "Ali\x07"}, "name"),
    ("moysklad_create_counterparty", {"name": "Ali", "phone": "call me"}, "phone"),
    ("moysklad_create_counterparty", {"name": "Ali", "phone": "+1 2"}, "phone"),
    ("moysklad_create_counterparty", {"name": "Ali", "phone": "+" + "1" * 16}, "phone"),
    ("moysklad_create_counterparty", {"name": "Ali", "email": "not-an-email"}, "email"),
    ("moysklad_create_counterparty", {"name": "Ali", "email": "a@b.c" + "x" * 300}, "email"),
    ("moysklad_create_counterparty", {"name": "Ali", "inn": "12345"}, "inn"),
    ("moysklad_create_counterparty", {"name": "Ali", "inn": "12345678A"}, "inn"),
    ("moysklad_create_counterparty", {"name": "Ali", "inn": "1234567890", "company_type": "legalUZ"}, "inn"),
    ("moysklad_create_counterparty", {"name": "Ali", "inn": "123456789", "company_type": "individualUZ"}, "inn"),
    ("moysklad_create_counterparty", {"name": "Ali", "inn": "12345678901234", "company_type": "legal"}, "inn"),
    ("moysklad_create_counterparty", {"name": "Ali", "company_type": "alien"}, "company_type"),
    ("moysklad_create_counterparty", {"name": "Ali", "address": "a" * 256}, "address"),
    ("moysklad_create_counterparty", {"name": "Ali", "description": "d" * 4097}, "description"),
    ("moysklad_create_order", {"positions": [{"id": PRODUCT_ID, "quantity": 1}]}, "agent_id"),
    ("moysklad_create_order", {"agent_id": "nope", "positions": [{"id": PRODUCT_ID, "quantity": 1}]}, "agent_id"),
    ("moysklad_create_order", {"agent_id": AGENT_ID}, "positions"),
    ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": "cola x2"}, "positions"),
    ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": []}, "positions"),
    ("moysklad_create_order", {"agent_id": AGENT_ID,
                               "positions": [{"id": PRODUCT_ID, "quantity": 1}] * 101}, "positions"),
    ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": ["cola"]}, "positions[0]"),
    ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": [{"quantity": 1}]}, "positions[0].id"),
    ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": [{"id": "x/../y", "quantity": 1}]}, "positions[0].id"),
    ("moysklad_create_order", {"agent_id": AGENT_ID,
                               "positions": [{"id": PRODUCT_ID, "quantity": 1, "type": "employee"}]}, "positions[0].type"),
    ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": [{"id": PRODUCT_ID, "quantity": 0}]}, "positions[0].quantity"),
    ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": [{"id": PRODUCT_ID, "quantity": -3}]}, "positions[0].quantity"),
    ("moysklad_create_order", {"agent_id": AGENT_ID,
                               "positions": [{"id": PRODUCT_ID, "quantity": 10 ** 7}]}, "positions[0].quantity"),
    ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": [{"id": PRODUCT_ID, "quantity": True}]}, "positions[0].quantity"),
    ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": [{"id": PRODUCT_ID, "quantity": "NaN"}]}, "positions[0].quantity"),
    ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": [{"id": PRODUCT_ID, "quantity": "two"}]}, "positions[0].quantity"),
    ("moysklad_create_order", {"agent_id": AGENT_ID,
                               "positions": [{"id": PRODUCT_ID, "quantity": 1, "price": -1}]}, "positions[0].price"),
    ("moysklad_create_order", {"agent_id": AGENT_ID,
                               "positions": [{"id": PRODUCT_ID, "quantity": 1, "price": 1e13}]}, "positions[0].price"),
    ("moysklad_create_order", {"agent_id": AGENT_ID,
                               "positions": [{"id": PRODUCT_ID, "quantity": 1, "price": "inf"}]}, "positions[0].price"),
    ("moysklad_create_order", {"agent_id": AGENT_ID, "positions": [{"id": PRODUCT_ID, "quantity": 1}],
                               "description": "d" * 4097}, "description"),
]


@pytest.mark.parametrize("name,args,field", GARBAGE)
async def test_tool_garbage_args_are_text_without_calls(connected, respx_mock, name, args, field):
    text = await run(connected.id, name, args)
    assert text.startswith(f"Error: invalid arguments for {name}: {field}:"), text
    assert not respx_mock.calls


async def test_tool_args_not_an_object(connected, respx_mock):
    text = await run(connected.id, "moysklad_stock", ["cola"])
    assert text.startswith("Error: invalid arguments for moysklad_stock:")
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- tools: valid edges pass, normalised


async def test_stock_tool_strips_and_ignores_unknown_args(connected, ms_route):
    route = ms_route("GET", "report/stock/all").mock(return_value=ok({"rows": [{"name": "Cola"}], "meta": {"size": 1}}))
    await run(connected.id, "moysklad_stock", {"query": "  co;la  ", "offset": "25", "only_in_stock": "yes",
                                               "hack": "x"})
    params = route.calls.last.request.url.params
    assert params["offset"] == "25"
    assert params["filter"] == "stockMode=all;quantityMode=all;search=co\\;la"  # `;` still escaped


async def test_sales_report_max_span_passes(connected, ms_route):
    ms_route("GET", "report/profit/byproduct").mock(return_value=ok({"rows": [], "meta": {"size": 0}}))
    text = await run(connected.id, "moysklad_sales_report", {"date_from": "2025-11-30", "date_to": "2026-11-30"})
    assert text.startswith("No sales in МойСклад")


async def test_list_orders_same_day_range_passes(connected, ms_route):
    route = ms_route("GET", "entity/customerorder").mock(return_value=ok({"rows": []}))
    await run(connected.id, "moysklad_list_orders", {"date_from": "2026-11-01", "date_to": "2026-11-01"})
    assert route.calls.last.request.url.params["filter"] == "moment>=2026-11-01 00:00:00;moment<=2026-11-01 23:59:59"


@pytest.mark.parametrize("args,expected", [
    ({"name": "  Ali  ", "inn": "123456789", "company_type": "legalUZ"},
     {"name": "Ali", "companyType": "legalUZ", "mod__requisites__uz": {"inn": "123456789"}}),
    ({"name": "Ali", "inn": "201 357 365 123 89", "company_type": "individualUZ"},
     {"name": "Ali", "companyType": "individualUZ", "mod__requisites__uz": {"pinfl": "20135736512389"}}),
    ({"name": "Ali", "inn": 123456789, "company_type": "entrepreneurUZ"},
     {"name": "Ali", "companyType": "entrepreneurUZ", "mod__requisites__uz": {"inn": "123456789"}}),
    ({"name": "Ali", "inn": "7707083893", "company_type": "legal"},
     {"name": "Ali", "companyType": "legal", "inn": "7707083893"}),
    ({"name": "Ali", "inn": "123456789012"}, {"name": "Ali", "inn": "123456789012"}),
    ({"name": "Ali", "phone": "+998 (90) 123-45-67", "email": "  Ali@Example.COM ", "company_type": ""},
     {"name": "Ali", "phone": "+998 (90) 123-45-67", "email": "Ali@example.com"}),
    ({"name": "n" * 255, "address": "a" * 255, "description": "line 1\nline 2"},
     {"name": "n" * 255, "actualAddress": "a" * 255, "description": "line 1\nline 2"}),
])
async def test_create_counterparty_valid_edges(connected, ms_route, args, expected):
    route = ms_route("POST", "entity/counterparty").mock(return_value=ok({"id": AGENT_ID}))
    text = await run(connected.id, "moysklad_create_counterparty", args)
    assert json.loads(text)["id"] == AGENT_ID
    assert json.loads(route.calls.last.request.read()) == expected


async def test_create_order_valid_edges(connected, ms_route):
    route = ms_route("POST", "entity/customerorder").mock(return_value=ok({"id": ORDER_ID}))
    positions = [{"id": PRODUCT_ID.upper(), "quantity": "0.5", "price": "0", "name": "Cola"}] + \
        [{"id": PRODUCT_ID, "quantity": schemas.QUANTITY_MAX, "price": schemas.PRICE_MAX, "type": "service"}] * 99
    text = await run(connected.id, "moysklad_create_order",
                     {"agent_id": AGENT_ID, "positions": positions, "description": "d" * 4096})
    assert json.loads(text)["id"] == ORDER_ID
    body = json.loads(route.calls.last.request.read())
    assert len(body["positions"]) == 100
    first = body["positions"][0]
    assert first["quantity"] == 0.5 and first["price"] == 0
    assert first["assortment"]["meta"]["href"] == f"{ms.BASE_URL}/entity/product/{PRODUCT_ID}"
    assert body["positions"][1]["price"] == schemas.PRICE_MAX * 100
    assert len(body["description"]) == 4096


async def test_gated_summaries_survive_garbage():
    from app.integrations.moysklad.tools import TOOLS
    by_name = {t.name: t for t in TOOLS}
    for name in ("moysklad_create_order", "moysklad_create_counterparty"):
        title, detail = by_name[name].describe({"positions": "junk", "agent_id": None})
        assert isinstance(title, str) and isinstance(detail, str)


# ----------------------------------------------------------------------------- Tool.check (before the approval card)


def _tool(name: str):
    from app.integrations.moysklad.tools import TOOLS
    return {t.name: t for t in TOOLS}[name]


def test_every_tool_has_a_validator():
    from app.integrations.moysklad.tools import TOOLS
    assert all(t.validate is not None for t in TOOLS)


def test_gated_create_order_check_rejects_before_the_card():
    args, error = _tool("moysklad_create_order").check(
        {"agent_id": AGENT_ID, "positions": [{"id": PRODUCT_ID, "quantity": -1}]})
    assert error.startswith("Error: invalid arguments for moysklad_create_order: positions[0].quantity:")


def test_gated_create_order_check_normalises_for_the_card():
    tool = _tool("moysklad_create_order")
    args, error = tool.check({"agent_id": f" {AGENT_ID.upper()} ", "agent_name": "  Ali ", "extra": 1,
                              "positions": [{"id": PRODUCT_ID, "quantity": "2", "price": "12000.004", "name": " Cola "}],
                              "description": "  "})
    assert error is None
    assert args == {"agent_id": AGENT_ID, "agent_name": "Ali",
                    "positions": [{"id": PRODUCT_ID, "type": "product", "name": "Cola", "quantity": 2.0,
                                   "price": 12000.0}]}
    title, detail = tool.describe(args)
    assert "Cola: 2.0 × 12000.0" in detail and "Customer: Ali" in detail


def test_gated_create_counterparty_check_normalises_for_the_card():
    tool = _tool("moysklad_create_counterparty")
    args, error = tool.check({"name": " Ali ", "email": " Ali@Example.COM ", "inn": "201 357 365 123 89",
                              "company_type": "individualUZ", "phone": ""})
    assert error is None
    assert args == {"name": "Ali", "email": "Ali@example.com", "inn": "20135736512389", "company_type": "individualUZ"}
    _, error = tool.check({"name": "Ali", "inn": "123456789", "company_type": "individualUZ"})
    assert error.startswith("Error: invalid arguments for moysklad_create_counterparty: inn:")
