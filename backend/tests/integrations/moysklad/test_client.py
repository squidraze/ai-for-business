"""МойСклад client: transport (headers, retries, error mapping), pure helpers, reports and writes."""

import json
from datetime import date, timedelta

import httpx
import pytest

from app.integrations.errors import IntegrationError, NotConnected
from app.integrations.moysklad import client as ms
from tests.integrations.moysklad.conftest import (
    AGENT_ID,
    CLIENT_TIMEOUTS,
    ORDER_ID,
    ORG_HREF,
    PRODUCT_ID,
    TOKEN,
    err,
    ok,
    store,
)


def body_of(route) -> dict:
    return json.loads(route.calls.last.request.read())


# ----------------------------------------------------------------------------- transport


async def test_request_sends_bearer_and_gzip_headers(ms_route):
    route = ms_route("GET", "context/employee").mock(return_value=ok({"uid": "x"}))
    assert await ms._request(TOKEN, "GET", "/context/employee") == {"uid": "x"}
    req = route.calls.last.request
    assert req.headers["Authorization"] == f"Bearer {TOKEN}"
    assert req.headers["Accept-Encoding"] == "gzip"
    assert req.headers.get("Content-Type") != "application/json"
    assert str(req.url) == f"{ms.BASE_URL}/context/employee"


async def test_post_sends_json_body_and_content_type(ms_route):
    route = ms_route("POST", "entity/counterparty").mock(return_value=ok({"id": "1"}))
    await ms._request(TOKEN, "POST", "entity/counterparty", body={"name": "A"})
    req = route.calls.last.request
    assert req.headers["Content-Type"] == "application/json"
    assert req.headers["Accept-Encoding"] == "gzip"
    assert req.headers["Authorization"] == f"Bearer {TOKEN}"
    assert body_of(route) == {"name": "A"}


async def test_401_with_saved_token_is_not_connected(ms_route):
    ms_route("GET", "entity/counterparty").mock(return_value=err(401, "Authentication error"))
    with pytest.raises(NotConnected) as e:
        await ms._request(TOKEN, "GET", "entity/counterparty")
    assert e.value.status_code == 409
    assert e.value.code == "moysklad_not_connected"
    assert "Authentication error" in str(e.value)


async def test_401_with_new_token_is_invalid_token(ms_route):
    ms_route("GET", "context/employee").mock(return_value=err(401))
    with pytest.raises(IntegrationError) as e:
        await ms._request(TOKEN, "GET", "context/employee", stored=False)
    assert not isinstance(e.value, NotConnected)
    assert (e.value.status_code, e.value.code) == (400, "moysklad_invalid_token")


@pytest.mark.parametrize(
    "status,code,http",
    [
        (400, "moysklad_invalid_request", 400),
        (403, "moysklad_forbidden", 403),
        (404, "moysklad_not_found", 404),
        (412, "moysklad_invalid_request", 400),
        (500, "moysklad_unavailable", 502),
        (503, "moysklad_unavailable", 502),
    ],
)
async def test_error_mapping(ms_route, status, code, http):
    ms_route("GET", "entity/x").mock(return_value=err(status, "detail text"))
    with pytest.raises(IntegrationError) as e:
        await ms._request(TOKEN, "GET", "entity/x")
    assert (e.value.status_code, e.value.code) == (http, code)


async def test_error_text_from_non_json_body(ms_route):
    ms_route("GET", "entity/x").mock(return_value=httpx.Response(400, text="<html>bad</html>"))
    with pytest.raises(IntegrationError) as e:
        await ms._request(TOKEN, "GET", "entity/x")
    assert "HTTP 400" in str(e.value)


async def test_error_text_uses_error_message_and_trims(ms_route):
    ms_route("GET", "entity/x").mock(
        return_value=httpx.Response(400, json={"errors": [{"error_message": "y" * 1000}]}))
    with pytest.raises(IntegrationError) as e:
        await ms._request(TOKEN, "GET", "entity/x")
    assert "y" * 300 in str(e.value) and "y" * 301 not in str(e.value)


