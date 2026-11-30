"""Input validation at the BILLZ boundary: router bodies / query / path params and AI tool arguments.

Every invalid value is rejected before anything is sent to BILLZ (respx records no calls)."""

from datetime import date, timedelta

import httpx
import pytest

from app.ai import tools as ai_tools
from app.integrations.billz import client as bz
from app.integrations.billz import schemas as S
from app.integrations.billz.tools import TOOLS
from tests.integrations.billz.conftest import BASE, C1, S1, S2, pair, wrapped

pytestmark = pytest.mark.respx(base_url=BASE, assert_all_called=False)

URL = "/api/v1/connectors/billz"


def fields(r) -> dict:
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "validation_error"
    return detail["fields"]


def tashkent_today() -> date:
    return S.today()


# ----------------------------------------------------------------------------- connect


@pytest.mark.parametrize("key", ["a" * S.SECRET_MIN, "x" * S.SECRET_MAX, "Ab0.-_~+/=!@#$%^&*()[]{}",
                                 "  padded-key-123  "])
async def test_connect_accepts_valid_keys(authed, user, respx_mock, key):
    login = respx_mock.post("/v1/auth/login").mock(return_value=wrapped(pair()))
    respx_mock.get("/v1/company").mock(return_value=wrapped({"name": "Shop", "shops_count": 1}))
    r = await authed.post(f"{URL}/connect", json={"secret_key": key})
    assert r.status_code == 200, r.text
    import json
    assert json.loads(login.calls.last.request.content) == {"secret_token": key.strip()}


@pytest.mark.parametrize("body,expected", [
    ({"secret_key": 12345678}, {"secret_key": "invalid"}),
    ({"secret_key": None}, {"secret_key": "required"}),
    ({"secret_key": "key\x00key-key"}, {"secret_key": "control_chars"}),
    ({"secret_key": "key\u200bkey-key"}, {"secret_key": "control_chars"}),
    ({"secret_key": "good-key-123", "extra": 1}, {"extra": "invalid"}),
])
async def test_connect_body_rejected(authed, respx_mock, body, expected):
    r = await authed.post(f"{URL}/connect", json=body)
    assert fields(r) == expected
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- path ids


@pytest.mark.parametrize("raw", ["abc", "c1", "...", f"{C1}x", C1[:-1], f"{C1}%3Fx%3D1",
                                 "g" * 8 + C1[8:], "a" * 65])
async def test_client_id_must_be_uuid(authed, connected, respx_mock, raw):
    r = await authed.get(f"{URL}/clients/{raw}")
    assert fields(r) == {"client_id": "billz_invalid_id"}
    assert not respx_mock.calls


async def test_client_id_with_slashes_never_reaches_billz(authed, connected, respx_mock):
    r = await authed.get(f"{URL}/clients/..%2F..%2Fv1%2Fcompany")
    assert r.status_code in (404, 422)  # the router doesn't even match it
    assert not respx_mock.calls


async def test_client_id_uppercase_is_normalised(authed, connected, respx_mock):
    route = respx_mock.get(f"/v1/customer/{C1}").mock(return_value=httpx.Response(200, json={"id": C1}))
    respx_mock.get("/v1/debt").mock(return_value=httpx.Response(200, json={"data": []}))
    r = await authed.get(f"{URL}/clients/{C1.upper()}")
    assert r.status_code == 200 and route.called


async def test_client_function_rejects_bad_id_without_call(connected, respx_mock):
    with pytest.raises(bz.IntegrationError) as e:
        await bz.get_client(connected.id, "../company")
    assert e.value.code == "billz_invalid_request"
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- list queries


