"""Token lifecycle: access expiry, one-time refresh tokens, re-login with the secret, concurrency."""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.integrations.billz import client as bz
from app.integrations.errors import IntegrationError, NotConnected
from tests.conftest import error_code
from tests.integrations.billz.conftest import BASE, SECRET, billz_error, get_row, insert_connection, pair, wrapped

pytestmark = pytest.mark.respx(base_url=BASE, assert_all_called=False)

SHOPS = {"count": 1, "shops": [{"id": "s1", "name": "Main"}]}


def auth_of(route) -> list[str]:
    return [c.request.headers.get("authorization") for c in route.calls]


async def test_valid_access_token_is_used_without_auth_calls(connected, respx_mock):
    shops = respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json=SHOPS))
    login = respx_mock.post("/v1/auth/login")
    refresh = respx_mock.post("/v2/auth/refresh")

    assert await bz.list_shops(connected.id) == [{"id": "s1", "name": "Main", "address": None, "phones": []}]

    h = shops.calls.last.request.headers
    assert h["authorization"] == "Bearer acc-1"
    assert h["platform-id"] == bz.PLATFORM_ID
    assert not login.called and not refresh.called


async def test_expired_access_refreshes_and_persists_new_pair_before_use(user, respx_mock):
    insert_connection(user.id, access="old-acc", refresh="old-ref", access_in=timedelta(minutes=2))  # inside margin
    refresh = respx_mock.post("/v2/auth/refresh").mock(return_value=wrapped(pair("new-acc", "new-ref", 3600)))
    seen_in_db = {}

    def shops_handler(request):
        row = get_row(user.id)
        seen_in_db.update(access=row.access_token, refresh=row.refresh_token)
        return httpx.Response(200, json=SHOPS)

    shops = respx_mock.get("/v1/shop").mock(side_effect=shops_handler)

    await bz.list_shops(user.id)

    assert refresh.call_count == 1
    req = refresh.calls.last.request
    assert json.loads(req.content) == {"refresh_token": "old-ref"}
    assert req.headers["platform-id"] == bz.PLATFORM_ID  # required by BILLZ on refresh
    assert auth_of(shops) == ["Bearer new-acc"]
    # The rotated pair was committed before the first request with it went out.
    assert seen_in_db == {"access": "new-acc", "refresh": "new-ref"}
    row = bz._aware(get_row(user.id).access_expires_at)
    assert timedelta(minutes=55) < row - datetime.now(timezone.utc) <= timedelta(hours=1)


async def test_missing_expiry_triggers_refresh(user, respx_mock):
    insert_connection(user.id, access_in=None)
    refresh = respx_mock.post("/v2/auth/refresh").mock(return_value=wrapped(pair("new-acc", "new-ref")))
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json=SHOPS))
    await bz.list_shops(user.id)
    assert refresh.call_count == 1


async def test_401_on_data_call_refreshes_once_and_retries(connected, respx_mock):
    refresh = respx_mock.post("/v2/auth/refresh").mock(return_value=wrapped(pair("acc-2", "ref-2")))
    shops = respx_mock.get("/v1/shop").mock(side_effect=[billz_error(401, "token expired"),
                                                        httpx.Response(200, json=SHOPS)])
    out = await bz.list_shops(connected.id)
    assert out[0]["id"] == "s1"
    assert auth_of(shops) == ["Bearer acc-1", "Bearer acc-2"]
    assert json.loads(refresh.calls.last.request.content) == {"refresh_token": "ref-1"}
    assert get_row(connected.id).refresh_token == "ref-2"


async def test_five_concurrent_401s_spend_the_refresh_token_once(connected, respx_mock):
    old_hits = 0
    all_old_seen = asyncio.Event()

    async def shops_handler(request):
        nonlocal old_hits
        if request.headers["authorization"] == "Bearer acc-1":
            old_hits += 1
            if old_hits == 5:
                all_old_seen.set()
            await asyncio.wait_for(all_old_seen.wait(), 2)  # every caller holds the stale token at once
            return billz_error(401, "token expired")
        return httpx.Response(200, json=SHOPS)

    async def refresh_handler(request):
        await asyncio.sleep(0.01)  # give the others a chance to pile up on the lock
        return wrapped(pair("acc-2", "ref-2"))

    shops = respx_mock.get("/v1/shop").mock(side_effect=shops_handler)
    refresh = respx_mock.post("/v2/auth/refresh").mock(side_effect=refresh_handler)
    login = respx_mock.post("/v1/auth/login")

    results = await asyncio.gather(*(bz.list_shops(connected.id) for _ in range(5)))

    assert all(r[0]["id"] == "s1" for r in results)
    assert old_hits == 5
    assert refresh.call_count == 1
    assert not login.called
    assert auth_of(shops).count("Bearer acc-2") == 5