@pytest.mark.parametrize("body", [{"errors": []}, {"other": 1}, [1, 2], {"errors": ["str"]}])
def test_error_text_fallbacks(body):
    assert ms._error_text(httpx.Response(418, json=body)) == "HTTP 418"


async def test_429_retried_after_lognex_header_then_success(ms_route, sleeps):
    route = ms_route("GET", "entity/x").mock(side_effect=[
        err(429, headers={"X-Lognex-Retry-After": "1500"}),
        ok({"rows": []}),
    ])
    assert await ms._request(TOKEN, "GET", "entity/x") == {"rows": []}
    assert route.call_count == 2
    assert sleeps == [1.5]


async def test_429_retry_exhausted_is_rate_limited(ms_route, sleeps):
    route = ms_route("GET", "entity/x").mock(return_value=err(429))
    with pytest.raises(IntegrationError) as e:
        await ms._request(TOKEN, "GET", "entity/x")
    assert (e.value.status_code, e.value.code) == (429, "moysklad_rate_limited")
    assert route.call_count == 3
    assert sleeps == [1.0, 2.0]


@pytest.mark.parametrize(
    "headers,attempt,expected",
    [
        ({"X-Lognex-Retry-After": "1500"}, 0, 1.5),
        ({"X-Lognex-Retry-After": "100"}, 0, 0.3),  # floor
        ({"X-Lognex-Retry-After": "60000"}, 0, ms.MAX_RETRY_WAIT),  # cap
        ({"X-Lognex-Reset": "2000"}, 0, 2.0),
        ({"X-Lognex-Retry-After": "soon"}, 1, 2.0),
        ({}, 0, 1.0),
        ({}, 1, 2.0),
    ],
)
def test_retry_after(headers, attempt, expected):
    assert ms._retry_after(httpx.Response(429, headers=headers), attempt) == expected


@pytest.mark.parametrize("exc", [httpx.ConnectTimeout("t"), httpx.ReadTimeout("t")])
async def test_timeout_is_unavailable(ms_route, exc):
    ms_route("GET", "entity/x").mock(side_effect=exc)
    with pytest.raises(IntegrationError) as e:
        await ms._request(TOKEN, "GET", "entity/x")
    assert (e.value.status_code, e.value.code) == (502, "moysklad_unavailable")
    assert "in time" in str(e.value)


async def test_network_error_is_unavailable(ms_route):
    ms_route("GET", "entity/x").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(IntegrationError) as e:
        await ms._request(TOKEN, "GET", "entity/x")
    assert e.value.code == "moysklad_unavailable"
    assert "ConnectError" in str(e.value)


async def test_unreadable_200_is_unavailable(ms_route):
    ms_route("GET", "entity/x").mock(return_value=httpx.Response(200, text="not json"))
    with pytest.raises(IntegrationError) as e:
        await ms._request(TOKEN, "GET", "entity/x")
    assert e.value.code == "moysklad_unavailable"


async def test_request_uses_explicit_short_timeout(ms_route):
    assert 0 < ms.TIMEOUT < 30
    ms_route("GET", "entity/x").mock(return_value=ok({}))
    await ms._request(TOKEN, "GET", "entity/x")
    assert CLIENT_TIMEOUTS == [ms.TIMEOUT]


def test_semaphore_per_token():
    a = ms._sem("t1")
    assert ms._sem("t1") is a
    assert ms._sem("t2") is not a


def test_token_without_row_is_not_connected(user):
    with pytest.raises(NotConnected):
        ms._token(user.id)


# ----------------------------------------------------------------------------- helpers


@pytest.mark.parametrize(
    "value,expected",
    [(12345, 123.45), ("100", 1.0), (0, 0.0), (None, None), ("", None), ("abc", None), ([1], None), (1, 0.01)],
)
def test_money_kopecks_to_major(value, expected):
    assert ms._money(value) == expected


@pytest.mark.parametrize("value,expected", [(3, 3.0), ("2.5", 2.5), (None, None), ("", None), ("x", None), ({}, None)])
def test_num(value, expected):
    assert ms._num(value) == expected