@pytest.mark.parametrize("path", ["/products", "/clients"])
@pytest.mark.parametrize("params,expected", [
    ({"q": "x" * (S.SEARCH_MAX + 1)}, {"q": "too_long"}),
    ({"q": "bad\x00"}, {"q": "control_chars"}),
    ({"page": "0"}, {"page": "out_of_range"}),
    ({"page": str(S.PAGE_MAX + 1)}, {"page": "out_of_range"}),
    ({"page": "-1"}, {"page": "out_of_range"}),
    ({"page": "abc"}, {"page": "invalid"}),
    ({"page": "1.5"}, {"page": "invalid"}),
])
async def test_list_queries_rejected(authed, connected, respx_mock, path, params, expected):
    r = await authed.get(f"{URL}{path}", params=params)
    assert fields(r) == expected
    assert not respx_mock.calls


@pytest.mark.parametrize("path,provider", [("/products", "/v2/products"), ("/clients", "/v1/client")])
async def test_list_queries_edge_values_pass(authed, connected, respx_mock, path, provider):
    route = respx_mock.get(provider).mock(return_value=httpx.Response(200, json={}))
    q = "  " + "я" * S.SEARCH_MAX + "  "
    r = await authed.get(f"{URL}{path}", params={"q": q, "page": S.PAGE_MAX, "unknown": "ignored"})
    assert r.status_code == 200, r.text
    params = route.calls.last.request.url.params
    assert params["search"] == "я" * S.SEARCH_MAX and params["page"] == str(S.PAGE_MAX)


# ----------------------------------------------------------------------------- periods


def _d(days: int) -> str:
    return (tashkent_today() + timedelta(days=days)).isoformat()


@pytest.mark.parametrize("path", ["/sales", "/sales/totals"])
@pytest.mark.parametrize("params,expected", [
    ({"start_date": "2026-11-10", "end_date": "2026-11-01"}, {"end_date": "billz_invalid_range"}),
    ({"start_date": "2025-01-01", "end_date": "2026-01-02"}, {"end_date": "billz_range_too_long"}),
    ({"start_date": "2026-02-30"}, {"start_date": "invalid_date"}),
    ({"start_date": "20261101"}, {"start_date": "invalid_date"}),
    ({"end_date": "2026-11-01; DROP"}, {"end_date": "invalid_date"}),
    ({"start_date": "1999-12-31"}, {"start_date": "out_of_range"}),
    ({"end_date": "FUTURE"}, {"end_date": "out_of_range"}),
])
async def test_period_rejected(authed, connected, respx_mock, path, params, expected):
    params = {k: (_d(30) if v == "FUTURE" else v) for k, v in params.items()}
    r = await authed.get(f"{URL}{path}", params=params)
    assert fields(r) == expected
    assert not respx_mock.calls


@pytest.mark.parametrize("path,provider", [("/sales", "/v1/transaction-report-table"),
                                           ("/sales/totals", "/v1/transaction-report-totals")])
async def test_period_edge_values_pass(authed, connected, respx_mock, path, provider):
    route = respx_mock.get(provider).mock(return_value=httpx.Response(200, json={}))
    # exactly 366 days, ending tomorrow (Tashkent vs. device clock), with a tolerated ISO time.
    start = (tashkent_today() + timedelta(days=1 - 365)).isoformat()
    r = await authed.get(f"{URL}{path}", params={"start_date": start + "T00:00:00", "end_date": _d(1)})
    assert r.status_code == 200, r.text
    params = route.calls.last.request.url.params
    assert params["start_date"] == start and params["end_date"] == _d(1)


async def test_client_period_too_long_is_400(connected, respx_mock):
    with pytest.raises(bz.IntegrationError) as e:
        await bz.sales_totals(connected.id, start="2020-01-01", end="2026-01-01")
    assert e.value.code == "billz_invalid_request"
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- tools: garbage args