async def test_concurrent_expired_access_refreshes_once(user, respx_mock):
    insert_connection(user.id, access_in=timedelta(seconds=-1))

    async def refresh_handler(request):
        await asyncio.sleep(0.01)
        return wrapped(pair("acc-2", "ref-2"))

    refresh = respx_mock.post("/v2/auth/refresh").mock(side_effect=refresh_handler)
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json=SHOPS))
    await asyncio.gather(*(bz.list_shops(user.id) for _ in range(5)))
    assert refresh.call_count == 1


@pytest.mark.parametrize("refresh_resp", [
    billz_error(400, "invalid_grant", "token reuse detected"),
    billz_error(401, "unauthorized"),
    billz_error(403, "forbidden"),
    wrapped({"token_type": "Bearer"}),  # 200 without a token
    httpx.Response(200, text="not json"),
])
async def test_unusable_refresh_falls_back_to_login_with_secret(connected, respx_mock, refresh_resp):
    refresh = respx_mock.post("/v2/auth/refresh").mock(return_value=refresh_resp)
    login = respx_mock.post("/v1/auth/login").mock(return_value=wrapped(pair("acc-L", "ref-L")))
    shops = respx_mock.get("/v1/shop").mock(side_effect=[billz_error(401, "expired"), httpx.Response(200, json=SHOPS)])

    await bz.list_shops(connected.id)

    assert refresh.call_count == 1  # never retried: a spent token would revoke the session family
    assert json.loads(login.calls.last.request.content) == {"secret_token": SECRET}
    assert auth_of(shops) == ["Bearer acc-1", "Bearer acc-L"]
    row = get_row(connected.id)
    assert (row.access_token, row.refresh_token, row.secret_token) == ("acc-L", "ref-L", SECRET)


@pytest.mark.parametrize("effect", [httpx.ConnectError("reset"), httpx.ReadTimeout("slow"),
                                    [billz_error(500, "x"), billz_error(500, "x")], billz_error(429, "slow down")])
async def test_refresh_network_or_server_error_logs_in_again_without_reusing(connected, respx_mock, effect):
    refresh = respx_mock.post("/v2/auth/refresh")
    if isinstance(effect, list):
        refresh.mock(side_effect=effect)
    elif isinstance(effect, Exception):
        refresh.mock(side_effect=effect)
    else:
        refresh.mock(return_value=effect)
    login = respx_mock.post("/v1/auth/login").mock(return_value=wrapped(pair("acc-L", "ref-L")))
    respx_mock.get("/v1/shop").mock(side_effect=[billz_error(401, "expired"), httpx.Response(200, json=SHOPS)])

    await bz.list_shops(connected.id)

    bodies = [json.loads(c.request.content)["refresh_token"] for c in refresh.calls]
    assert set(bodies) == {"ref-1"}
    assert login.call_count == 1
    assert get_row(connected.id).refresh_token == "ref-L"


@pytest.mark.parametrize("login_resp", [billz_error(401, "invalid secret"), billz_error(401, "key is not active")])
async def test_relogin_fails_means_not_connected(authed, connected, respx_mock, login_resp):
    respx_mock.post("/v2/auth/refresh").mock(return_value=billz_error(400, "invalid_grant"))
    respx_mock.post("/v1/auth/login").mock(return_value=login_resp)
    respx_mock.get("/v1/shop").mock(return_value=billz_error(401, "expired"))

    r = await authed.get("/api/v1/connectors/billz/shops")

    assert r.status_code == 409  # never 401: that would log the user out of the app
    assert error_code(r) == "billz_not_connected"
    assert "Connect BILLZ again" in r.json()["detail"]["message"]


