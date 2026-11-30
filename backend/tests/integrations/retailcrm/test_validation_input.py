"""Input validation at the boundary: request bodies, query/path params and AI tool arguments.

Every invalid value is refused before RetailCRM is called (respx records no calls): the HTTP API answers
422 with `fields[<name>] = <code>`, the AI tools answer the model with text.
"""

import json
from urllib.parse import parse_qs

import httpx
import pytest

from app.ai import tools as ai_tools
from app.integrations.retailcrm import schemas
from app.integrations.retailcrm.tools import TOOLS

from .conftest import BASE, KEY, connect_row
from .test_endpoints import ORDER, STATUSES, page

P = "/api/v1/connectors/retailcrm"
CONNECT = f"{P}/connect"
CRED_OK = {"success": True, "scopes": ["order_read", "customer_read"], "sitesAvailable": ["main"]}
ORDERS_EMPTY = {"success": True, "orders": [], "pagination": {"totalPageCount": 0, "currentPage": 1}}
BY_NAME = {t.name: t for t in TOOLS}


def fields(r):
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "validation_error"
    return detail["fields"]


def form_of(route):
    return {k: v[0] for k, v in parse_qs(route.calls.last.request.content.decode()).items()}


def mock_connect_ok(respx_mock, base=BASE):
    respx_mock.get(f"{base}/api/credentials").mock(return_value=httpx.Response(200, json=CRED_OK))
    respx_mock.get(f"{base}/api/v5/orders").mock(return_value=httpx.Response(200, json=ORDERS_EMPTY))


# ----------------------------------------------------------------------------- connect: valid edges