TOOL_CASES = [
    ("billz_list_shops", {"x": 1}, "x: unknown argument"),
    ("billz_debt_stats", {"anything": True}, "anything: unknown argument"),
    ("billz_search_products", {"query": "x" * 101}, "query: This value is too long"),
    ("billz_search_products", {"page": 0}, "page: This value is out of range"),
    ("billz_search_products", {"page": True}, "page: Invalid value"),
    ("billz_search_products", {"page": "two"}, "page: Invalid value"),
    ("billz_search_products", {"include_out_of_stock": "maybe"}, "include_out_of_stock:"),
    ("billz_low_stock", {"threshold": -1}, "threshold: This value is out of range"),
    ("billz_low_stock", {"threshold": 1e9}, "threshold: This value is out of range"),
    ("billz_low_stock", {"threshold": "nan"}, "threshold: Invalid value"),
    ("billz_low_stock", {"threshold": [3]}, "threshold: Invalid value"),
    ("billz_low_stock", {"shop_name": "s" * 101}, "shop_name: This value is too long"),
    ("billz_search_clients", {"query": "ali\x07"}, "query: This value contains invalid characters"),
    ("billz_search_clients", {"page": 10 ** 6}, "page: This value is out of range"),
    ("billz_get_client", {"client_id": "../../v1/company"}, "client_id: Invalid BILLZ id"),
    ("billz_get_client", {"client_id": f"{C1}/debt"}, "client_id: Invalid BILLZ id"),
    ("billz_get_client", {"client_id": 42}, "client_id: Invalid BILLZ id"),
    ("billz_list_debts", {"status": "late"}, "status:"),
    ("billz_list_sales", {"order_type": "REFUND"}, "order_type:"),
    ("billz_list_sales", {"shop_ids": ["../x"]}, "shop_ids: Invalid BILLZ id"),
    ("billz_list_sales", {"shop_ids": [S1] * 51}, "shop_ids: This value is too long"),
    ("billz_list_sales", {"shop_ids": 5}, "shop_ids: Invalid value"),
    ("billz_list_sales", {"start_date": "2026-11-10", "end_date": "2026-11-01"},
     "end_date: The start date must be on or before the end date"),
    ("billz_sales_totals", {"shop_ids": [None]}, "shop_ids: This field is required"),
    ("billz_sales_totals", {"start_date": "2020-01-01", "end_date": "2026-01-01"},
     "end_date: The period can be at most 366 days"),
    ("billz_sales_totals", {"end_date": "2099-01-01"}, "end_date: This value is out of range"),
    ("billz_sales_by_shop", {"detalization": "fortnight"}, "detalization:"),
    ("billz_sales_by_shop", {"currency": "US$"}, "currency: Use a three-letter currency code"),
    ("billz_product_sales", {"limit": 0}, "limit: This value is out of range"),
    ("billz_product_sales", {"limit": 101}, "limit: This value is out of range"),
    ("billz_product_sales", {"limit": "lots"}, "limit: Invalid value"),
    ("billz_create_client", {}, "first_name: This field is required"),
    ("billz_create_client", {"first_name": "   "}, "first_name: This field is required"),
    ("billz_create_client", {"first_name": "A" * 101}, "first_name: This value is too long"),
    ("billz_create_client", {"first_name": "Ali1"}, "first_name: Use letters"),
    ("billz_create_client", {"first_name": "<script>"}, "first_name: Use letters"),
    ("billz_create_client", {"first_name": "Ali\x00"}, "first_name: This value contains invalid characters"),
    ("billz_create_client", {"first_name": "Ali", "last_name": "--"}, "last_name: Use letters"),
    ("billz_create_client", {"first_name": "Ali", "phone_number": "+1"}, "phone_number: Enter a valid phone number"),
    ("billz_create_client", {"first_name": "Ali", "phone_number": "12345"}, "phone_number:"),
    ("billz_create_client", {"first_name": "Ali", "phone_number": "+99890111223"}, "phone_number:"),
    ("billz_create_client", {"first_name": "Ali", "phone_number": "+9989011122334"}, "phone_number:"),
    ("billz_create_client", {"first_name": "Ali", "phone_number": "+998 01 111 22 33"}, "phone_number:"),
    ("billz_create_client", {"first_name": "Ali", "phone_number": "90 111 22 33 ext 5"}, "phone_number:"),
    ("billz_create_client", {"first_name": "Ali", "phone_number": "+998+901112233"}, "phone_number:"),
    ("billz_create_client", {"first_name": "Ali", "phone_number": 998901112233}, "phone_number:"),
    ("billz_create_client", {"first_name": "Ali", "date_of_birth": "2099-01-01"},
     "date_of_birth: This value is out of range"),
    ("billz_create_client", {"first_name": "Ali", "date_of_birth": "1899-12-31"}, "date_of_birth: This value is out"),
    ("billz_create_client", {"first_name": "Ali", "date_of_birth": "05/05/1990"}, "date_of_birth: Enter a valid date"),
    ("billz_create_client", {"first_name": "Ali", "gender": "other"}, "gender:"),
    ("billz_create_client", {"first_name": "Ali", "role": "admin"}, "role: unknown argument"),
]