@pytest.mark.parametrize(
    "href,expected",
    [
        (f"{ms.BASE_URL}/entity/product/{PRODUCT_ID}", PRODUCT_ID),
        (f"{ms.BASE_URL}/entity/product/{PRODUCT_ID}/?expand=x", PRODUCT_ID),
        (None, ""),
        ("", ""),
    ],
)
def test_id_from_href(href, expected):
    assert ms._id_from_href(href) == expected


def test_meta():
    assert ms._meta({"meta": {"href": "h"}}) == {"href": "h"}
    assert ms._meta({}) == {}
    assert ms._meta(None) == {}
    assert ms._meta("str") == {}


def test_trim():
    assert ms._trim("  hi  ") == "hi"
    assert ms._trim("   ") is None
    assert ms._trim(None) is None
    assert ms._trim(5) is None
    assert ms._trim("x" * 10, 4) == "xxxx…"


def test_check_uuid():
    assert ms._check_uuid(f" {AGENT_ID} ", "id") == AGENT_ID
    for bad in ("", "123", None, "zzzzzzzz-2222-2222-2222-222222222222"):
        with pytest.raises(IntegrationError) as e:
            ms._check_uuid(bad, "id")
        assert e.value.code == "moysklad_invalid_request"


def test_escape_filter_semicolon():
    assert ms._escape_filter("a;b;c") == "a\\;b\\;c"
    assert ms._escape_filter("plain") == "plain"


@pytest.mark.parametrize(
    "value,end,expected",
    [
        ("2026-11-01", False, "2026-11-01 00:00:00"),
        ("2026-11-01", True, "2026-11-01 23:59:59"),
        ("2026-11-01T10:20:30", False, "2026-11-01 10:20:30"),
        ("2026-11-01T10:20:30+03:00", False, "2026-11-01 10:20:30"),
        (None, False, None),
        ("", False, None),
    ],
)
def test_moment_to_api_format(value, end, expected):
    assert ms._moment(value, end=end) == expected


def test_moment_converts_other_timezones_to_moscow():
    # The API reads moments as Moscow time (UTC+3): 07:20 UTC is 10:20 in Moscow.
    assert ms._moment("2026-11-01T07:20:30Z") == "2026-11-01 10:20:30"
    assert ms._moment("2026-11-01T12:20:30+05:00") == "2026-11-01 10:20:30"


@pytest.mark.parametrize("bad", ["yesterday", "2026-13-01", "01.11.2026"])
def test_moment_bad_date(bad):
    with pytest.raises(IntegrationError) as e:
        ms._moment(bad)
    assert e.value.code == "moysklad_invalid_request"


@pytest.mark.parametrize(
    "value,expected",
    [
        ("2026-11-01 10:20:30.123", "2026-11-01T10:20:30+03:00"),
        ("2026-11-01 10:20:30", "2026-11-01T10:20:30+03:00"),
        ("2026-11-01", None),
        (None, None),
        (123, None),
    ],
)
def test_iso_moscow_to_offset(value, expected):
    assert ms._iso(value) == expected


@pytest.mark.parametrize(
    "meta,offset,count,expected",
    [
        ({"size": 60}, 0, 25, 25),
        ({"size": 50}, 25, 25, None),
        ({"nextHref": "x"}, 0, 25, 25),
        ({}, 0, 25, None),
    ],
)
def test_next(meta, offset, count, expected):
    assert ms._next(meta, offset, count) == expected


def test_state_color():
    assert ms._state({"name": "New", "color": 15106401}) == ("New", "#e68161")
    assert ms._state({"name": "New"}) == ("New", None)
    assert ms._state(None) == (None, None)


@pytest.mark.parametrize("raw", ["Bearer " + TOKEN, "  " + TOKEN + "  ", "bearer " + TOKEN])
def test_normalize_token(raw):
    assert ms._normalize_token(raw) == TOKEN


@pytest.mark.parametrize("raw", ["", "short", "has spaces in the token value", "x" * 600, None])
def test_normalize_token_rejects(raw):
    with pytest.raises(IntegrationError) as e:
        ms._normalize_token(raw)
    assert (e.value.status_code, e.value.code) == (400, "moysklad_invalid_token")


# ----------------------------------------------------------------------------- dashboard