@pytest.mark.parametrize("key", ["a" * schemas.KEY_MIN, "Z9" * (schemas.KEY_MAX // 2), "abc_DEF-123456789", f"  {KEY}\n"])
async def test_connect_accepts_key_edges(authed, respx_mock, key):
    mock_connect_ok(respx_mock)
    r = await authed.post(CONNECT, json={"url": "shop.retailcrm.ru", "api_key": key})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("url", ["shop.retailcrm.ru", "https://shop.retailcrm.ru/orders/1/edit?x=1", "HTTPS://Shop.RetailCRM.ru.",
                                 "https://shop.retailcrm.ru:443", "  https://shop.retailcrm.ru/  "])
async def test_connect_accepts_url_forms(authed, respx_mock, url):
    mock_connect_ok(respx_mock)
    r = await authed.post(CONNECT, json={"url": url, "api_key": KEY})
    assert r.status_code == 200, r.text


# ----------------------------------------------------------------------------- connect: invalid


@pytest.mark.parametrize("body,expected", [
    ({"url": "", "api_key": KEY}, {"url": "required"}),
    ({"url": "   ", "api_key": KEY}, {"url": "required"}),
    ({"api_key": KEY}, {"url": "required"}),
    ({"url": None, "api_key": KEY}, {"url": "required"}),
    ({"url": 123, "api_key": KEY}, {"url": "invalid"}),
    ({"url": "https://" + "a" * 300 + ".ru", "api_key": KEY}, {"url": "too_long"}),
    ({"url": "http://shop.retailcrm.ru", "api_key": KEY}, {"url": "retailcrm_invalid_url"}),
    ({"url": "https://shop retailcrm.ru", "api_key": KEY}, {"url": "retailcrm_invalid_url"}),
    ({"url": "https://shop.retailcrm.ru\x00.evil.com", "api_key": KEY}, {"url": "retailcrm_invalid_url"}),
    ({"url": "https://169.254.169.254", "api_key": KEY}, {"url": "retailcrm_invalid_url"}),
    ({"url": "https://[::1]", "api_key": KEY}, {"url": "retailcrm_invalid_url"}),
    ({"url": "https://shop.retailcrm.ru\\@evil.com", "api_key": KEY}, {"url": "retailcrm_invalid_url"}),
    ({"url": "javascript:alert(1)", "api_key": KEY}, {"url": "retailcrm_invalid_url"}),
    ({"url": "https://xn--.example.com", "api_key": KEY}, {"url": "retailcrm_invalid_url"}),
    ({"url": "https://kubernetes.default.svc.cluster.local", "api_key": KEY}, {"url": "retailcrm_invalid_url"}),
    ({"url": "shop.retailcrm.ru"}, {"api_key": "required"}),
    ({"url": "shop.retailcrm.ru", "api_key": None}, {"api_key": "required"}),
    ({"url": "shop.retailcrm.ru", "api_key": 12345678901234567890}, {"api_key": "invalid"}),
    ({"url": "shop.retailcrm.ru", "api_key": "short1"}, {"api_key": "retailcrm_invalid_key"}),
    ({"url": "shop.retailcrm.ru", "api_key": "a" * 15}, {"api_key": "retailcrm_invalid_key"}),
    ({"url": "shop.retailcrm.ru", "api_key": "a" * 129}, {"api_key": "too_long"}),
    ({"url": "shop.retailcrm.ru", "api_key": "key;DROP TABLE users--x"}, {"api_key": "retailcrm_invalid_key"}),
    ({"url": "shop.retailcrm.ru", "api_key": "ключ1234567890abcdef"}, {"api_key": "retailcrm_invalid_key"}),
    ({"url": "shop.retailcrm.ru", "api_key": "abc\r\nX-Evil: 1abcdef"}, {"api_key": "retailcrm_invalid_key"}),
    ({"url": "shop.retailcrm.ru", "api_key": KEY, "extra": 1}, {"extra": "invalid"}),
])
async def test_connect_invalid_body(authed, user, respx_mock, dns, body, expected):
    r = await authed.post(CONNECT, json=body)
    got = fields(r)
    assert got == expected
    assert len(respx_mock.calls) == 0 and dns.calls == []
    key = body.get("api_key")
    if isinstance(key, str) and key.strip():
        assert key not in r.text  # a secret is never echoed back


async def test_connect_body_not_an_object(authed, respx_mock):
    r = await authed.post(CONNECT, json=["x"])
    assert r.status_code == 422
    assert len(respx_mock.calls) == 0


# ----------------------------------------------------------------------------- connect: scopes


@pytest.mark.parametrize("scopes", [[], ["customer_read"], ["order_write", "customer_read", "reference_read"]])
async def test_connect_without_order_read_scope_stops_before_probe(authed, user, respx_mock, scopes):
    respx_mock.get(f"{BASE}/api/credentials").mock(
        return_value=httpx.Response(200, json={"success": True, "scopes": scopes, "sitesAvailable": []}))
    probe = respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=ORDERS_EMPTY))
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "retailcrm_missing_scopes"
    assert not probe.called
    assert KEY not in r.text


async def test_connect_with_order_read_scope_probes_orders(authed, respx_mock):
    respx_mock.get(f"{BASE}/api/credentials").mock(
        return_value=httpx.Response(200, json={"success": True, "scopes": ["order_read"], "sitesAvailable": ["main"]}))
    probe = respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=ORDERS_EMPTY))
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.status_code == 200 and probe.called


async def test_connect_ignores_junk_in_sites_available(authed, respx_mock):
    respx_mock.get(f"{BASE}/api/credentials").mock(return_value=httpx.Response(200, json={
        "success": True, "scopes": ["order_read"], "sitesAvailable": ["main", {"x": 1}, None]}))
    respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=ORDERS_EMPTY))
    r = await authed.post(CONNECT, json={"url": BASE, "api_key": KEY})
    assert r.json()["account"]["sites"] == ["main"]


# ----------------------------------------------------------------------------- query params