@pytest.mark.parametrize("name,args,expected", TOOL_CASES, ids=[f"{c[0]}-{i}" for i, c in enumerate(TOOL_CASES)])
async def test_tool_garbage_args_return_text_without_calls(connected, respx_mock, name, args, expected):
    out = await ai_tools.execute(connected.id, name, args)
    assert out.startswith(f"Error: invalid arguments for {name}: "), out
    assert expected in out, out
    assert not respx_mock.calls


def test_every_tool_has_a_garbage_case():
    assert {t.name for t in TOOLS} <= {c[0] for c in TOOL_CASES}


async def test_tool_non_dict_args_are_rejected(connected, respx_mock):
    out = await ai_tools.execute(connected.id, "billz_get_client", ["x"])  # type: ignore[arg-type]
    assert out.startswith("Error: invalid arguments for billz_get_client:")
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- tools: valid edges


@pytest.mark.parametrize("args,expected", [
    ({"first_name": " Oʻgʻiloy ", "last_name": "O'Neil-Smith"}, {"first_name": "Oʻgʻiloy", "last_name": "O'Neil-Smith"}),
    ({"first_name": "Jean  Luc", "phone_number": "+7 701 123 45 67"},
     {"first_name": "Jean Luc", "phone_number": "+77011234567"}),
    ({"first_name": "Алишер", "phone_number": "998901112233", "date_of_birth": "1900-01-01", "gender": "FEMALE"},
     {"first_name": "Алишер", "phone_number": "+998901112233", "date_of_birth": "1900-01-01", "gender": 2}),
    ({"first_name": "A" * 100, "phone_number": "(90) 111.22.33"},
     {"first_name": "A" * 100, "phone_number": "+998901112233"}),
])
async def test_create_client_valid_edges(connected, respx_mock, args, expected):
    import json
    route = respx_mock.post("/v1/client").mock(return_value=httpx.Response(200, json={"id": C1}))
    out = await ai_tools.execute(connected.id, "billz_create_client", args)
    assert not out.startswith("Error"), out
    assert json.loads(route.calls.last.request.content) == expected


async def test_create_client_birthday_today_ok(connected, respx_mock):
    import json
    route = respx_mock.post("/v1/client").mock(return_value=httpx.Response(200, json={"id": C1}))
    await ai_tools.execute(connected.id, "billz_create_client",
                           {"first_name": "Baby", "date_of_birth": tashkent_today().isoformat()})
    assert json.loads(route.calls.last.request.content)["date_of_birth"] == tashkent_today().isoformat()


def test_gated_create_client_check_rejects_before_any_card():
    """`Tool.check` runs before the approval card: invalid args → error text, no card."""
    tool = next(t for t in TOOLS if t.name == "billz_create_client")
    args, error = tool.check({"first_name": "Ali", "phone_number": "bad", "date_of_birth": "2099-01-01"})
    assert error == ("Error: invalid arguments for billz_create_client: phone_number: Enter a valid phone number; "
                     "date_of_birth: This value is out of range. Fix them and call the tool again.")


