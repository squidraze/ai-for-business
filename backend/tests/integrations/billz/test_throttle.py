"""The server-wide ~2 req/s spacing to BILLZ (patched out elsewhere for speed)."""

import asyncio
import importlib
import types

import httpx
import pytest

from app.integrations.billz import client as bz
from tests.integrations.billz.conftest import BASE

pytestmark = pytest.mark.respx(base_url=BASE, assert_all_called=False)


def test_spacing_constant_is_half_a_second():
    # Read the source value, not the monkeypatched one.
    src = importlib.util.find_spec("app.integrations.billz.client").origin
    assert "_MIN_INTERVAL = 0.5" in open(src, encoding="utf-8").read()


@pytest.fixture
def fake_clock(monkeypatch):
    """Monotonic clock that only moves when the client sleeps."""
    state = {"now": 1000.0, "sleeps": []}

    async def sleep(seconds):
        state["sleeps"].append(seconds)
        state["now"] += seconds
        await asyncio.sleep(0)

    monkeypatch.setattr(bz, "time", types.SimpleNamespace(monotonic=lambda: state["now"]))
    monkeypatch.setattr(bz, "asyncio", types.SimpleNamespace(sleep=sleep, Lock=asyncio.Lock))
    monkeypatch.setattr(bz, "_MIN_INTERVAL", 0.5)
    monkeypatch.setattr(bz, "_last_call", 0.0)
    return state


async def test_first_call_does_not_wait(fake_clock):
    await bz._throttle()
    assert fake_clock["sleeps"] == []
    assert bz._last_call == 1000.0


async def test_back_to_back_calls_are_spaced(fake_clock):
    await bz._throttle()
    await bz._throttle()
    await bz._throttle()
    assert fake_clock["sleeps"] == [pytest.approx(0.5), pytest.approx(0.5)]
    assert bz._last_call == pytest.approx(1001.0)


async def test_partial_wait_after_some_time_passed(fake_clock):
    await bz._throttle()
    fake_clock["now"] += 0.3
    await bz._throttle()
    assert fake_clock["sleeps"] == [pytest.approx(0.2)]


async def test_concurrent_callers_are_serialised(fake_clock):
    await asyncio.gather(*(bz._throttle() for _ in range(4)))
    assert sum(fake_clock["sleeps"]) == pytest.approx(1.5)  # 4 calls → 3 gaps of 0.5 s
    assert bz._last_call == pytest.approx(1001.5)


async def test_spacing_is_shared_across_users(fake_clock, respx_mock):
    from tests.integrations.billz.conftest import insert_connection
    from tests.conftest import make_user

    a, b = make_user(), make_user()
    insert_connection(a.id)
    insert_connection(b.id)
    respx_mock.get("/v1/shop").mock(return_value=httpx.Response(200, json={"shops": []}))
    await asyncio.gather(bz.list_shops(a.id), bz.list_shops(b.id))
    assert sum(fake_clock["sleeps"]) == pytest.approx(0.5)


async def test_every_retry_attempt_is_throttled(fake_clock, respx_mock, monkeypatch):
    from tests.integrations.billz.conftest import billz_error

    real = bz._throttle
    count = 0

    async def counting():
        nonlocal count
        count += 1
        await real()

    monkeypatch.setattr(bz, "_throttle", counting)
    respx_mock.post("/v1/auth/login").mock(return_value=billz_error(429, "slow"))
    with pytest.raises(Exception):
        await bz._login("k")
    assert count == 3
    # Backoff sleeps 1 s and 2 s (longer than the spacing, so no extra spacing wait).
    assert fake_clock["sleeps"] == [1.0, 2.0]