async def test_dashboard_invalid_period(connected, respx_mock):
    with pytest.raises(IntegrationError) as e:
        await ms.dashboard(connected.id, "year")
    assert (e.value.status_code, e.value.code) == (400, "moysklad_invalid_request")
    assert not respx_mock.calls


@pytest.mark.parametrize("period", ["day", "week", "month"])
async def test_dashboard_periods(connected, ms_route, period):
    route = ms_route("GET", f"report/dashboard/{period}").mock(return_value=ok({
        "sales": {"count": 3, "amount": 150000, "movementAmount": -5000},
        "orders": {"count": 2, "amount": 99999, "movementAmount": 100},
        "money": {"income": 10000, "outcome": 2500, "balance": 1000000, "todayMovement": 7500, "movement": 1},
    }))
    res = await ms.dashboard(connected.id, period)
    assert route.called
    assert res == {
        "period": period,
        "currency": "UZS",
        "sales": {"count": 3, "amount": 1500.0, "change_vs_previous": -50.0},
        "orders": {"count": 2, "amount": 999.99, "change_vs_previous": 1.0},
        "money": {"income": 100.0, "outcome": 25.0, "balance": 10000.0, "change_today": 75.0, "change_period": 0.01},
    }


async def test_dashboard_empty_answer(connected, ms_route):
    ms_route("GET", "report/dashboard/day").mock(return_value=ok({}))
    res = await ms.dashboard(connected.id)
    assert res["sales"] == {"count": None, "amount": None, "change_vs_previous": None}
    assert res["money"]["balance"] is None


# ----------------------------------------------------------------------------- sales report


def _profit_row(name, sell_sum, qty=1, cost=0, profit=0, ret=0):
    return {"assortment": {"name": name, "code": name.lower()}, "sellQuantity": qty, "sellSum": sell_sum,
            "sellCostSum": cost, "profit": profit, "returnSum": ret}


async def test_sales_report_totals_sorting_and_period(connected, ms_route):
    route = ms_route("GET", "report/profit/byproduct").mock(return_value=ok({
        "meta": {"size": 2},
        "rows": [_profit_row("Small", 1000, 1, 500, 500), _profit_row("Big", 250000, 5, 100000, 150000, 2000)],
    }))
    res = await ms.sales_report(connected.id, "2026-11-01", "2026-11-30", top=1)
    params = route.calls.last.request.url.params
    assert params["momentFrom"] == "2026-11-01 00:00:00"
    assert params["momentTo"] == "2026-11-30 23:59:59"
    assert params["limit"] == "100"
    assert res["period"] == {"from": "2026-11-01 00:00:00", "to": "2026-11-30 23:59:59"}
    assert res["currency"] == "UZS"
    assert res["complete"] is True
    assert res["products_counted"] == 2
    assert res["totals"] == {"sold_quantity": 6.0, "sales_sum": 2510.0, "cost_sum": 1005.0, "profit": 1505.0,
                             "returns_sum": 20.0}
    assert [p["name"] for p in res["top_products"]] == ["Big"]
    assert res["top_products"][0]["sales_sum"] == 2500.0


async def test_sales_report_default_period_is_last_30_days(connected, ms_route):
    route = ms_route("GET", "report/profit/byproduct").mock(return_value=ok({"meta": {"size": 0}, "rows": []}))
    res = await ms.sales_report(connected.id)
    today = date.today()
    params = route.calls.last.request.url.params
    assert params["momentFrom"] == f"{(today - timedelta(days=30)).isoformat()} 00:00:00"
    assert params["momentTo"] == f"{today.isoformat()} 23:59:59"
    assert res["products_counted"] == 0
    assert res["totals"]["sales_sum"] == 0


async def test_sales_report_pages_at_most_three_times(connected, ms_route):
    page = {"meta": {"size": 1000}, "rows": [_profit_row(f"P{i}", 100) for i in range(100)]}
    route = ms_route("GET", "report/profit/byproduct").mock(return_value=ok(page))
    res = await ms.sales_report(connected.id)
    assert route.call_count == 3
    assert [c.request.url.params["offset"] for c in route.calls] == ["0", "100", "200"]
    assert res["complete"] is False
    assert res["products_counted"] == 300