async def test_relogin_network_error_is_unavailable(authed, connected, respx_mock):
    respx_mock.post("/v2/auth/refresh").mock(side_effect=httpx.ConnectError("down"))
    respx_mock.post("/v1/auth/login").mock(side_effect=httpx.ConnectError("down"))
    respx_mock.get("/v1/shop").mock(return_value=billz_error(401, "expired"))
    r = await authed.get("/api/v1/connectors/billz/shops")
    assert r.status_code == 502 and error_code(r) == "billz_unavailable"


async def test_relogin_company_blocked(authed, connected, respx_mock):
    respx_mock.post("/v2/auth/refresh").mock(return_value=billz_error(400, "invalid_grant"))
    respx_mock.post("/v1/auth/login").mock(return_value=billz_error(403, "company is blocked"))
    respx_mock.get("/v1/shop").mock(return_value=billz_error(401, "expired"))
    r = await authed.get("/api/v1/connectors/billz/shops")
    assert r.status_code == 403 and error_code(r) == "billz_company_blocked"


async def test_expired_refresh_token_skips_refresh(user, respx_mock):
    insert_connection(user.id, access_in=timedelta(seconds=-10), refresh_in=timedelta(seconds=-10))
    refresh = respx_mock.post("/v2/auth/refresh")
    login = respx_mock.post("/v1/auth/login").mock(return_value=wrapped(pair("acc-L", "ref-L")))
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json=SHOPS))
    await bz.list_shops(user.id)
    assert not refresh.called and login.call_count == 1


async def test_no_refresh_token_logs_in(user, respx_mock):
    insert_connection(user.id, refresh=None, access_in=timedelta(seconds=-10))
    refresh = respx_mock.post("/v2/auth/refresh")
    login = respx_mock.post("/v1/auth/login").mock(return_value=wrapped(pair("acc-L", None)))
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json=SHOPS))
    await bz.list_shops(user.id)
    assert not refresh.called and login.call_count == 1
    assert get_row(user.id).refresh_token is None


async def test_second_401_after_refresh_is_not_connected_not_401(authed, connected, respx_mock):
    respx_mock.post("/v2/auth/refresh").mock(return_value=wrapped(pair("acc-2", "ref-2")))
    shops = respx_mock.get("/v1/shop").mock(return_value=billz_error(401, "nope"))
    r = await authed.get("/api/v1/connectors/billz/shops")
    assert r.status_code == 409 and error_code(r) == "billz_not_connected"
    assert shops.call_count == 2


async def test_disconnect_during_refresh_is_not_connected(user, respx_mock):
    insert_connection(user.id, access_in=timedelta(seconds=-10))

    def refresh_handler(request):
        from app.db import SessionLocal
        from app.integrations.billz.models import BillzConnection
        with SessionLocal() as db:
            db.query(BillzConnection).filter_by(user_id=user.id).delete()
            db.commit()
        return wrapped(pair("acc-2", "ref-2"))

    respx_mock.post("/v2/auth/refresh").mock(side_effect=refresh_handler)
    with pytest.raises(NotConnected):
        await bz.list_shops(user.id)
    assert get_row(user.id) is None  # not re-created without a secret


async def test_failed_token_already_replaced_by_someone_else(connected):
    # The caller's token was rejected, but the row already holds a different one: use it, no refresh.
    assert await bz._access_token(connected.id, failed="some-older-token") == "acc-1"


async def test_failed_token_replaced_even_if_new_one_looks_expired(user, respx_mock):
    insert_connection(user.id, access="acc-new", access_in=timedelta(seconds=-1))
    refresh = respx_mock.post("/v2/auth/refresh")
    assert await bz._access_token(user.id, failed="acc-old") == "acc-new"
    assert not refresh.called


async def test_refresh_unexpected_status_raises_mapped_error(respx_mock):
    respx_mock.post("/v2/auth/refresh").mock(return_value=billz_error(404, "gone"))
    with pytest.raises(IntegrationError) as e:
        await bz._refresh("r")
    assert e.value.code == "billz_not_found"


async def test_refresh_is_not_resent_after_5xx(respx_mock, monkeypatch):
    """A one-time refresh token must reach BILLZ at most once, even when it answers 5xx."""
    from app.integrations.billz import client as bz

    route = respx_mock.post(f"{bz.BASE_URL}/v2/auth/refresh").mock(return_value=httpx.Response(502, json={}))
    with pytest.raises(Exception):
        await bz._refresh("one-time-token")
    assert route.call_count == 1