def test_gated_create_client_check_normalises_and_card_shows_it():
    tool = next(t for t in TOOLS if t.name == "billz_create_client")
    args, error = tool.check({"first_name": " Ali ", "phone_number": "90 111 22 33", "gender": "Male",
                              "date_of_birth": "1990-05-05T10:00:00", "last_name": ""})
    assert error is None
    assert args == {"first_name": "Ali", "phone_number": "+998901112233", "gender": "male",
                    "date_of_birth": "1990-05-05"}
    _, detail = tool.describe(args)
    assert detail.splitlines() == ["Name: Ali", "Phone: +998901112233", "Birthday: 1990-05-05", "Gender: male"]


def test_every_tool_has_a_validator_and_normalised_args_revalidate():
    for t in TOOLS:
        assert t.validate is not None, t.name
    tool = next(t for t in TOOLS if t.name == "billz_list_sales")
    args, error = tool.check({"shop_ids": S1.upper(), "order_type": "sale", "start_date": "2026-11-01"})
    assert error is None and args == {"shop_ids": [S1], "order_type": "SALE", "start_date": "2026-11-01", "page": 1}
    assert tool.check(args) == (args, None)  # idempotent: execute() re-checks, impl parses again


async def test_tool_shop_ids_single_string_and_dedupe(connected, respx_mock):
    route = respx_mock.get("/v1/transaction-report-totals").mock(return_value=httpx.Response(200, json={}))
    await ai_tools.execute(connected.id, "billz_sales_totals", {"shop_ids": S2.upper()})
    assert route.calls.last.request.url.params["shop_ids"] == S2
    await ai_tools.execute(connected.id, "billz_sales_totals", {"shop_ids": [S1, S2, S1.upper()] + [S2] * 47})
    assert route.calls.last.request.url.params["shop_ids"] == f"{S1},{S2}"


async def test_tool_numbers_from_strings(connected, respx_mock):
    route = respx_mock.get("/v2/products").mock(return_value=httpx.Response(200, json={"products": []}))
    await ai_tools.execute(connected.id, "billz_search_products", {"page": "3", "include_out_of_stock": None})
    params = route.calls.last.request.url.params
    assert params["page"] == "3" and params["include_empty_stocks"] == "true"
    out = await ai_tools.execute(connected.id, "billz_low_stock", {"threshold": "0.5", "shop_name": None})
    assert out.startswith("No products")


async def test_low_stock_max_pages_is_bounded(connected, respx_mock):
    route = respx_mock.get("/v2/products").mock(return_value=httpx.Response(200, json={
        "count": 10 ** 6, "products": [{"id": str(i), "name": "x"} for i in range(100)]}))
    res = await bz.low_stock(connected.id, threshold=-1, max_pages=1000)
    assert route.call_count == bz.MAX_SCAN_PAGES and res["complete"] is False
    route.reset()
    await bz.low_stock(connected.id, threshold=-1, max_pages=0)
    assert route.call_count == 1


async def test_client_ids_helper_rejects_bad_shop_id(connected, respx_mock):
    with pytest.raises(bz.IntegrationError):
        await bz.sales_totals(connected.id, shop_ids=["1 OR 1=1"])
    with pytest.raises(bz.IntegrationError):
        bz._ids([S1] * 0 + [f"{i:08x}-0000-0000-0000-000000000000" for i in range(S.SHOP_IDS_MAX + 1)])
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- unit: phone rules


@pytest.mark.parametrize("raw,out", [
    ("+998901112233", "+998901112233"), ("901112233", "+998901112233"), ("998 90 111 22 33", "+998901112233"),
    ("+44 20 7946 0958", "+442079460958"), ("", None), ("   ", None), (None, None),
])
def test_phone_normalisation(raw, out):
    assert S.phone(raw) == out