@pytest.mark.parametrize("path", ["/orders", "/customers"])
@pytest.mark.parametrize("params,expected", [
    ({"page": 0}, {"page": "out_of_range"}),
    ({"page": -1}, {"page": "out_of_range"}),
    ({"page": schemas.PAGE_MAX + 1}, {"page": "out_of_range"}),
    ({"page": "abc"}, {"page": "invalid"}),
    ({"page": "1.5"}, {"page": "invalid"}),
    ({"page": "99999999999999999999"}, {"page": "invalid"}),
    ({"q": "x" * 256}, {"q": "too_long"}),
    ({"q": "Ali\x00"}, {"q": "control_chars"}),
    ({"q": "Ali\nVali"}, {"q": "control_chars"}),
])
async def test_list_query_params_invalid(authed, connected, respx_mock, path, params, expected):
    assert fields(await authed.get(P + path, params=params)) == expected
    assert len(respx_mock.calls) == 0


@pytest.mark.parametrize("params,page_sent", [({"page": 1}, "1"), ({"page": schemas.PAGE_MAX}, str(schemas.PAGE_MAX)),
                                              ({}, "1"), ({"q": "x" * 255}, "1"), ({"q": "   "}, "1")])
async def test_list_query_params_valid_edges(authed, connected, respx_mock, params, page_sent):
    route = respx_mock.get(f"{BASE}/api/v5/customers").mock(return_value=httpx.Response(200, json=page("customers", [])))
    r = await authed.get(P + "/customers", params=params)
    assert r.status_code == 200, r.text
    sent = route.calls.last.request.url.params
    assert sent["page"] == page_sent
    if params.get("q", "").strip():
        assert sent["filter[name]"] == params["q"]
    else:
        assert "filter[name]" not in sent


# ----------------------------------------------------------------------------- path params


@pytest.mark.parametrize("bad", ["0", "007", "1234567890123", "1.5", "1e3", "%2E%2E", "1%2F2", "１２"])
@pytest.mark.parametrize("prefix,field", [("/orders/", "order_id"), ("/customers/", "customer_id")])
async def test_path_ids_must_be_internal_ids(authed, connected, respx_mock, bad, prefix, field):
    r = await authed.get(P + prefix + bad)
    if r.status_code == 404 and "detail" in r.json() and not isinstance(r.json()["detail"], dict):
        return  # the router itself didn't match (e.g. an encoded slash): still no provider call
    assert fields(r) == {field: "retailcrm_invalid_id"}
    assert len(respx_mock.calls) == 0


async def test_note_path_id_validated(authed, connected, respx_mock):
    assert fields(await authed.post(P + "/customers/abc/notes", json={"text": "hi"})) == {"customer_id": "retailcrm_invalid_id"}
    assert len(respx_mock.calls) == 0


async def test_path_id_max_digits_passes(authed, connected, respx_mock):
    big = "9" * schemas.ID_MAX_DIGITS
    respx_mock.get(f"{BASE}/api/v5/orders/{big}").mock(return_value=httpx.Response(200, json={"success": True, "order": ORDER}))
    respx_mock.get(f"{BASE}/api/v5/reference/statuses").mock(return_value=httpx.Response(200, json=STATUSES))
    assert (await authed.get(P + f"/orders/{big}")).status_code == 200


# ----------------------------------------------------------------------------- note body


@pytest.mark.parametrize("body,expected", [
    ({"text": ""}, {"text": "required"}),
    ({}, {"text": "required"}),
    ({"text": None}, {"text": "required"}),
    ({"text": "x" * 2001}, {"text": "too_long"}),
    ({"text": 5}, {"text": "invalid"}),
    ({"text": ["a"]}, {"text": "invalid"}),
    ({"text": "a\x00b"}, {"text": "control_chars"}),
    ({"text": "a\x1bb"}, {"text": "control_chars"}),
    ({"text": "hi", "customer": {"id": 1}}, {"customer": "invalid"}),
])
async def test_note_body_invalid(authed, connected, respx_mock, body, expected):
    assert fields(await authed.post(P + "/customers/7/notes", json=body)) == expected
    assert len(respx_mock.calls) == 0