async def test_sales_report_bad_date(connected, respx_mock):
    with pytest.raises(IntegrationError) as e:
        await ms.sales_report(connected.id, "last week")
    assert e.value.code == "moysklad_invalid_request"
    assert not respx_mock.calls


# ----------------------------------------------------------------------------- writes


async def test_create_counterparty_payload(connected, ms_route):
    route = ms_route("POST", "entity/counterparty").mock(return_value=ok({
        "id": AGENT_ID, "name": "Ali", "meta": {"uuidHref": "https://online.moysklad.ru/app/#company/edit?id=x"}}))
    res = await ms.create_counterparty(connected.id, "  Ali  ", phone="+998901234567", email="",
                                       inn=123456789, company_type="individualUZ", address="Tashkent")
    # Uzbek types keep the tax id in mod__requisites__uz, not in the RU-only top-level `inn`
    assert body_of(route) == {"name": "Ali", "phone": "+998901234567", "mod__requisites__uz": {"inn": "123456789"},
                              "actualAddress": "Tashkent", "companyType": "individualUZ"}
    assert res == {"id": AGENT_ID, "name": "Ali", "url": "https://online.moysklad.ru/app/#company/edit?id=x"}


async def test_create_counterparty_name_is_cut_to_255(connected, ms_route):
    route = ms_route("POST", "entity/counterparty").mock(return_value=ok({}))
    res = await ms.create_counterparty(connected.id, "n" * 300)
    assert body_of(route) == {"name": "n" * 255}
    assert res == {"id": None, "name": None, "url": None}


async def test_create_counterparty_validation(connected, respx_mock):
    with pytest.raises(IntegrationError) as e:
        await ms.create_counterparty(connected.id, "   ")
    assert e.value.code == "moysklad_invalid_request"
    with pytest.raises(IntegrationError) as e:
        await ms.create_counterparty(connected.id, "Ali", company_type="alien")
    assert e.value.code == "moysklad_invalid_request"
    assert not respx_mock.calls


async def test_create_order_payload(connected, ms_route):
    service_id = PRODUCT_ID.replace("3", "5")
    route = ms_route("POST", "entity/customerorder").mock(return_value=ok({
        "id": ORDER_ID, "name": "00042", "sum": 270000, "meta": {"uuidHref": "https://online.moysklad.ru/x"}}))
    res = await ms.create_order(connected.id, AGENT_ID, [
        {"id": PRODUCT_ID, "quantity": 2, "price": 1250.5},
        {"id": service_id, "type": "service", "quantity": "1", "price": 0},
    ], description="Deliver tomorrow")
    body = body_of(route)
    assert body["organization"] == {"meta": {"href": ORG_HREF, "type": "organization",
                                             "mediaType": "application/json"}}
    assert body["agent"] == {"meta": {"href": f"{ms.BASE_URL}/entity/counterparty/{AGENT_ID}",
                                      "type": "counterparty", "mediaType": "application/json"}}
    assert body["positions"] == [
        {"quantity": 2.0, "price": 125050,
         "assortment": {"meta": {"href": f"{ms.BASE_URL}/entity/product/{PRODUCT_ID}", "type": "product",
                                 "mediaType": "application/json"}}},
        {"quantity": 1.0, "price": 0,
         "assortment": {"meta": {"href": f"{ms.BASE_URL}/entity/service/{service_id}",
                                 "type": "service", "mediaType": "application/json"}}},
    ]
    assert body["description"] == "Deliver tomorrow"
    assert res == {"id": ORDER_ID, "name": "00042", "sum": 2700.0, "currency": "UZS",
                   "url": "https://online.moysklad.ru/x"}


async def test_create_order_price_rounding_is_exact(connected, ms_route):
    route = ms_route("POST", "entity/customerorder").mock(return_value=ok({"id": ORDER_ID}))
    await ms.create_order(connected.id, AGENT_ID, [{"id": PRODUCT_ID, "quantity": 1, "price": 19.99}])
    body = body_of(route)
    assert body["positions"][0]["price"] == 1999
    assert isinstance(body["positions"][0]["price"], int)
    assert "description" not in body