@pytest.mark.parametrize("text", ["a", "x" * 2000, "line 1\nline 2\ttab", "  padded  "])
async def test_note_body_valid_edges(authed, connected, respx_mock, text):
    route = respx_mock.post(f"{BASE}/api/v5/customers/notes/create").mock(
        return_value=httpx.Response(200, json={"success": True, "id": 1}))
    r = await authed.post(P + "/customers/7/notes", json={"text": text})
    assert r.status_code == 200, r.text
    assert json.loads(form_of(route)["note"])["text"] == text.strip()


# ----------------------------------------------------------------------------- AI tools: garbage args


TOO_MANY_ITEMS = [{"product_name": f"p{i}"} for i in range(schemas.ITEMS_MAX + 1)]

GARBAGE = [
    ("retailcrm_list_orders", {"page": -1}, "page"),
    ("retailcrm_list_orders", {"page": 0}, "page"),
    ("retailcrm_list_orders", {"page": 10_000}, "page"),
    ("retailcrm_list_orders", {"page": True}, "page"),
    ("retailcrm_list_orders", {"page": [1]}, "page"),
    ("retailcrm_list_orders", {"query": "x" * 256}, "query"),
    ("retailcrm_list_orders", {"query": "a\x00"}, "query"),
    ("retailcrm_list_orders", {"query": {"$ne": 1}}, "query"),
    ("retailcrm_list_orders", {"number": "12 34"}, "number"),
    ("retailcrm_list_orders", {"number": "1&filter[x]=1"}, "number"),
    ("retailcrm_list_orders", {"number": "x" * 41}, "number"),
    ("retailcrm_list_orders", {"status": "new status"}, "status"),
    ("retailcrm_list_orders", {"status": ["ok", "bad/code"]}, "status"),
    ("retailcrm_list_orders", {"status": ["s"] * 21}, "status"),
    ("retailcrm_list_orders", {"status": {"a": 1}}, "status"),
    ("retailcrm_list_orders", {"created_from": "2024-13-01"}, "created_from"),
    ("retailcrm_list_orders", {"created_from": "yesterday"}, "created_from"),
    ("retailcrm_list_orders", {"created_to": "2024-02-30"}, "created_to"),
    ("retailcrm_list_orders", {"created_from": "2024-03-10", "created_to": "2024-03-01"}, "created_from is after"),
    ("retailcrm_get_order", {"order_id": "../1"}, "order_id"),
    ("retailcrm_get_order", {"order_id": "1?by=externalId"}, "order_id"),
    ("retailcrm_get_order", {"order_id": -5}, "order_id"),
    ("retailcrm_get_order", {"order_id": 0}, "order_id"),
    ("retailcrm_get_order", {"order_id": True}, "order_id"),
    ("retailcrm_get_order", {"order_id": 1.5}, "order_id"),
    ("retailcrm_get_order", {"number": "a b"}, "number"),
    ("retailcrm_search_customers", {"page": 0}, "page"),
    ("retailcrm_search_customers", {"query": "q" * 300}, "query"),
    ("retailcrm_search_products", {"page": "two"}, "page"),
    ("retailcrm_search_products", {"query": 42}, "query"),
    ("retailcrm_get_customer", {"customer_id": "abc"}, "customer_id"),
    ("retailcrm_get_customer", {"customer_id": "7/../8"}, "customer_id"),
    ("retailcrm_get_customer", {"customer_id": None}, "customer_id"),
    ("retailcrm_create_order", {}, "customer_id"),
    ("retailcrm_create_order", {"first_name": "", "items": []}, "customer"),
    ("retailcrm_create_order", {"customer_id": "7a"}, "customer_id"),
    ("retailcrm_create_order", {"first_name": "A" * 101}, "first_name"),
    ("retailcrm_create_order", {"first_name": "A\x07"}, "first_name"),
    ("retailcrm_create_order", {"first_name": "Ali", "phone": "call me"}, "phone"),
    ("retailcrm_create_order", {"first_name": "Ali", "phone": "1234"}, "phone"),
    ("retailcrm_create_order", {"first_name": "Ali", "phone": "+1234567890123456"}, "phone"),
    ("retailcrm_create_order", {"first_name": "Ali", "email": "x@"}, "email"),
    ("retailcrm_create_order", {"first_name": "Ali", "email": "a b@c.uz"}, "email"),
    ("retailcrm_create_order", {"first_name": "Ali", "status": "new status"}, "status"),
    ("retailcrm_create_order", {"first_name": "Ali", "site": "a/b"}, "site"),
    ("retailcrm_create_order", {"first_name": "Ali", "customer_comment": "c" * 2001}, "customer_comment"),
    ("retailcrm_create_order", {"first_name": "Ali", "manager_comment": "m\x00"}, "manager_comment"),
    ("retailcrm_create_order", {"items": "junk"}, "items"),
    ("retailcrm_create_order", {"items": ["junk"]}, "items.0"),
    ("retailcrm_create_order", {"items": [{"quantity": 2}]}, "items.0"),
    ("retailcrm_create_order", {"items": [{"product_name": "A", "quantity": 0}]}, "items.0.quantity"),
    ("retailcrm_create_order", {"items": [{"product_name": "A", "quantity": -1}]}, "items.0.quantity"),
    ("retailcrm_create_order", {"items": [{"product_name": "A", "quantity": "lots"}]}, "items.0.quantity"),
    ("retailcrm_create_order", {"items": [{"product_name": "A", "quantity": 1e9}]}, "items.0.quantity"),
    ("retailcrm_create_order", {"items": [{"product_name": "A", "quantity": float("nan")}]}, "items.0.quantity"),
    ("retailcrm_create_order", {"items": [{"product_name": "A", "price": -1}]}, "items.0.price"),
    ("retailcrm_create_order", {"items": [{"product_name": "A", "price": float("inf")}]}, "items.0.price"),
    ("retailcrm_create_order", {"items": [{"product_name": "A", "price": 1e13}]}, "items.0.price"),
    ("retailcrm_create_order", {"items": [{"offer_id": "x1"}]}, "items.0.offer_id"),
    ("retailcrm_create_order", {"items": [{"product_name": "p" * 256}]}, "items.0.product_name"),
    ("retailcrm_create_order", {"items": TOO_MANY_ITEMS}, "items"),
    ("retailcrm_change_order_status", {"order_id": "x", "status": "new"}, "order_id"),
    ("retailcrm_change_order_status", {"order_id": "101", "status": ""}, "status"),
    ("retailcrm_change_order_status", {"order_id": "101", "status": "a b"}, "status"),
    ("retailcrm_change_order_status", {"order_id": "101", "status": "s" * 65}, "status"),
    ("retailcrm_change_order_status", {"order_id": "101", "status": "new", "comment": "c" * 2001}, "comment"),
    ("retailcrm_add_customer_note", {"customer_id": "7", "text": ""}, "text"),
    ("retailcrm_add_customer_note", {"customer_id": "7", "text": "   "}, "text"),
    ("retailcrm_add_customer_note", {"customer_id": "7", "text": "t" * 2001}, "text"),
    ("retailcrm_add_customer_note", {"customer_id": "7", "text": "a\x00b"}, "text"),
    ("retailcrm_add_customer_note", {"customer_id": "7", "text": ["a"]}, "text"),
    ("retailcrm_add_customer_note", {"customer_id": "x", "text": "hi"}, "customer_id"),
    ("retailcrm_create_customer", {"first_name": ""}, "first_name"),
    ("retailcrm_create_customer", {"first_name": "Ali", "phone": "12"}, "phone"),
    ("retailcrm_create_customer", {"first_name": "Ali", "email": "bad"}, "email"),
    ("retailcrm_create_customer", {"first_name": "Ali", "last_name": "L" * 101}, "last_name"),
    ("retailcrm_create_customer", {"first_name": "Ali", "site": "x" * 65}, "site"),
]


@pytest.mark.parametrize("name,args,mention", GARBAGE)
async def test_tool_garbage_args_return_text_without_calls(connected, respx_mock, name, args, mention):
    text = await ai_tools.execute(connected.id, name, args)
    assert text.startswith("Error:"), text
    assert mention in text, text
    assert len(respx_mock.calls) == 0


@pytest.mark.parametrize("name", sorted(BY_NAME))
@pytest.mark.parametrize("args", [None, "junk", [1, 2]])
async def test_tool_non_dict_args(connected, respx_mock, name, args):
    """Whatever the model sends instead of an object, the tool answers with text."""
    if name == "retailcrm_order_statuses":
        respx_mock.get(f"{BASE}/api/v5/reference/statuses").mock(return_value=httpx.Response(200, json=STATUSES))
    text = await ai_tools.execute(connected.id, name, args)  # type: ignore[arg-type]
    assert isinstance(text, str) and text


async def test_tool_error_never_echoes_huge_values(connected, respx_mock):
    text = await ai_tools.execute(connected.id, "retailcrm_add_customer_note", {"customer_id": "7", "text": "Z" * 50_000})
    assert text.startswith("Error:") and len(text) < 1600 and "ZZZZ" not in text


# ----------------------------------------------------------------------------- AI tools: valid edges