async def test_create_order_uses_default_sale_price(connected, ms_route):
    ms_route("GET", f"entity/product/{PRODUCT_ID}").mock(return_value=ok({"salePrices": [{"value": 50000}]}))
    route = ms_route("POST", "entity/customerorder").mock(return_value=ok({"id": ORDER_ID}))
    await ms.create_order(connected.id, AGENT_ID, [{"id": PRODUCT_ID, "quantity": 3}])
    assert body_of(route)["positions"][0]["price"] == 50000


@pytest.mark.parametrize("product", [{"salePrices": []}, {}, {"salePrices": [{"value": None}]}])
async def test_create_order_without_any_price_omits_it(connected, ms_route, product):
    ms_route("GET", f"entity/product/{PRODUCT_ID}").mock(return_value=ok(product))
    route = ms_route("POST", "entity/customerorder").mock(return_value=ok({"id": ORDER_ID}))
    await ms.create_order(connected.id, AGENT_ID, [{"id": PRODUCT_ID, "quantity": 3}])
    assert "price" not in body_of(route)["positions"][0]


async def test_create_order_default_price_lookup_fails_softly(connected, ms_route):
    ms_route("GET", f"entity/product/{PRODUCT_ID}").mock(return_value=err(404))
    route = ms_route("POST", "entity/customerorder").mock(return_value=ok({"id": ORDER_ID}))
    await ms.create_order(connected.id, AGENT_ID, [{"id": PRODUCT_ID, "quantity": 3}])
    assert "price" not in body_of(route)["positions"][0]


async def test_create_order_looks_up_organization_when_not_stored(user, ms_route):
    store(user.id, account={"currency": "UZS"})
    org = ms_route("GET", "entity/organization").mock(return_value=ok({"rows": [{"meta": {"href": ORG_HREF}}]}))
    route = ms_route("POST", "entity/customerorder").mock(return_value=ok({"id": ORDER_ID}))
    await ms.create_order(user.id, AGENT_ID, [{"id": PRODUCT_ID, "quantity": 1, "price": 1}])
    assert org.called
    assert body_of(route)["organization"]["meta"]["href"] == ORG_HREF


async def test_create_order_no_organization(user, ms_route):
    store(user.id, account={})
    ms_route("GET", "entity/organization").mock(return_value=ok({"rows": []}))
    post = ms_route("POST", "entity/customerorder").mock(return_value=ok({}))
    with pytest.raises(IntegrationError) as e:
        await ms.create_order(user.id, AGENT_ID, [{"id": PRODUCT_ID, "quantity": 1, "price": 1}])
    assert e.value.code == "moysklad_invalid_request"
    assert not post.called


@pytest.mark.parametrize(
    "agent,positions",
    [
        ("not-a-uuid", [{"id": PRODUCT_ID, "quantity": 1}]),
        (AGENT_ID, []),
        (AGENT_ID, "nope"),
        (AGENT_ID, [{"id": PRODUCT_ID, "quantity": 1, "price": 1}] * 101),
        (AGENT_ID, ["str"]),
        (AGENT_ID, [{"id": PRODUCT_ID, "quantity": 1, "type": "car"}]),
        (AGENT_ID, [{"id": "123", "quantity": 1}]),
        (AGENT_ID, [{"id": PRODUCT_ID, "quantity": 0}]),
        (AGENT_ID, [{"id": PRODUCT_ID, "quantity": -2}]),
        (AGENT_ID, [{"id": PRODUCT_ID}]),
    ],
)
async def test_create_order_validation(connected, respx_mock, agent, positions):
    with pytest.raises(IntegrationError) as e:
        await ms.create_order(connected.id, agent, positions)
    assert (e.value.status_code, e.value.code) == (400, "moysklad_invalid_request")
    assert not respx_mock.calls


async def test_create_order_not_connected(user, respx_mock):
    with pytest.raises(NotConnected):
        await ms.create_order(user.id, AGENT_ID, [{"id": PRODUCT_ID, "quantity": 1, "price": 1}])
    assert not respx_mock.calls