async def test_create_order_normalises_and_accepts_edges(connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/reference/statuses").mock(return_value=httpx.Response(200, json=STATUSES))
    route = respx_mock.post(f"{BASE}/api/v5/orders/create").mock(
        return_value=httpx.Response(201, json={"success": True, "id": 5, "order": {"id": 5, "number": "5A"}}))
    items = [{"product_name": f"p{i}", "quantity": 0.5, "price": 0} for i in range(schemas.ITEMS_MAX)]
    items[0] = {"offer_id": 11, "quantity": "2", "price": "1,5"}
    text = await ai_tools.execute(connected.id, "retailcrm_create_order", {
        "first_name": "  Ali ", "phone": "+998 (90) 123-45-67", "email": " a@b.uz ", "status": "complete",
        "customer_comment": "line1\nline2", "items": items, "unknown_arg": "ignored"})
    assert json.loads(text)["id"] == "5"
    order = json.loads(form_of(route)["order"])
    assert order["firstName"] == "Ali" and order["phone"] == "+998901234567" and order["email"] == "a@b.uz"
    assert order["customerComment"] == "line1\nline2" and order["status"] == "complete"
    assert len(order["items"]) == schemas.ITEMS_MAX
    assert order["items"][0] == {"quantity": 2.0, "offer": {"id": 11}, "initialPrice": 1.5}
    assert order["items"][1] == {"quantity": 0.5, "productName": "p1", "initialPrice": 0.0}


async def test_create_order_unknown_status_refused_before_post(connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/reference/statuses").mock(return_value=httpx.Response(200, json=STATUSES))
    route = respx_mock.post(f"{BASE}/api/v5/orders/create").mock(return_value=httpx.Response(200, json={"success": True}))
    text = await ai_tools.execute(connected.id, "retailcrm_create_order", {"first_name": "Ali", "status": "nope"})
    assert text.startswith("Error:") and "Unknown status" in text
    assert not route.called


async def test_create_order_site_must_be_one_of_the_keys_stores(user, respx_mock):
    connect_row(user.id, sites=["main", "second"])
    route = respx_mock.post(f"{BASE}/api/v5/orders/create").mock(return_value=httpx.Response(200, json={"success": True}))
    text = await ai_tools.execute(user.id, "retailcrm_create_order", {"first_name": "Ali", "site": "other"})
    assert text.startswith("Error:") and "main, second" in text
    assert not route.called


async def test_change_status_unknown_code_refused(connected, respx_mock):
    respx_mock.get(f"{BASE}/api/v5/reference/statuses").mock(return_value=httpx.Response(200, json=STATUSES))
    edit = respx_mock.post(f"{BASE}/api/v5/orders/101/edit").mock(return_value=httpx.Response(200, json={"success": True}))
    text = await ai_tools.execute(connected.id, "retailcrm_change_order_status", {"order_id": 101, "status": "old"})
    assert "Unknown status" in text  # inactive statuses aren't offered either
    assert not edit.called


async def test_list_orders_dates_and_number_edges(connected, respx_mock):
    route = respx_mock.get(f"{BASE}/api/v5/orders").mock(return_value=httpx.Response(200, json=page("orders", [])))
    respx_mock.get(f"{BASE}/api/v5/reference/statuses").mock(return_value=httpx.Response(200, json=STATUSES))
    await ai_tools.execute(connected.id, "retailcrm_list_orders", {
        "number": "A-100/2", "created_from": "2024-02-29 10:00:00", "created_to": "2024-02-29", "page": 2.0})
    p = route.calls.last.request.url.params
    assert p.get_list("filter[numbers][]") == ["A-100/2"]
    assert p["filter[createdAtFrom]"] == "2024-02-29" and p["filter[createdAtTo]"] == "2024-02-29"
    assert p["page"] == "2"


async def test_create_customer_phone_normalised(connected, respx_mock):
    route = respx_mock.post(f"{BASE}/api/v5/customers/create").mock(
        return_value=httpx.Response(201, json={"success": True, "id": 1}))
    await ai_tools.execute(connected.id, "retailcrm_create_customer", {"first_name": "Ali", "phone": "90 123 45 67"})
    assert json.loads(form_of(route)["customer"])["phones"] == [{"number": "901234567"}]


# ----------------------------------------------------------------------------- validate hook (before the approval card)


@pytest.mark.parametrize("name,args", [
    ("retailcrm_create_order", {"items": [{"product_name": "A", "quantity": 0}]}),
    ("retailcrm_change_order_status", {"order_id": "../1", "status": "new"}),
    ("retailcrm_add_customer_note", {"customer_id": "7", "text": "x" * 2001}),
    ("retailcrm_create_customer", {"first_name": "Ali", "email": "bad"}),
])
def test_gated_tool_check_refuses_invalid_args(name, args):
    _, err = BY_NAME[name].check(args)
    assert err and err.startswith("Error: invalid arguments for " + name)


def test_gated_tool_check_reports_missing_args():
    _, err = BY_NAME["retailcrm_add_customer_note"].check({"customer_id": "7"})
    assert err and err.startswith("Error: missing required argument") and "text" in err


def test_gated_tool_check_normalises_args_for_the_card():
    tool = BY_NAME["retailcrm_create_order"]
    args, err = tool.check({"first_name": " Ali ", "phone": "+998 (90) 123-45-67", "email": "",
                            "items": [{"offer_id": 11, "quantity": "2", "price": "1,5"}], "junk": 1})
    assert err is None
    assert args == {"first_name": "Ali", "phone": "+998901234567",
                    "items": [{"offer_id": "11", "quantity": 2.0, "price": 1.5}]}
    _, detail = tool.describe(args)
    assert "phone: +998901234567" in detail and "• offer 11: 2.0 × 1.5" in detail


def test_every_tool_has_a_validator():
    for t in TOOLS:
        if t.name != "retailcrm_order_statuses":
            assert t.validate is not None, t.name


# ----------------------------------------------------------------------------- schema helpers


@pytest.mark.parametrize("raw,out", [("+998 (90) 123-45-67", "+998901234567"), ("998901234567", "998901234567"),
                                     ("12345", "12345"), (998901234567, "998901234567"), ("", None), (None, None)])
def test_check_phone(raw, out):
    assert schemas.check_phone(raw) == out


@pytest.mark.parametrize("raw,out", [(7, "7"), (" 42 ", "42"), ("9" * 12, "9" * 12)])
def test_check_id(raw, out):
    assert schemas.check_id(raw) == out
